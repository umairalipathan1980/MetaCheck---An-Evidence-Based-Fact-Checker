"""
MetaCheck verdict policy

The model judges each source (stance, whether it addresses the claim); this
module decides the verdict, the confidence estimate and every explanation from
those judgments, so they always agree with each other. The rule is written out
in app.core.constants.VERDICT_CRITERIA.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from app.core.analysis import MetacognitiveTracker
from app.core.constants import VERDICT_RULES
from app.core.evidence import origin_groups, verified_quotes
from app.core.models import (
    Evidence,
    MetacognitiveDetail,
    SourceJudgment,
    VerdictReasoning,
    VerificationResult,
)

CREDIBLE = 0.70
VERDICTS = ("SUPPORTED", "REFUTED", "INSUFFICIENT_INFORMATION", "CONFLICTING_EVIDENCE")

FAILURE_TEXT = {
    "timeout": "Claim verification timed out after {seconds:.0f} seconds, so no verdict was reached.",
    "assessment_failed": "The sources were found, but the AI's assessment of them failed, so no verdict was reached.",
    "assessment_incomplete": "Not all credible sources were assessed by the AI, so no verdict was reached.",
    "search_failed": "All evidence searches failed, so no verdict was reached.",
    "no_evidence": "No source found evidence about this claim.",
}


def is_eligible(e: Evidence, judgment: Optional[SourceJudgment]) -> bool:
    """A source counts toward the verdict only if all of these hold."""
    return (
        judgment is not None
        and judgment.applies_to_claim
        and e.credibility_score >= CREDIBLE
        and judgment.stance in ("supports", "refutes")
    )


@dataclass
class EvidenceTally:
    supporting_count: int = 0
    refuting_count: int = 0
    neutral_count: int = 0
    unclear_count: int = 0
    supporting_weight: float = 0.0
    refuting_weight: float = 0.0
    neutral_weight: float = 0.0  # credible, applicable neutral sources; informational only
    eligible_supporting: List[Evidence] = field(default_factory=list)
    eligible_refuting: List[Evidence] = field(default_factory=list)
    quotes: Dict[str, str] = field(default_factory=dict)  # source_id -> first verified quote
    independent_supporting: int = 0  # origin groups among eligible supporting sources
    independent_refuting: int = 0
    copies: Dict[str, str] = field(default_factory=dict)  # eligible copy ID -> the ID it repeats

    def independent(self, side: List[Evidence]) -> List[Evidence]:
        """One source per origin group (the group's first eligible source)."""
        return [e for e in side if e.source_id not in self.copies]


def tally_evidence(evidence: List[Evidence], judged: Dict[str, SourceJudgment]) -> EvidenceTally:
    tally = EvidenceTally()
    for e in evidence:
        judgment = judged.get(e.source_id)
        if is_eligible(e, judgment):
            side = tally.eligible_supporting if judgment.stance == "supports" else tally.eligible_refuting
            side.append(e)
            quotes = verified_quotes(judgment.key_quotes, e.snippet)
            if quotes:
                tally.quotes[e.source_id] = quotes[0]
        elif (judgment is not None and judgment.applies_to_claim and judgment.stance == "neutral"
              and e.credibility_score >= CREDIBLE):
            tally.neutral_count += 1
            tally.neutral_weight += e.credibility_score
        elif e.stance == "unclear":
            tally.unclear_count += 1
    # Copies of the same text or page count once
    roots = origin_groups(evidence, judged)
    weights: Dict[str, Dict[str, float]] = {"supports": {}, "refutes": {}}
    for stance, side in (("supports", tally.eligible_supporting), ("refutes", tally.eligible_refuting)):
        first: Dict[str, str] = {}
        for e in side:
            root = roots.get(e.source_id, e.source_id)
            if root in first:
                tally.copies[e.source_id] = first[root]
            else:
                first[root] = e.source_id
            weights[stance][root] = max(weights[stance].get(root, 0.0), e.credibility_score)
    tally.independent_supporting = len(weights["supports"])
    tally.independent_refuting = len(weights["refutes"])
    tally.supporting_count = tally.independent_supporting
    tally.refuting_count = tally.independent_refuting
    tally.supporting_weight = round(sum(weights["supports"].values()), 2)
    tally.refuting_weight = round(sum(weights["refutes"].values()), 2)
    tally.neutral_weight = round(tally.neutral_weight, 2)
    return tally


def _rule(tally: EvidenceTally) -> str:
    """Which line of VERDICT_RULES applies to a complete assessment."""
    supporting, refuting = tally.eligible_supporting, tally.eligible_refuting
    if supporting and refuting:
        return "both_sides"
    side = supporting or refuting
    if not side:
        return "no_eligible"
    if len(tally.independent(side)) >= 2:
        return "one_side"
    return "fact_check" if any(e.source_type == "fact_check" for e in side) else "single_source"


def decide_verdict(tally: EvidenceTally) -> str:
    rule = _rule(tally)
    if rule == "both_sides":
        return "CONFLICTING_EVIDENCE"
    if rule in ("one_side", "fact_check"):
        return "SUPPORTED" if tally.eligible_supporting else "REFUTED"
    return "INSUFFICIENT_INFORMATION"


def compute_confidence(verdict: str, tally: EvidenceTally, outcome: str) -> float:
    """An estimate from the evidence pattern, not a calibrated probability."""
    if outcome != "complete":
        return 0.0
    if verdict in ("SUPPORTED", "REFUTED"):
        agreeing = tally.independent_supporting if verdict == "SUPPORTED" else tally.independent_refuting
        return round(0.60 + 0.10 * min(max(agreeing - 1, 0), 3), 2)
    if verdict == "CONFLICTING_EVIDENCE":
        return 0.40
    return 0.30 if (tally.eligible_supporting or tally.eligible_refuting) else 0.20


# ============================================================================
# EXPLANATIONS
# ============================================================================

def _label(e: Evidence) -> str:
    return f"{e.source_name} [{e.url}]"


def _names(items: List[Evidence], tally: Optional["EvidenceTally"] = None) -> str:
    """Source names; with a tally, copies are named next to the source they repeat."""
    if tally is None:
        return ", ".join(e.source_name for e in items)
    names = []
    for e in items:
        copies = [c.source_name for c in tally.eligible_supporting + tally.eligible_refuting
                  if tally.copies.get(c.source_id) == e.source_id]
        excerpts = 1 + sum(1 for name in copies if name == e.source_name)
        others = [name for name in copies if name != e.source_name]
        note = []
        if excerpts > 1:
            note.append(f"{excerpts} excerpts")
        if others:
            note.append(f"also published as {', '.join(others)}")
        names.append(e.source_name + (f" ({'; '.join(note)})" if note else ""))
    return ", ".join(names)


def _decisive(verdict: str, tally: EvidenceTally, outcome: str) -> List[Evidence]:
    if outcome != "complete":
        return []
    if verdict == "SUPPORTED":
        return tally.independent(tally.eligible_supporting)
    if verdict == "REFUTED":
        return tally.independent(tally.eligible_refuting)
    if verdict == "CONFLICTING_EVIDENCE":
        return tally.independent(tally.eligible_supporting + tally.eligible_refuting)
    return []


def _justification(verdict: str, rule: str, tally: EvidenceTally, decisive: List[Evidence]) -> str:
    sources = tally.eligible_supporting + tally.eligible_refuting
    if rule == "both_sides":
        supporting = tally.independent(tally.eligible_supporting)
        refuting = tally.independent(tally.eligible_refuting)
        text = (f"Credible sources disagree: {len(supporting)} support the claim "
                f"({_names(supporting, tally)}) and {len(refuting)} refute it ({_names(refuting, tally)}).")
    elif rule == "one_side":
        word = "Supported" if verdict == "SUPPORTED" else "Refuted"
        text = (f"{word} by {len(decisive)} independent credible sources that address this claim: "
                f"{_names(decisive, tally)}.")
    elif rule == "fact_check":
        word = "supports" if verdict == "SUPPORTED" else "refutes"
        text = f"A professional fact-check of this same claim ({_names(decisive, tally)}) {word} it."
    elif rule == "single_source":
        text = (f"Only one independent credible source ({_names(tally.independent(sources), tally)}) "
                "addresses this claim, and at least two are needed for a verdict.")
    else:
        text = "No credible source (0.70+) that addresses this claim supports or refutes it."
    for e in decisive:
        if e.source_id in tally.quotes:
            text += f' {e.source_name}: "{tally.quotes[e.source_id]}"'
            break
    return text


def _confidence_reasoning(verdict: str, tally: EvidenceTally, outcome: str, confidence: float):
    if outcome != "complete":
        return "No verdict was reached, so the confidence is 0.00.", ["assessment did not complete"]
    if verdict in ("SUPPORTED", "REFUTED"):
        n = len(_decisive(verdict, tally, outcome))
        return (f"Estimate: 0.60 for one credible source, plus 0.10 for each further agreeing credible "
                f"source (at most 0.90); {n} agree, giving {confidence:.2f}.",
                [f"{n} agreeing credible source(s)", "no credible source on the other side"])
    if verdict == "CONFLICTING_EVIDENCE":
        return ("Estimate: credible sources disagree, so the confidence is fixed at 0.40.",
                [f"{tally.supporting_count} supporting vs {tally.refuting_count} refuting credible sources"])
    if tally.eligible_supporting or tally.eligible_refuting:
        return ("Estimate: one credible source takes a side, which is not enough for a verdict (0.30).",
                ["single credible source"])
    return ("Estimate: no credible source takes a side (0.20).", ["no credible source takes a side"])


def _why_not(verdict: str, rule: str) -> str:
    reasons = {
        "SUPPORTED": "SUPPORTED needs credible sources supporting the claim and none refuting it.",
        "REFUTED": "REFUTED needs credible sources refuting the claim and none supporting it.",
        "CONFLICTING_EVIDENCE": "CONFLICTING_EVIDENCE needs credible sources on both sides.",
        "INSUFFICIENT_INFORMATION": "INSUFFICIENT_INFORMATION applies only when the rule above does not reach a verdict.",
    }
    return " ".join(reasons[v] for v in VERDICTS if v != verdict)


def apply_verdict_policy(
    result: VerificationResult, tally: EvidenceTally, mode: str, outcome: str
) -> None:
    """Set the verdict, confidence and all explanations on a claim's result."""
    rule = _rule(tally) if outcome == "complete" else "not_complete"
    verdict = decide_verdict(tally) if outcome == "complete" else "INSUFFICIENT_INFORMATION"
    confidence = compute_confidence(verdict, tally, outcome)
    decisive = _decisive(verdict, tally, outcome)

    result.verdict = verdict
    result.confidence = confidence
    if outcome == "complete":
        result.justification = _justification(verdict, rule, tally, decisive)
    elif not result.justification:
        result.justification = FAILURE_TEXT.get(outcome, FAILURE_TEXT["assessment_failed"]).format(seconds=0)

    # Deciding sources first, then every other source shown
    ordered = decisive + [e for e in tally.eligible_supporting + tally.eligible_refuting if e not in decisive]
    ordered += [e for e in result.evidence_list if e not in ordered]
    result.key_sources = [_label(e) for e in ordered if e.url]

    if mode != "comprehensive":
        return

    detail = result.metacognitive_detail or MetacognitiveDetail(claim=result.claim)
    result.metacognitive_detail = detail
    rule_text = VERDICT_RULES[rule]
    confidence_reasoning, confidence_factors = _confidence_reasoning(verdict, tally, outcome, confidence)
    detail.contradiction_detection = MetacognitiveTracker().detect_contradictions(
        tally.eligible_supporting, tally.eligible_refuting
    )
    detail.verdict_reasoning = VerdictReasoning(
        final_verdict=verdict,
        confidence=confidence,
        supporting_sources_count=tally.supporting_count,
        supporting_weight=tally.supporting_weight,
        supporting_key_sources=[e.source_name for e in tally.eligible_supporting],
        refuting_sources_count=tally.refuting_count,
        refuting_weight=tally.refuting_weight,
        refuting_key_sources=[e.source_name for e in tally.eligible_refuting],
        neutral_sources_count=tally.neutral_count,
        neutral_weight=tally.neutral_weight,
        unclear_sources_count=tally.unclear_count,
        primary_reason=result.justification,
        decision_rule_applied=rule_text,
        alternative_verdicts_considered=[v for v in VERDICTS if v != verdict],
        why_not_alternatives=_why_not(verdict, rule),
        decisive_sources=[_label(e) for e in decisive],
        decisive_factor=(_names(decisive) if decisive else rule_text),
        confidence_reasoning=confidence_reasoning,
        confidence_factors=confidence_factors,
    )
    detail.metacognitive_summary = (
        f"Verdict {verdict} (confidence estimate {confidence:.2f}). {rule_text} "
        f"Supporting weight {tally.supporting_weight:.2f}, refuting weight {tally.refuting_weight:.2f}."
    )
