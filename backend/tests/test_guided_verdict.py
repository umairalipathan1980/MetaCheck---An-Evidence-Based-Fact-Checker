"""Regressions for excessive abstention without relaxing evidence provenance."""

import asyncio
import copy
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core import workflow
from app.core.evidence import ClaimRunContext, attach_judgments
from app.core.models import ClaimAssessment, Evidence, SourceConsideration, SourceJudgment, SearchStatusSummary
from app.core.verdict import check_model_verdict, review_model_verdict


TEXT = "The archive records an opening date of 1932."


def source(sid="S1", score=0.6, text=TEXT):
    return Evidence(source_id=sid, source_name=f"Archive {sid}", source_type="web_search",
                    url=f"https://archive.example.org/{sid}", snippet=text, credibility_score=score)


def judgment(sid="S1", stance="supports", applies=True, quotes=None):
    return SourceJudgment(source_id=sid, stance=stance, applies_to_claim=applies,
                          key_quotes=[TEXT] if quotes is None else quotes,
                          evidence_quality="strong", evidence_quality_reasoning="First-hand archive record of its own opening.")


def proposal(verdict="SUPPORTED", **kw):
    return ClaimAssessment(judgments=[judgment()], proposed_verdict=verdict,
                           cited_source_ids=["S1"] if verdict != "INSUFFICIENT_INFORMATION" else [],
                           verdict_reasoning="The archive records the date.", proposed_confidence=0.8, **kw)


def review(a, sources=None, method="model_guided"):
    sources = sources or [source()]
    return review_model_verdict(a, sources, attach_judgments(sources, a.judgments), method)


def test_unlisted_source_is_guidance_not_an_automatic_disqualification():
    a = proposal()
    assert review(a).failed_check is None
    assert review(a, method="model_checked").failed_check == "no_credible_support"


@pytest.mark.parametrize("a,issue", [
    (proposal().model_copy(update={"cited_source_ids": ["S99"]}), "unknown_source"),
    (proposal().model_copy(update={"judgments": [judgment(applies=False)]}), "no_applicable_support"),
    (proposal().model_copy(update={"judgments": [judgment(quotes=["The date was 1931."])]}), "quote_not_found"),
    (proposal().model_copy(update={"judgments": [judgment(quotes=[])]}), "no_quoted_support"),
])
def test_bad_evidence_never_becomes_accepted(a, issue):
    assert review(a).failed_check == issue


def test_citations_must_apply_and_the_verdict_must_retain_verified_backing():
    a = proposal()
    a.cited_source_ids.append("S2")
    a.judgments.append(judgment("S2", applies=False))
    evidence = [source(), source("S2")]
    assert review(a, evidence).failed_check == "no_applicable_support"
    a.judgments[1] = judgment("S2", quotes=[])
    checked = review(a, evidence)
    assert checked.failed_check is None and checked.cited == ["S1"]
    assert checked.omitted_citations == ["S2"]
    a.judgments[1] = judgment("S2")
    assert review(a, evidence).failed_check is None


def test_unmatched_secondary_quote_cannot_discard_verified_backing_or_appear_in_output():
    a = proposal()
    a.cited_source_ids.append("S2")
    a.judgments.append(judgment("S2", quotes=["Invented secondary quotation."]))
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source(), source("S2")])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.verdict == "SUPPORTED" and result.confidence == a.proposed_confidence
    assert result.verdict_check == "accepted" and len(result.evidence_list) == 2
    assert result.decisive_source_ids == ["S1"]
    assert "Sources: Archive S1." in result.justification
    assert "Unmatched quotations were omitted" in result.justification
    assert "Invented secondary quotation" not in result.model_dump_json()


def test_an_extra_bad_quote_is_filtered_without_discarding_a_valid_decision():
    a = proposal().model_copy(update={"judgments": [judgment(quotes=[TEXT, "Invented words."])]})
    assert review(a).failed_check is None
    strong = source(score=0.8)
    judged = {"S1": a.judgments[0]}
    assert check_model_verdict("SUPPORTED", ["S1"], [], [strong], judged) is None
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "comprehensive", "model_guided")
    assert result.metacognitive_detail.sources_assessed[0].key_quotes == [TEXT]
    assert "Invented words" not in result.model_dump_json()


def test_unsupported_abstention_is_flagged_even_with_a_low_score():
    # Guided: a soft finding; the verdict stands with a note. Legacy: still a failed check.
    reviewed = review(proposal("INSUFFICIENT_INFORMATION"))
    assert reviewed.failed_check is None and reviewed.notes == [("unexplained_abstention", ["S1"])]
    strong = [source(score=0.8)]
    assert review(proposal("INSUFFICIENT_INFORMATION"), strong, "model_checked").failed_check == "unexplained_abstention"


def test_an_unexplained_abstention_keeps_its_verdict_at_lower_confidence_with_a_note():
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, proposal("INSUFFICIENT_INFORMATION"), "basic", "model_guided")
    assert result.verdict == "INSUFFICIENT_INFORMATION" and result.verdict_check == "accepted"
    assert result.confidence == 0.6  # 0.8 x 0.75
    assert result.verdict_notes == ["The AI judged these sources to take a side but did not explain why they "
                                    "do not settle the claim: Archive S1."]
    assert "Note (confidence lowered)" in result.justification


def test_a_verdict_resting_only_on_untrusted_sources_is_noted():
    a = proposal()
    a.judgments[0].evidence_quality = "unknown"
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.verdict == "SUPPORTED" and result.confidence == 0.6
    assert "unknown or unreliable quality as evidence: Archive S1." in result.verdict_notes[0]
    a.judgments[0].evidence_quality = "limited"
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.confidence == 0.8 and result.verdict_notes == []


