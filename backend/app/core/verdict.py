"""
MetaCheck verdict policy

The model judges sources and can propose a verdict. This module checks the
proposal, applies the selected verdict policy, and builds consistent public
explanations. The strict fallback rule is in app.core.constants.VERDICT_CRITERIA.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.core.analysis import MetacognitiveTracker
from app.core.constants import VERDICT_RULES
from app.core.evidence import origin_groups, page_key, verified_quotes
from app.core.models import (
    VERDICT_REASON_MAX,  # noqa: F401  (re-exported for callers of this module)
    Evidence,
    ContradictionDetection,
    MetacognitiveDetail,
    SourceJudgment,
    SourceConsideration,
    SupersededSource,
    VerdictReasoning,
    VerificationResult,
)
from app.core.publication import same_work

CREDIBLE = 0.70
VERDICTS = ("SUPPORTED", "REFUTED", "INSUFFICIENT_INFORMATION", "CONFLICTING_EVIDENCE")

FAILURE_TEXT = {
    "timeout": "Claim verification timed out after {seconds:.0f} seconds, so no verdict was reached.",
    "assessment_failed": "The sources were found, but the AI's assessment of them failed, so no verdict was reached.",
    "assessment_incomplete": "Not all sources needed for this verdict method were assessed by the AI, so no verdict was reached.",
    "search_failed": "All evidence searches failed, so no verdict was reached.",
    "no_evidence": "No source found evidence about this claim.",
}


def is_eligible(e: Evidence, judgment: Optional[SourceJudgment]) -> bool:
    """Eligibility for the legacy credibility-threshold methods."""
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


def tally_evidence(evidence: List[Evidence], judged: Dict[str, SourceJudgment], *,
                   min_score: float = CREDIBLE) -> EvidenceTally:
    tally = EvidenceTally()
    for e in evidence:
        judgment = judged.get(e.source_id)
        if (judgment is not None and judgment.applies_to_claim
                and e.credibility_score >= min_score and judgment.stance in ("supports", "refutes")):
            side = tally.eligible_supporting if judgment.stance == "supports" else tally.eligible_refuting
            side.append(e)
            quotes = verified_quotes(judgment.key_quotes, e.snippet)
            if quotes:
                tally.quotes[e.source_id] = quotes[0]
        elif (judgment is not None and judgment.applies_to_claim and judgment.stance == "neutral"
              and e.credibility_score >= min_score):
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


# ============================================================================
# METHOD B: THE MODEL'S VERDICT, CHECKED BY CODE
# ============================================================================

# Why a proposed verdict was not used, shown after "was not used: ".
CHECK_TEXT = {
    "no_proposal": "no verdict was proposed",
    "unknown_source": "it cites a source that was not retrieved",
    "quote_not_found": "a quote it relies on does not appear in the cited source",
    "no_credible_support": "no cited credible source (0.70+) that addresses the claim takes that side",
    "cites_opposite": "it cites a source that takes the other side",
    "no_quoted_support": "a required decisive citation lacks a quote verified against its own source text",
    "credible_opposition": "a credible source (0.70+) that addresses the claim takes the other side",
    "bad_superseded": ("a source it marked as outdated is not corrected by a cited credible source on the "
                       "verdict's side, from a separate work, with a quote that reports the correction"),
    "conflicting_one_side": "CONFLICTING_EVIDENCE needs applicable quoted evidence on both sides, from separate works",
    "unexplained_abstention": "the insufficient verdict does not explain the applicable side-taking evidence",
    "unaddressed_opposition": "applicable opposing evidence has not been addressed",
    "no_applicable_support": "a decisive citation is missing, inapplicable or has no matching stance",
    "missing_quality_assessment": "the quality of a decisive source has not been assessed",
    "missing_confidence": "the model did not provide its confidence estimate",
    "unassessed_sources": "some retrieved sources have not been assessed",
}

_OPPOSITE = {"SUPPORTED": ("supports", "refutes"), "REFUTED": ("refutes", "supports")}

# Evidence-guided method: soft findings keep the AI's verdict. Each kind of
# finding multiplies its confidence by this factor and adds a note naming the
# sources concerned ({names}).
SOFT_NOTE_FACTOR = 0.75
NOTE_TEXT = {
    "unaddressed_opposition": ("The AI judged these sources to take the other side but did not explain "
                               "why they do not change the verdict: {names}."),
    "unexplained_abstention": ("The AI judged these sources to take a side but did not explain why they "
                               "do not settle the claim: {names}."),
    "unexplained_abstention_no_reason": "The AI did not state what evidence is missing.",
    "weak_support": ("Every source this verdict rests on was rated as having unknown or unreliable "
                     "quality as evidence: {names}."),
}

# Wording a correcting source must quote before an opposing source is set aside
_CORRECTION_TEXT = re.compile(
    r"\b(retract\w*|withdr[ae]w\w*|mistak\w*|errors?\b|erroneous|flaw(ed|s)?\b|faulty|disprov\w*|debunk\w*"
    r"|discredit\w*|overturn\w*|invalidat\w*|turned out|later (found|shown|showed|proved)|correct(ed|ion)s?\b"
    r"|(not|never|fail(ed|s)? to|could not) (be )?(been )?(replicat|reproduc|confirm)\w*)", re.I)


@dataclass
class ModelVerdict:
    verdict: Optional[str]
    cited: List[str]
    reasoning: str
    failed_check: Optional[str]  # None when every check passed
    superseded: List[SupersededSource] = field(default_factory=list)
    method: str = "model_checked"
    confidence: Optional[float] = None
    opposing: List[SourceConsideration] = field(default_factory=list)
    omitted_citations: List[str] = field(default_factory=list)
    # Guided method: soft findings as (key, source IDs); see guided_notes
    notes: List[Tuple[str, List[str]]] = field(default_factory=list)


def check_model_verdict(
    verdict: Optional[str],
    cited: List[str],
    superseded: List[SupersededSource],
    evidence: List[Evidence],
    judged: Dict[str, SourceJudgment],
) -> Optional[str]:
    """None if the proposed verdict passes every check, else the failed check's key."""
    if verdict not in VERDICTS:
        return "no_proposal"
    by_id = {e.source_id: e for e in evidence if e.source_id}
    if any(sid not in by_id or sid not in judged for sid in cited):
        return "unknown_source"
    if verdict == "INSUFFICIENT_INFORMATION":
        return None  # The assessment-level abstention check runs in review_model_verdict.

    def credible_side(stance: str, among) -> List[str]:
        return [sid for sid in among if sid in judged and sid in by_id and judged[sid].applies_to_claim
                and judged[sid].stance == stance and by_id[sid].credibility_score >= CREDIBLE]

    def quoted(sids: List[str]) -> List[str]:
        """Sources with at least one quote found in their own text."""
        return [sid for sid in sids if verified_quotes(judged[sid].key_quotes, by_id[sid].snippet)]

    if verdict == "CONFLICTING_EVIDENCE":
        pros, cons = credible_side("supports", cited), credible_side("refutes", cited)
        separate = any(page_key(by_id[a]) != page_key(by_id[b]) and not same_work(by_id[a], by_id[b])
                       for a in pros for b in cons)
        if not separate:
            return "conflicting_one_side"
        return None if quoted(pros) and quoted(cons) else "no_quoted_support"

    stance, opposite = _OPPOSITE[verdict]
    if not credible_side(stance, cited):
        return "no_credible_support"
    if any(judged[sid].stance == opposite for sid in cited):
        return "cites_opposite"
    if not quoted(credible_side(stance, cited)):
        return ("quote_not_found" if any(judged[sid].key_quotes for sid in credible_side(stance, cited))
                else "no_quoted_support")
    corrections = {s.source_id: s.corrected_by for s in superseded}
    # A correction must be a cited credible source (0.70+) on the verdict's side,
    # from a different work, with a verified quote that reports a correction
    credible_backers = set(credible_side(stance, cited))
    for s in superseded:
        fixer, old = by_id.get(s.corrected_by), by_id.get(s.source_id)
        if s.corrected_by not in credible_backers or old is None:
            return "bad_superseded"
        if page_key(fixer) == page_key(old) or same_work(fixer, old):
            return "bad_superseded"
        quotes = verified_quotes(judged[s.corrected_by].key_quotes, fixer.snippet)
        if not any(_CORRECTION_TEXT.search(q) for q in quotes):
            return "bad_superseded"
    for sid in credible_side(opposite, by_id):
        if sid not in corrections:
            return "credible_opposition"
    return None


