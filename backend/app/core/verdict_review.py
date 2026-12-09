"""Evidence-integrity checks for single-pass model-led decisions.

Source reputation is guidance in the guided method. These checks verify the
record and consistency with the model's judgments, not the truth of a claim.

Guided method: a hard failure (an invented source or quote, a citation that
does not apply or takes the other side) rejects the verdict. A soft finding
(guided_notes) keeps the model's verdict at lower confidence with a visible note.
"""

from app.core.evidence import page_key, verified_quotes
from app.core.models import ClaimAssessment, Evidence, SourceJudgment
from app.core.publication import same_work


def abstention_check(assessment, evidence, judged, *, guided=False):
    """An abstention must account for sources the model itself says take a side.

    Do not force a verdict: a source can take a side yet have important limits.
    An explanation and the considered source IDs make that distinction visible.
    """
    if assessment.proposed_verdict != "INSUFFICIENT_INFORMATION":
        return None
    relevant = {
        e.source_id for e in evidence
        if e.source_id in judged and judged[e.source_id].applies_to_claim
        and judged[e.source_id].stance in ("supports", "refutes")
        and (guided or e.credibility_score >= 0.70)
    }
    if relevant and (not assessment.insufficiency_reason.strip()
                     or not relevant.issubset(assessment.insufficiency_source_ids)):
        return "unexplained_abstention"
    known = {e.source_id for e in evidence}
    if any(sid not in known for sid in assessment.insufficiency_source_ids):
        return "unknown_source"
    return None


def check_guided_verdict(assessment: ClaimAssessment, evidence: list[Evidence],
                         judged: dict[str, SourceJudgment]):
    """Validate provenance and consistency without a numerical reputation gate.

    Returns the key of a hard failure, or None. Soft findings are guided_notes.
    """
    verdict = assessment.proposed_verdict
    if verdict is None:
        return "no_proposal"
    by_id = {e.source_id: e for e in evidence}
    if any(sid not in judged for sid in by_id):
        return "unassessed_sources"
    cited = list(dict.fromkeys(assessment.cited_source_ids))
    considered = [s.source_id for s in assessment.opposing_sources_considered]
    if any(sid not in by_id or sid not in judged for sid in cited + considered):
        return "unknown_source"
    if assessment.proposed_confidence is None:
        return "missing_confidence"
    if verdict == "INSUFFICIENT_INFORMATION":
        known = set(by_id)
        if any(sid not in known for sid in assessment.insufficiency_source_ids):
            return "unknown_source"
        return None
    if any(not judged[sid].applies_to_claim or judged[sid].stance not in ("supports", "refutes")
           for sid in cited):
        return "no_applicable_support"
    if any(not judged[sid].evidence_quality_reasoning.strip() for sid in cited):
        return "missing_quality_assessment"

    def side(stance):
        return [sid for sid in cited if judged[sid].applies_to_claim
                and judged[sid].stance == stance]

    def quoted(ids):
        return [sid for sid in ids if verified_quotes(judged[sid].key_quotes, by_id[sid].snippet)]

    if verdict == "CONFLICTING_EVIDENCE":
        pros, cons = quoted(side("supports")), quoted(side("refutes"))
        if not pros or not cons:
            return "no_quoted_support"
        if not any(page_key(by_id[a]) != page_key(by_id[b]) and not same_work(by_id[a], by_id[b])
                   for a in pros for b in cons):
            return "conflicting_one_side"
        return None

    stance, opposite = (("supports", "refutes") if verdict == "SUPPORTED"
                        else ("refutes", "supports"))
    backing = side(stance)
    if not backing:
        return "no_applicable_support"
    if any(judged[sid].stance == opposite for sid in cited):
        return "cites_opposite"
    if not quoted(backing):
        return "quote_not_found" if any(judged[sid].key_quotes for sid in backing) else "no_quoted_support"
    return None


# Quality ratings that give no basis for trusting a source's assertion
UNTRUSTED_QUALITY = ("unknown", "unreliable")


def guided_notes(assessment: ClaimAssessment, evidence: list[Evidence],
                 judged: dict[str, SourceJudgment]) -> list[tuple[str, list[str]]]:
    """Soft findings on a guided verdict that passed check_guided_verdict, as
    (key, source IDs). Each lowers the verdict's confidence and is shown as a note.

    - unaddressed_opposition: sources the model itself judged to take the other
      side are not discussed in opposing_sources_considered;
    - unexplained_abstention: an INSUFFICIENT verdict does not give its reason, or
      does not list the sources the model itself judged to take a side;
    - weak_support: every decisive source is rated unknown or unreliable.
    """
    verdict = assessment.proposed_verdict
    by_id = {e.source_id: e for e in evidence}
    notes = []
    side_taking = [sid for sid, j in judged.items() if sid in by_id and j.applies_to_claim
                   and j.stance in ("supports", "refutes")]
    if verdict == "INSUFFICIENT_INFORMATION":
        unlisted = [sid for sid in side_taking if sid not in assessment.insufficiency_source_ids]
        if unlisted or not assessment.insufficiency_reason.strip():
            notes.append(("unexplained_abstention", unlisted))
        return notes
    if verdict not in ("SUPPORTED", "REFUTED"):
        return notes
    opposite = "refutes" if verdict == "SUPPORTED" else "supports"
    considered = {s.source_id for s in assessment.opposing_sources_considered}
    unaddressed = [sid for sid in side_taking if judged[sid].stance == opposite and sid not in considered]
    if unaddressed:
        notes.append(("unaddressed_opposition", unaddressed))
    cited = [sid for sid in dict.fromkeys(assessment.cited_source_ids) if sid in judged]
    if cited and all(judged[sid].evidence_quality in UNTRUSTED_QUALITY for sid in cited):
        notes.append(("weak_support", cited))
    return notes