def test_each_kind_of_note_lowers_confidence_once_more():
    a = proposal()
    a.judgments[0].evidence_quality = "unreliable"
    a.judgments.append(judgment("S2", "refutes", quotes=["The date was 1931."]))
    evidence = [source(), source("S2", 0.8, "The date was 1931.")]
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=evidence)
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.verdict == "SUPPORTED" and result.confidence == 0.45  # 0.8 x 0.75 x 0.75
    assert len(result.verdict_notes) == 2


def test_quality_ratings_are_returned_in_basic_mode():
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, proposal(), "basic", "model_guided")
    assert result.metacognitive_detail is None
    assert result.source_quality["S1"].evidence_quality == "strong"
    assert result.source_quality["S1"].reasoning == "First-hand archive record of its own opening."


def test_hard_failures_still_reject_the_verdict():
    a = proposal().model_copy(update={"judgments": [judgment(quotes=["The date was 1931."])]})
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.verdict == "INSUFFICIENT_INFORMATION" and result.confidence == 0.0
    assert result.verdict_check == "quote_not_found" and result.verdict_notes == []


def test_genuinely_limited_evidence_may_still_produce_insufficient():
    a = proposal("INSUFFICIENT_INFORMATION", insufficiency_source_ids=["S1"],
                 insufficiency_reason="The archive entry is unsigned and lacks an independently verifiable origin.")
    assert review(a).failed_check is None
    a.judgments = [judgment(stance="unclear", quotes=[])]
    a.insufficiency_source_ids = []
    assert review(a).failed_check is None


def test_opposing_evidence_requires_a_recorded_explanation_not_a_vote():
    a = proposal()
    a.judgments.append(judgment("S2", "refutes", quotes=["The date was 1931."]))
    evidence = [source(), source("S2", 0.8, "The date was 1931.")]
    reviewed = review(a, evidence)
    assert reviewed.failed_check is None and reviewed.notes == [("unaddressed_opposition", ["S2"])]
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=evidence)
    result = workflow.build_claim_result(ctx.claim, ctx, a, "basic", "model_guided")
    assert result.verdict == "SUPPORTED" and result.confidence == 0.6
    assert "did not explain why they do not change the verdict: Archive S2." in result.verdict_notes[0]
    a.opposing_sources_considered = [SourceConsideration(source_id="S2", reason="This later index covers a different opening ceremony, not the original opening.")]
    assert review(a, evidence).failed_check is None and review(a, evidence).notes == []
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=evidence)
    result = workflow.build_claim_result(ctx.claim, ctx, a, "comprehensive", "model_guided")
    assert "Opposing evidence considered: Archive S2" in result.justification
    assert "different opening ceremony" in result.justification


def test_guided_method_does_not_publish_unvalidated_legacy_supersession_fields():
    from app.core.models import SupersededSource
    a = proposal()
    a.superseded_sources = [SupersededSource(source_id="S99", corrected_by="S98")]
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "comprehensive", "model_guided")
    assert result.verdict == "SUPPORTED"
    assert "Set aside as outdated" not in result.justification
    assert "S99" not in result.model_dump_json()


def test_same_work_does_not_create_an_independent_conflict():
    a = proposal().model_copy(update={"proposed_verdict": "CONFLICTING_EVIDENCE", "cited_source_ids": ["S1", "S2"],
                                    "judgments": [judgment(), judgment("S2", "refutes")]})
    one = source()
    two = source("S2").model_copy(update={"url": one.url})
    assert review(a, [one, two]).failed_check == "conflicting_one_side"


def test_guided_result_counts_decisive_lower_scored_sources_and_reports_method():
    ctx = ClaimRunContext(claim="The archive opened in 1932.", inventory=[source()])
    result = workflow.build_claim_result(ctx.claim, ctx, proposal(), "comprehensive", "model_guided")
    assert result.verdict == "SUPPORTED" and result.confidence == 0.8
    assert result.verdict_method == "model_guided" and result.proposed_verdict == "SUPPORTED"
    detail = result.metacognitive_detail.verdict_reasoning
    assert detail.supporting_sources_count == 1 and detail.supporting_weight == 0.6
    assert "not a calibrated probability" in detail.confidence_reasoning


def test_guided_settings_ignore_retired_extra_pass_controls(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app.api import routes
    from main import app
    from app.core import tool_settings

    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))
    app.dependency_overrides[routes.require_admin] = lambda: None
    try:
        client = TestClient(app)
        config = client.get("/api/config/settings").json()
        fields = ("max_claims_to_verify_per_run", "max_claims_to_extract", "max_web_sources",
                  "max_wikipedia_sources", "max_fact_check_sources", "low_priority_max")
        body = {mode: {k: config[mode][k] for k in fields} for mode in ("basic", "comprehensive")}
        body["performance_cost_controls"] = {"model_choice": "gpt-6-luna", "reasoning_level": "low",
                                              "per_claim_timeout_seconds": 90, "tavily_search_depth": "basic",
                                              "verdict_method": "model_guided", "verdict_recheck_enabled": False,
                                              "targeted_search_enabled": False}
        assert client.put("/api/config/settings", json=body).status_code == 200
        saved = client.get("/api/config/settings").json()["basic"]
        assert saved["verdict_method"] == "model_guided"
        assert "verdict_recheck_enabled" not in saved
        assert "targeted_search_enabled" not in saved
        tool_settings.save_tool_settings({"performance_cost_controls": {"reasoning_level": "medium"}})
        assert "verdict_recheck_enabled" not in tool_settings.load_tool_settings()["performance_cost_controls"]
        assert "targeted_search_enabled" not in tool_settings.load_tool_settings()["performance_cost_controls"]
    finally:
        app.dependency_overrides.clear()