def review_model_verdict(assessment, evidence: List[Evidence], judged: Dict[str, SourceJudgment],
                         method: str = "model_checked") -> ModelVerdict:
    """The model's proposal from its assessment, with the result of the checks."""
    from app.core.verdict_review import abstention_check, check_guided_verdict, guided_notes

    if method == "model_guided":
        failed = check_guided_verdict(assessment, evidence, judged)
    else:
        failed = check_model_verdict(assessment.proposed_verdict, list(assessment.cited_source_ids),
                                     list(assessment.superseded_sources), evidence, judged)
        if failed is None:
            failed = abstention_check(assessment, evidence, judged)
    reason = (assessment.insufficiency_reason if assessment.proposed_verdict == "INSUFFICIENT_INFORMATION"
              and assessment.insufficiency_reason.strip() else assessment.verdict_reasoning)
    cited = list(dict.fromkeys(assessment.cited_source_ids))
    omitted = []
    if method == "model_guided" and failed is None and assessment.proposed_verdict != "INSUFFICIENT_INFORMATION":
        by_id = {e.source_id: e for e in evidence}
        omitted = [sid for sid in cited if not verified_quotes(judged[sid].key_quotes, by_id[sid].snippet)]
        cited = [sid for sid in cited if sid not in omitted]
    notes = []
    if method == "model_guided" and failed is None:
        notes = guided_notes(assessment.model_copy(update={"cited_source_ids": cited}), evidence, judged)
    return ModelVerdict(assessment.proposed_verdict, cited,
                        reason, failed,
                        [] if method == "model_guided" else list(assessment.superseded_sources),
                        method, assessment.proposed_confidence if method == "model_guided" else None,
                        list(assessment.opposing_sources_considered)
                        if method == "model_guided" and assessment.proposed_verdict in ("SUPPORTED", "REFUTED") else [],
                        omitted, notes)


