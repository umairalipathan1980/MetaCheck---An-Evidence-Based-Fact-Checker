"""The verdict and confidence are decided by code from the model's judgments.

Eligible = judged, addresses the claim, credibility >= 0.70, supports or refutes.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.evidence import attach_judgments, build_public_sources  # noqa: E402
from app.core.models import Evidence, SourceJudgment, VerificationResult  # noqa: E402
from app.core.verdict import apply_verdict_policy, tally_evidence  # noqa: E402

SNIPPET = "Astronauts say the wall is not visible from orbit."


def src(stance, score, applies=True, source_type="web_search", quote=None, extra=None):
    return {"stance": stance, "score": score, "applies": applies, "type": source_type,
            "quote": quote, "extra": extra or {}}


def build(items):
    inventory, judgments = [], []
    for i, item in enumerate(items, 1):
        sid = f"S{i}"
        inventory.append(Evidence(
            source_id=sid, source_name=f"Source {i}", source_type=item["type"],
            url=f"https://site{i}.example.org/page", snippet=SNIPPET,
            credibility_score=item["score"],
            stance=item["stance"] if item["type"] == "fact_check" else "neutral",
        ))
        judgments.append(SourceJudgment.model_validate({
            "source_id": sid, "stance": item["stance"], "applies_to_claim": item["applies"],
            "key_quotes": [item["quote"]] if item["quote"] else [], **item["extra"],
        }))
    judged = attach_judgments(inventory, judgments)
    evidence, *_ = build_public_sources(inventory, judged, "comprehensive")
    return evidence, judged


def run(items, outcome="complete", mode="comprehensive"):
    evidence, judged = build(items)
    result = VerificationResult(claim="claim", verdict="INSUFFICIENT_INFORMATION", confidence=0.0,
                                justification="", key_sources=[], evidence_list=evidence)
    tally = tally_evidence(evidence, judged)
    apply_verdict_policy(result, tally, mode, outcome)
    return result, tally


ROWS = [
    ("none", [], "complete", "INSUFFICIENT_INFORMATION"),
    ("neutral only", [src("neutral", 0.95)] * 2, "complete", "INSUFFICIENT_INFORMATION"),
    ("boundary", [src("supports", 0.70)] * 2, "complete", "SUPPORTED"),
    ("one below", [src("supports", 0.69), src("supports", 0.70)], "complete", "INSUFFICIENT_INFORMATION"),
    ("single web", [src("supports", 0.95)], "complete", "INSUFFICIENT_INFORMATION"),
    ("single fact-check", [src("supports", 0.95, source_type="fact_check")], "complete", "SUPPORTED"),
    ("not applicable", [src("supports", 0.95, applies=False)] * 2, "complete", "INSUFFICIENT_INFORMATION"),
    ("one vs three", [src("supports", 0.81)] + [src("refutes", 0.80)] * 3, "complete", "CONFLICTING_EVIDENCE"),
    ("three vs one", [src("supports", 0.75)] * 3 + [src("refutes", 0.95)], "complete", "CONFLICTING_EVIDENCE"),
    ("superseded ignored", [src("supports", 0.85)] * 2 + [src("refutes", 0.85, extra={"superseded_by": "S1"})],
     "complete", "CONFLICTING_EVIDENCE"),
    ("weak", [src("supports", 0.5)] * 2, "complete", "INSUFFICIENT_INFORMATION"),
    ("incomplete", [src("supports", 0.9)] * 2, "assessment_incomplete", "INSUFFICIENT_INFORMATION"),
    ("refuted", [src("refutes", 0.85)] * 3, "complete", "REFUTED"),
]


@pytest.mark.parametrize("name,items,outcome,expected", ROWS, ids=[r[0] for r in ROWS])
def test_verdict_rule(name, items, outcome, expected):
    result, _ = run(items, outcome)
    assert result.verdict == expected


def test_confidence_examples():
    assert run([src("supports", 0.70)] * 2)[0].confidence == 0.70
    assert run([src("supports", 0.95, source_type="fact_check")])[0].confidence == 0.60
    assert run([src("supports", 0.75)] * 3 + [src("refutes", 0.95)])[0].confidence == 0.40
    assert run([src("supports", 0.9)] * 2, "assessment_incomplete")[0].confidence == 0.0
    assert run([src("supports", 0.95)])[0].confidence == 0.30
    assert run([])[0].confidence == 0.20
    assert run([src("refutes", 0.9)] * 6)[0].confidence == 0.90


def test_neutral_sources_do_not_raise_confidence():
    plain, _ = run([src("supports", 0.70)] * 2)
    padded, tally = run([src("supports", 0.70)] * 2 + [src("neutral", 0.95)] * 3)

    assert padded.verdict == plain.verdict == "SUPPORTED"
    assert padded.confidence == plain.confidence
    assert tally.neutral_weight == pytest.approx(2.85)
    assert tally.supporting_weight == pytest.approx(1.40)


def test_contradictions_ignore_ineligible_sources():
    result, _ = run([src("supports", 0.9)] * 2 + [src("refutes", 0.6), src("refutes", 0.9, applies=False)])

    assert result.verdict == "SUPPORTED"
    assert result.metacognitive_detail.contradiction_detection.detected is False

    conflicting, _ = run([src("supports", 0.9)] * 2 + [src("refutes", 0.9)])
    assert conflicting.metacognitive_detail.contradiction_detection.detected is True


def test_refuting_excerpt_not_replaced_by_intro():
    from app.core.evidence import ClaimRunContext

    page = "https://en.wikipedia.org/wiki/Norway%E2%80%93European_Union_relations"
    intro = Evidence(source_name="Wikipedia: Norway–European Union relations", source_type="wikipedia",
                     url=page, snippet="Relations between Norway and the EU are close and long-standing.",
                     credibility_score=0.8)
    excerpt = Evidence(source_name="Wikipedia: Norway–European Union relations", source_type="wikipedia",
                       url=page, snippet="Norway is not a member state of the European Union.", credibility_score=0.8)
    web = [Evidence(source_name=f"Web {i}", source_type="web_search", url=f"https://news{i}.example.org/a",
                    snippet=f"Report {i} says Norway joined the EU.", credibility_score=0.85) for i in (1, 2)]

    ctx = ClaimRunContext(claim="Norway has been an EU member since 1994.")
    ctx.add_results([excerpt, *web], [intro], [])
    assert [e.snippet for e in ctx.inventory if e.url == page] == [intro.snippet, excerpt.snippet]

    ids = {e.snippet: e.source_id for e in ctx.inventory}
    judged = attach_judgments(ctx.inventory, [
        SourceJudgment(source_id=ids[intro.snippet], stance="neutral", applies_to_claim=False),
        SourceJudgment(source_id=ids[excerpt.snippet], stance="refutes", applies_to_claim=True),
        *[SourceJudgment(source_id=ids[w.snippet], stance="supports", applies_to_claim=True) for w in web],
    ])
    evidence, *_ = build_public_sources(ctx.inventory, judged, "comprehensive")
    result = VerificationResult(claim=ctx.claim, verdict="INSUFFICIENT_INFORMATION", confidence=0.0,
                                justification="", key_sources=[], evidence_list=evidence)
    apply_verdict_policy(result, tally_evidence(evidence, judged), "comprehensive", "complete")

    assert result.verdict == "CONFLICTING_EVIDENCE"
