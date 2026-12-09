"""Explanations are generated from the same tally that decided the verdict."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.verdict import CREDIBLE  # noqa: E402
from test_verdict_policy import ROWS, run, src  # noqa: E402

VERDICTS = {"SUPPORTED", "REFUTED", "INSUFFICIENT_INFORMATION", "CONFLICTING_EVIDENCE"}


def eligible(items):
    return [(i, item) for i, item in enumerate(items, 1)
            if item["applies"] and item["score"] >= CREDIBLE and item["stance"] in ("supports", "refutes")]


@pytest.mark.parametrize("name,items,outcome,expected", ROWS, ids=[r[0] for r in ROWS])
def test_justification_generated_for_every_outcome(name, items, outcome, expected):
    result, _ = run(items, outcome)

    assert result.justification
    if outcome == "complete" and expected != "INSUFFICIENT_INFORMATION":
        for i, _item in eligible(items):
            assert f"Source {i}" in result.justification


def test_failure_justifications_name_the_failure():
    texts = {
        "assessment_failed": "The sources were found, but the AI's assessment of them failed",
        "no_evidence": "No source found evidence about this claim",
        "search_failed": "All evidence searches failed",
        "assessment_incomplete": "Not all sources needed for this verdict method were assessed",
    }
    for outcome, text in texts.items():
        items = [] if outcome in ("no_evidence", "search_failed") else [src("supports", 0.9)] * 2
        result, _ = run(items, outcome)
        assert text in result.justification, outcome
        assert result.verdict == "INSUFFICIENT_INFORMATION" and result.confidence == 0.0


def test_at_most_one_verified_quote():
    quote = "the wall is not visible from orbit"
    result, _ = run([src("refutes", 0.9, quote=quote)] * 2 + [src("refutes", 0.9, quote="invented words")])

    assert result.justification.count(quote) == 1
    assert "invented words" not in result.justification


@pytest.mark.parametrize("name,items,outcome,expected", ROWS, ids=[r[0] for r in ROWS])
def test_comprehensive_reasoning_always_complete(name, items, outcome, expected):
    result, _ = run(items, outcome)
    detail = result.metacognitive_detail
    vr = detail.verdict_reasoning

    assert vr is not None
    for field in ("primary_reason", "decision_rule_applied", "decisive_factor",
                  "why_not_alternatives", "confidence_reasoning"):
        assert getattr(vr, field), field
    assert vr.confidence_factors
    assert set(vr.alternative_verdicts_considered) == VERDICTS - {result.verdict}
    assert detail.metacognitive_summary


def test_basic_mode_adds_no_detail():
    result, _ = run([src("supports", 0.9)] * 2, mode="basic")
    assert result.metacognitive_detail is None and result.verdict == "SUPPORTED"


@pytest.mark.parametrize("name,items,outcome,expected", ROWS, ids=[r[0] for r in ROWS])
def test_result_is_internally_consistent(name, items, outcome, expected):
    result, _ = run(items, outcome)
    vr = result.metacognitive_detail.verdict_reasoning
    chosen = eligible(items)
    supporting = [item["score"] for _, item in chosen if item["stance"] == "supports"]
    refuting = [item["score"] for _, item in chosen if item["stance"] == "refutes"]
    eligible_urls = {f"https://site{i}.example.org/page" for i, _ in chosen}

    assert vr.final_verdict == result.verdict and vr.confidence == result.confidence
    assert vr.supporting_weight == pytest.approx(sum(supporting))
    assert vr.refuting_weight == pytest.approx(sum(refuting))
    assert (vr.supporting_sources_count, vr.refuting_sources_count) == (len(supporting), len(refuting))
    decisive_urls = {s.rsplit("[", 1)[1].rstrip("]") for s in vr.decisive_sources}
    assert decisive_urls <= eligible_urls
    if outcome == "complete" and expected != "INSUFFICIENT_INFORMATION":
        assert decisive_urls
    assert result.key_sources[:len(vr.decisive_sources)] == vr.decisive_sources
    assert len(result.key_sources) == len(result.evidence_list)