def _model_decisive(model: ModelVerdict, tally: EvidenceTally) -> List[Evidence]:
    cited = set(model.cited)
    if model.verdict == "SUPPORTED":
        side = tally.eligible_supporting
    elif model.verdict == "REFUTED":
        side = tally.eligible_refuting
    elif model.verdict == "CONFLICTING_EVIDENCE":
        side = tally.eligible_supporting + tally.eligible_refuting
    else:
        return []
    return [e for e in side if e.source_id in cited]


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


def _confidence_reasoning(verdict: str, tally: EvidenceTally, outcome: str, confidence: float,
                          set_aside: int = 0):
    if outcome != "complete":
        return "No verdict was reached, so the confidence is 0.00.", ["assessment did not complete"]
    if verdict in ("SUPPORTED", "REFUTED"):
        n = len(_decisive(verdict, tally, outcome))
        return (f"Estimate: 0.60 for one credible source, plus 0.10 for each further agreeing credible "
                f"source (at most 0.90); {n} agree, giving {confidence:.2f}.",
                [f"{n} agreeing credible source(s)",
                 f"{set_aside} credible source(s) on the other side set aside as outdated" if set_aside
                 else "no credible source on the other side"])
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


def _note_sentences(model: ModelVerdict, evidence) -> List[str]:
    """The soft findings on an accepted guided verdict, as sentences naming the sources."""
    names = {e.source_id: e.source_name for e in evidence if e.source_id}
    sentences = []
    for key, sids in model.notes:
        if key == "unexplained_abstention" and not sids:
            key = "unexplained_abstention_no_reason"
        sentences.append(NOTE_TEXT[key].format(names=", ".join(names.get(s, s) for s in sids)))
    return sentences


def _with_source_names(text: str, evidence) -> str:
    """Replace source IDs (S1, S2, ...) in the AI's reason with the sources' names."""
    names = {e.source_id: e.source_name for e in evidence if e.source_id}
    return re.sub(r"\bS\d+\b", lambda m: names.get(m.group(0), m.group(0)), text or "")


