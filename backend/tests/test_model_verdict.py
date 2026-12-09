"""Method B: the model proposes a verdict in the same call, and code checks it.

No network or model calls: evidence and judgments are built by hand.
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from agents.tool_context import ToolContext  # noqa: E402

from app.core import tools, workflow  # noqa: E402
from app.core.evidence import ClaimRunContext  # noqa: E402
from app.core.models import (  # noqa: E402
    ClaimAssessment, Evidence, SearchStatus, SearchStatusSummary, SourceJudgment, SupersededSource,
)
from app.core.verdict import VERDICT_REASON_MAX, check_model_verdict  # noqa: E402

CLAIM = "The bridge opened in 1932."


def ev(sid, url, score, snippet="The bridge opened in 1932.", source_type="web_search"):
    return Evidence(source_id=sid, source_name=f"Source {sid}", source_type=source_type, url=url,
                    snippet=snippet, credibility_score=score, stance="neutral")


Q1 = "The bridge opened in 1932."  # appears in the default excerpt


def judge(sid, stance, applies=True, quotes=()):
    return SourceJudgment(source_id=sid, stance=stance, applies_to_claim=applies, key_quotes=list(quotes))


STRONG_1 = ev("S1", "https://www.nature.com/a", 0.82)
STRONG_2 = ev("S2", "https://www.bbc.com/b", 0.80)
WEAK = ev("S3", "https://blog.example.com/c", 0.50, snippet="The bridge never opened in 1932.")


def check(verdict, cited, judged, evidence=(STRONG_1, STRONG_2, WEAK), superseded=()):
    return check_model_verdict(verdict, list(cited), list(superseded), list(evidence), judged)


# --- each check -------------------------------------------------------------------------

def test_supported_citing_a_credible_supporting_source_is_accepted():
    assert check("SUPPORTED", ["S1"], {"S1": judge("S1", "supports", quotes=[Q1])}) is None


def test_unknown_cited_source_is_rejected():
    assert check("SUPPORTED", ["S1", "S9"], {"S1": judge("S1", "supports")}) == "unknown_source"


def test_quote_missing_from_the_excerpt_is_rejected():
    judged = {"S1": judge("S1", "supports", quotes=["The bridge opened in 1931."])}
    assert check("SUPPORTED", ["S1"], judged) == "quote_not_found"
    judged = {"S1": judge("S1", "supports", quotes=["bridge opened in 1932"])}
    assert check("SUPPORTED", ["S1"], judged) is None


def test_a_verdict_needs_a_verified_quote_from_a_credible_source_on_its_side():
    # review finding: one credible source judged "supports" with no quote at all was accepted
    sun = ev("S1", "https://en.wikipedia.org/wiki/Sun", 0.80,
             snippet="The Sun is the star at the centre of the Solar System.", source_type="wikipedia")
    assert check("SUPPORTED", ["S1"], {"S1": judge("S1", "supports")}, evidence=(sun,)) == "no_quoted_support"
    quoted = {"S1": judge("S1", "supports", quotes=["The Sun is the star at the centre of the Solar System."])}
    assert check("SUPPORTED", ["S1"], quoted, evidence=(sun,)) is None
    # CONFLICTING needs a quoted source on each side
    judged = {"S1": judge("S1", "supports", quotes=[Q1]), "S2": judge("S2", "refutes")}
    assert check("CONFLICTING_EVIDENCE", ["S1", "S2"], judged) == "no_quoted_support"


def test_a_weak_source_alone_cannot_decide():
    assert check("REFUTED", ["S3"], {"S3": judge("S3", "refutes")}) == "no_credible_support"


def test_citing_a_source_with_the_opposite_stance_is_rejected():
    judged = {"S1": judge("S1", "supports"), "S3": judge("S3", "refutes")}
    assert check("SUPPORTED", ["S1", "S3"], judged) == "cites_opposite"


def test_two_strong_sources_against_one_weak_blog_is_accepted():
    judged = {"S1": judge("S1", "supports", quotes=[Q1]), "S2": judge("S2", "supports"), "S3": judge("S3", "refutes")}
    assert check("SUPPORTED", ["S1", "S2"], judged) is None


def test_credible_sources_on_both_sides_must_be_conflicting():
    judged = {"S1": judge("S1", "supports", quotes=[Q1]), "S2": judge("S2", "refutes", quotes=[Q1])}
    assert check("SUPPORTED", ["S1"], judged) == "credible_opposition"
    assert check("CONFLICTING_EVIDENCE", ["S1", "S2"], judged) is None


FIX_TEXT = "The 2011 result was later withdrawn after a timing error was found."
CORRECTION = ev("S1", "https://www.nature.com/a", 0.82, snippet=FIX_TEXT)


def test_superseded_source_needs_its_correction_cited():
    judged = {"S1": judge("S1", "refutes", quotes=[FIX_TEXT]), "S2": judge("S2", "supports")}
    sources = (CORRECTION, STRONG_2, WEAK)
    outdated = [SupersededSource(source_id="S2", corrected_by="S1")]
    assert check("REFUTED", ["S1"], judged, evidence=sources, superseded=outdated) is None
    not_cited = [SupersededSource(source_id="S2", corrected_by="S3")]
    assert check("REFUTED", ["S1"], judged, evidence=sources, superseded=not_cited) == "bad_superseded"


def test_a_correction_must_quote_a_correction_from_a_separate_work():
    # review finding: any credible disagreement could be set aside as "superseded"
    judged = {"S1": judge("S1", "refutes", quotes=[Q1]), "S2": judge("S2", "supports")}
    outdated = [SupersededSource(source_id="S2", corrected_by="S1")]
    assert check("REFUTED", ["S1"], judged, superseded=outdated) == "bad_superseded"
    # the correcting quote must come from a different work than the set-aside source
    copy = ev("S2", "https://www.nature.com/a", 0.82, snippet="Neutrinos were faster than light.")
    judged = {"S1": judge("S1", "refutes", quotes=[FIX_TEXT]), "S2": judge("S2", "supports")}
    assert check("REFUTED", ["S1"], judged, evidence=(CORRECTION, copy),
                 superseded=outdated) == "bad_superseded"


def test_justification_names_a_set_aside_source():
    ctx = context(CORRECTION, STRONG_2)
    a = assessment([judge("S1", "refutes", quotes=[FIX_TEXT]), judge("S2", "supports")],
                   proposed_verdict="REFUTED", cited_source_ids=["S1"], verdict_reasoning="It was withdrawn.",
                   superseded_sources=[SupersededSource(source_id="S2", corrected_by="S1")])
    result = workflow.build_claim_result(CLAIM, ctx, a, "basic", method="model_checked")
    assert result.verdict == "REFUTED" and result.verdict_check == "accepted"
    names = {e.source_id: e.source_name for e in result.evidence_list}
    assert f"Set aside as outdated: {names['S2']} (corrected by {names['S1']})." in result.justification


def test_a_weak_or_off_side_source_cannot_supersede_a_credible_one():
    # S2 (0.80) supports; a 0.50 blog cannot be the correction that sets it aside
    judged = {"S1": judge("S1", "refutes", quotes=[Q1]), "S2": judge("S2", "supports"), "S3": judge("S3", "refutes")}
    by_blog = [SupersededSource(source_id="S2", corrected_by="S3")]
    assert check("REFUTED", ["S1", "S3"], judged, superseded=by_blog) == "bad_superseded"
    # nor a credible source that does not take the verdict's side
    judged = {"S1": judge("S1", "refutes", quotes=[Q1]), "S2": judge("S2", "supports"), "S4": judge("S4", "neutral")}
    neutral = ev("S4", "https://www.reuters.com/d", 0.85)
    off_side = [SupersededSource(source_id="S2", corrected_by="S4")]
    assert check("REFUTED", ["S1", "S4"], judged, evidence=(STRONG_1, STRONG_2, WEAK, neutral),
                 superseded=off_side) == "bad_superseded"


def test_irrelevant_evidence_cannot_support_a_true_claim():
    judged = {"S1": judge("S1", "supports", applies=False), "S2": judge("S2", "unclear", applies=False)}
    assert check("SUPPORTED", ["S1"], judged) == "no_credible_support"


def test_conflicting_needs_separate_works_on_both_sides():
    same_page = (ev("S1", "https://www.nature.com/a", 0.82), ev("S2", "https://www.nature.com/a", 0.82, "Other text."))
    judged = {"S1": judge("S1", "supports"), "S2": judge("S2", "refutes")}
    assert check("CONFLICTING_EVIDENCE", ["S1", "S2"], judged, evidence=same_page) == "conflicting_one_side"
    assert check("CONFLICTING_EVIDENCE", ["S1"], {"S1": judge("S1", "supports")}) == "conflicting_one_side"


def test_insufficient_needs_no_citations():
    assert check("INSUFFICIENT_INFORMATION", [], {}) is None


def test_reason_is_cut_to_the_cap_not_rejected():
    long = ClaimAssessment(judgments=[], proposed_verdict="SUPPORTED", verdict_reasoning="word " * 200)
    assert 0 < len(long.verdict_reasoning) <= VERDICT_REASON_MAX + 1
    three = ClaimAssessment(judgments=[], verdict_reasoning="One. Two. Three.")
    assert three.verdict_reasoning == "One. Two."


def test_reason_keeps_its_limitation_sentence_whole():
    # A typical two-sentence reason (finding + limitation) of about 340 characters
    first = "The reference excerpt identifies remote-work challenges to cohesion, communication and " \
            "information sharing, while the onboarding sources describe disorientation for new hires."
    second = "The evidence is mostly general and not methodologically detailed, but it supports the " \
             "claim's modest wording about what remote working can do to collaboration."
    assessment = ClaimAssessment(judgments=[], verdict_reasoning=f"{first} {second}")
    assert assessment.verdict_reasoning == f"{first} {second}"


def test_a_second_sentence_that_does_not_fit_is_dropped_not_cut():
    first = "The excerpt states the claim directly."
    second = "It adds " + "detail " * 80 + "at the end."
    assessment = ClaimAssessment(judgments=[], verdict_reasoning=f"{first} {second}")
    assert assessment.verdict_reasoning == first


# --- in the workflow --------------------------------------------------------------------

def context(*sources):
    ctx = ClaimRunContext(claim=CLAIM)
    ok = SearchStatus(tool="web_search", status="success", results_count=len(sources))
    ctx.add_results([s.model_copy(update={"source_id": None}) for s in sources], [], [],
                    SearchStatusSummary(web_search=ok))
    return ctx


def assessment(judgments, **proposal):
    return ClaimAssessment(judgments=judgments, **proposal)


def test_accepted_proposal_decides_with_one_credible_source():
    ctx = context(STRONG_1, WEAK)
    a = assessment([judge("S1", "supports", quotes=[Q1]), judge("S2", "unclear", applies=False)],
                   proposed_verdict="SUPPORTED", cited_source_ids=["S1"], verdict_reasoning="Source S1 says so.")
    result = workflow.build_claim_result(CLAIM, ctx, a, "basic", method="model_checked")
    assert result.verdict == "SUPPORTED" and result.verdict_check == "accepted"
    assert result.confidence == 0.60  # still computed by code
    assert "Source S1 says so." in result.justification


def test_source_ids_in_the_ai_reason_are_shown_as_source_names():
    ctx = context(STRONG_1, WEAK)
    a = assessment([judge("S1", "supports", quotes=[Q1]), judge("S2", "unclear", applies=False)],
                   proposed_verdict="SUPPORTED", cited_source_ids=["S1"],
                   verdict_reasoning="S1 states it; S2 (S2) is off topic, unlike S12.")
    result = workflow.build_claim_result(CLAIM, ctx, a, "basic", method="model_checked")
    name = {e.source_id: e.source_name for e in result.evidence_list}
    assert result.justification.startswith(
        f"{name['S1']} states it; {name['S2']} ({name['S2']}) is off topic, unlike S12.")


def test_rejected_proposal_falls_back_to_the_rule():
    ctx = context(STRONG_1, WEAK)
    a = assessment([judge("S1", "unclear"), judge("S2", "refutes")],
                   proposed_verdict="REFUTED", cited_source_ids=["S2"], verdict_reasoning="A blog disagrees.")
    result = workflow.build_claim_result(CLAIM, ctx, a, "basic", method="model_checked")
    assert result.verdict == "INSUFFICIENT_INFORMATION"
    assert result.verdict_check == "no_credible_support"
    assert "was not used" in result.justification


def test_rule_method_ignores_the_proposal():
    judgments = [judge("S1", "supports"), judge("S2", "unclear", applies=False)]
    plain = workflow.build_claim_result(CLAIM, context(STRONG_1, WEAK), assessment(judgments), "comprehensive")
    with_proposal = workflow.build_claim_result(
        CLAIM, context(STRONG_1, WEAK),
        assessment(judgments, proposed_verdict="SUPPORTED", cited_source_ids=["S1"], verdict_reasoning="r"),
        "comprehensive", method="rule")
    drop = {"metacognitive_detail": {"timestamp"}}
    assert plain.model_dump(exclude=drop) == with_proposal.model_dump(exclude=drop)
    assert plain.verdict == "INSUFFICIENT_INFORMATION" and plain.verdict_check is None


def test_method_b_makes_one_model_call_per_claim_and_asks_for_a_verdict(monkeypatch):
    calls, prompts = [], []

    async def fake_search(*_, **__):
        return [STRONG_1.model_copy(update={"source_id": None})], SearchStatus(
            tool="web_search", status="success", results_count=1)

    async def nothing(*_, **__):
        return [], SearchStatus(tool="wikipedia", status="no_results", results_count=0)

    async def fake_run(agent, prompt, context=None, **_):
        calls.append(prompt)
        prompts.append(agent.instructions)
        args = '{"claim": "x"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(
            ToolContext(context=context, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
            args)

        class Run:
            final_output = assessment([judge("S1", "supports", quotes=[Q1])], proposed_verdict="SUPPORTED",
                                      cited_source_ids=["S1"], verdict_reasoning="It says so.")
        return Run()

    settings = workflow.load_tool_settings()
    settings["performance_cost_controls"]["verdict_method"] = "model_checked"
    monkeypatch.setattr(workflow, "load_tool_settings", lambda: settings)
    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    monkeypatch.setattr(tools.tavily_client, "search_async", fake_search)
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", nothing)
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", nothing)

    result = asyncio.run(workflow.verify_claims("x", selected_claim_texts=["claim A", "claim B"]))
    assert len(calls) == 2
    assert all("proposed_verdict" in p for p in prompts)
    assert [r.verdict for r in result.claim_results] == ["SUPPORTED", "SUPPORTED"]


def test_rule_method_prompt_has_no_verdict_request(monkeypatch):
    prompts = []

    async def fake_run(agent, prompt, context=None, **_):
        prompts.append(prompt)

        class Run:
            final_output = ClaimAssessment(judgments=[])
        return Run()

    from evals.verdicts import verdict_method

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    with verdict_method("rule"):
        asyncio.run(workflow.verify_claims("x", selected_claim_texts=["claim A"]))
    assert prompts and "proposed_verdict" not in prompts[0]


def test_verdict_method_setting_defaults_to_model_guided_and_is_validated(monkeypatch, tmp_path):
    # Model-led evidence quality is the default; legacy saved methods remain reproducible.
    from app.core import tool_settings

    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))
    assert tool_settings.load_tool_settings()["performance_cost_controls"]["verdict_method"] == "model_guided"
    import pytest
    with pytest.raises(ValueError):
        tool_settings.save_tool_settings({"performance_cost_controls": {"verdict_method": "vote"}})
    tool_settings.save_tool_settings({"performance_cost_controls": {"verdict_method": "rule"}})
    # a save that does not send the key keeps the saved method
    tool_settings.save_tool_settings({"performance_cost_controls": {"reasoning_level": "low"}})
    assert tool_settings.load_tool_settings()["performance_cost_controls"]["verdict_method"] == "rule"


def test_settings_api_shows_and_saves_the_verdict_method(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.api import routes
    from main import app

    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))
    app.dependency_overrides[routes.require_admin] = lambda: None
    try:
        client = TestClient(app)
        config = client.get("/api/config/settings").json()
        assert config["basic"]["verdict_method"] == "model_guided"
        assert config["ranges"]["verdict_method_options"] == ["model_guided", "model_checked", "rule"]
        body = {
            "basic": {k: config["basic"][k] for k in ("max_claims_to_verify_per_run", "max_claims_to_extract",
                                                      "max_web_sources", "max_wikipedia_sources",
                                                      "max_fact_check_sources", "low_priority_max")},
            "performance_cost_controls": {"model_choice": "gpt-6-luna", "reasoning_level": "medium",
                                          "per_claim_timeout_seconds": 90, "tavily_search_depth": "basic",
                                          "verdict_method": "rule"},
        }
        body["comprehensive"] = body["basic"]
        assert client.put("/api/config/settings", json=body).status_code == 200
        assert client.get("/api/config/settings").json()["basic"]["verdict_method"] == "rule"
    finally:
        app.dependency_overrides.clear()


def test_no_proposal_is_explained_and_the_rule_decides():
    ctx = context(STRONG_1, WEAK)
    a = assessment([judge("S1", "supports"), judge("S2", "unclear", applies=False)])
    result = workflow.build_claim_result(CLAIM, ctx, a, "basic", method="model_checked")
    assert result.verdict == "INSUFFICIENT_INFORMATION" and result.verdict_check == "no_proposal"
    assert "did not propose a verdict" in result.justification