def apply_verdict_policy(
    result: VerificationResult, tally: EvidenceTally, mode: str, outcome: str,
    model: Optional[ModelVerdict] = None,
) -> None:
    """Set the verdict, confidence and all explanations on a claim's result.

    Use a validated model proposal. A rejected guided proposal cannot become a
    source-count verdict; the legacy method retains its explicit rule fallback.
    """
    rule = _rule(tally) if outcome == "complete" else "not_complete"
    verdict = decide_verdict(tally) if outcome == "complete" else "INSUFFICIENT_INFORMATION"
    accepted = outcome == "complete" and model is not None and model.failed_check is None
    if accepted:
        rule, verdict = model.method, model.verdict
    guided_failure = outcome == "complete" and model is not None and model.method == "model_guided" and not accepted
    if guided_failure:
        # A failed integrity check is not permission for a source-count rule to
        # substitute a factual conclusion for the model's invalid assessment.
        rule, verdict = "integrity_failed", "INSUFFICIENT_INFORMATION"
    confidence = (model.confidence if accepted and model.confidence is not None
                  else compute_confidence(verdict, tally, outcome))
    if guided_failure:
        confidence = 0.0
    notes = _note_sentences(model, result.evidence_list) if accepted else []
    if notes:
        confidence = round(confidence * SOFT_NOTE_FACTOR ** len(model.notes), 2)
    result.verdict_notes = notes
    decisive = _model_decisive(model, tally) if accepted else _decisive(verdict, tally, outcome)

    result.verdict = verdict
    result.confidence = confidence
    result.decisive_source_ids = list(dict.fromkeys(e.source_id for e in decisive if e.source_id))
    if model is not None and outcome == "complete":
        result.verdict_check = "accepted" if accepted else model.failed_check
        result.proposed_verdict = model.verdict
        result.verdict_method = model.method
    if accepted:
        text = _with_source_names(model.reasoning, result.evidence_list) or \
            "The AI's verdict passed every evidence check."
        if decisive:
            text += f" Sources: {_names(decisive, tally)}."
        for e in decisive:
            if e.source_id in tally.quotes:
                text += f' {e.source_name}: "{tally.quotes[e.source_id]}"'
                break
        names = {e.source_id: e.source_name for e in result.evidence_list}
        for s in model.superseded:
            text += (f" Set aside as outdated: {names.get(s.source_id, s.source_id)}"
                     f" (corrected by {names.get(s.corrected_by, s.corrected_by)}).")
        for considered in model.opposing:
            text += (f" Opposing evidence considered: {names[considered.source_id]}: "
                     f"{_with_source_names(considered.reason, result.evidence_list)}")
        if model.omitted_citations:
            text += " Unmatched quotations were omitted; the verdict retains verified quoted backing."
        if notes:
            text += " Note (confidence lowered): " + " ".join(notes)
        result.justification = text
    elif guided_failure:
        result.justification = (f"The model's assessment could not be validated: {CHECK_TEXT[model.failed_check]}. "
                                "No factual verdict was accepted.")
    elif outcome == "complete":
        result.justification = _justification(verdict, rule, tally, decisive)
        if model is not None:
            reason = CHECK_TEXT[model.failed_check]
            if model.failed_check == "no_proposal":
                result.justification += " The AI did not propose a verdict, so the rule above decided."
            elif model.verdict == verdict:
                result.justification += f" The AI proposed the same verdict, but its citations failed a check: {reason}."
            else:
                result.justification += (f" The AI proposed {model.verdict or 'no verdict'}, "
                                         f"which was not used: {reason}.")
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
    confidence_reasoning, confidence_factors = _confidence_reasoning(
        verdict, tally, outcome, confidence, len(model.superseded) if accepted else 0)
    if accepted and model.method == "model_guided":
        confidence_reasoning = (f"Model estimate {confidence:.2f} from the supplied evidence and its limitations; "
                                "not a calibrated probability or a source-count formula.")
        confidence_factors = ["model assessment of evidence quality and limitations"]
        if notes:
            confidence_reasoning += (f" Multiplied by {SOFT_NOTE_FACTOR} for each kind of inconsistency noted: "
                                     + " ".join(notes))
            confidence_factors.append("lowered for inconsistencies in the AI's own assessment")
    elif guided_failure:
        confidence_reasoning = "No model verdict passed the integrity checks; confidence is 0.00."
        confidence_factors = ["assessment validation failed"]
    if model is not None and model.method == "model_guided":
        pros, cons = tally.independent(tally.eligible_supporting), tally.independent(tally.eligible_refuting)
        separate = any(page_key(a) != page_key(b) and not same_work(a, b) for a in pros for b in cons)
        detail.contradiction_detection = ContradictionDetection(
            detected=separate,
            contradicting_sources=[_label(e) for e in pros + cons] if separate else [],
            description=("Sources make opposing assertions. Their quality, scope and limitations are "
                         "assessed by the model; this does not automatically require a conflicting verdict.") if separate else "",
            severity="moderate" if verdict == "CONFLICTING_EVIDENCE" else "minor",
        )
    else:
        detail.contradiction_detection = MetacognitiveTracker().detect_contradictions(
            tally.eligible_supporting, tally.eligible_refuting)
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
        why_not_alternatives=("The model considered the cited excerpts, limitations and opposing evidence."
                             if rule == "model_guided" else
                             "No alternative factual verdict was inferred from an invalid assessment."
                             if guided_failure else _why_not(verdict, rule)),
        decisive_sources=[_label(e) for e in decisive],
        decisive_factor=(_names(decisive) if decisive else rule_text),
        confidence_reasoning=confidence_reasoning,
        confidence_factors=confidence_factors,
    )
    detail.metacognitive_summary = (
        f"Verdict {verdict} (confidence estimate {confidence:.2f}). {rule_text} "
        f"Supporting weight {tally.supporting_weight:.2f}, refuting weight {tally.refuting_weight:.2f}."
    )
