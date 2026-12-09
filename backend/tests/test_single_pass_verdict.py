"""Single-pass model verdicts retain source integrity without extra calls."""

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

from app.core import workflow, tools
from app.core.evidence import ClaimRunContext, combined_status
from app.core.models import ClaimAssessment, Evidence, SearchStatus, SearchStatusSummary, SourceJudgment


def source(url="https://institution.example.org/finding", text="The test found no effect.", score=0.6):
    return Evidence(source_name="Institution report", source_type="web_search", url=url,
                    snippet=text, credibility_score=score)


def judgment(sid="S1", text="The test found no effect."):
    return SourceJudgment(source_id=sid, stance="refutes", applies_to_claim=True,
                          key_quotes=[text], evidence_quality="strong",
                          evidence_quality_reasoning="The original report describes its own experimental result.")


def assessment(**updates):
    data = dict(judgments=[judgment()], proposed_verdict="REFUTED", proposed_confidence=0.85,
                cited_source_ids=["S1"], verdict_reasoning="The original test found no effect.")
    data.update(updates)
    return ClaimAssessment(**data)


def test_invalid_guided_proposal_cannot_be_replaced_by_a_source_vote():
    ctx = ClaimRunContext(claim="A claim")
    ctx.add_results([source(score=0.9), source(url="https://other.example.org/result", score=0.9)], [], [])
    a = assessment(judgments=[judgment(), judgment("S2")], cited_source_ids=["S99"])
    result = workflow.build_claim_result(ctx.claim, ctx, a, "comprehensive", "model_guided")
    assert result.verdict == "INSUFFICIENT_INFORMATION" and result.confidence == 0
    assert result.proposed_verdict == "REFUTED" and result.verdict_check == "unknown_source"
    assert "No factual verdict was accepted" in result.justification
    assert "source-count" not in result.metacognitive_detail.verdict_reasoning.confidence_reasoning

def test_guided_fact_check_interpretation_can_account_for_negated_reviewed_claim():
    text = 'Reviewed statement: "The archive did not open in 1932." Rating: False.'
    ctx = ClaimRunContext(claim="The archive opened in 1932.")
    ctx.add_results([], [], [source(text=text, score=0.95).model_copy(update={"source_type": "fact_check", "stance": "refutes"})])
    j = judgment(text=text).model_copy(update={"stance": "supports"})
    result = workflow.build_claim_result(ctx.claim, ctx, assessment(judgments=[j], proposed_verdict="SUPPORTED"), "basic", "model_guided")
    assert result.verdict == "SUPPORTED" and result.evidence_list[0].stance == "supports"

def test_model_cannot_repeat_the_initial_search_to_exceed_budget(monkeypatch):
    from agents.tool_context import ToolContext
    counts = []
    def provider(name):
        async def search(*args, **kw):
            counts.append(name)
            return [], SearchStatus(tool=name, status="no_results", results_count=0)
        return search
    monkeypatch.setattr(tools.tavily_client, "search_async", provider("web_search"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", provider("wikipedia"))
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", provider("google_fact_check"))
    ctx = ClaimRunContext(claim="A claim", limit_initial_search=True)
    async def run():
        args = '{"claim":"A claim","mode":"basic"}'
        for i in range(2):
            await tools.comprehensive_evidence_tool.on_invoke_tool(ToolContext(
                context=ctx, tool_name="comprehensive_evidence_tool", tool_call_id=str(i), tool_arguments=args), args)
    asyncio.run(run())
    assert sorted(counts) == ["google_fact_check", "web_search", "wikipedia"]

def test_missing_quality_and_confidence_are_inconsistencies_not_reputation_vetoes():
    from app.core.evidence import attach_judgments
    from app.core.verdict import review_model_verdict
    ctx = ClaimRunContext(claim="A claim")
    ctx.add_results([source()], [], [])
    a = assessment()
    a.judgments[0].evidence_quality_reasoning = ""
    reviewed = review_model_verdict(a, ctx.inventory, attach_judgments(ctx.inventory, a.judgments), "model_guided")
    assert reviewed.failed_check == "missing_quality_assessment"
    a.judgments[0].evidence_quality_reasoning = "An original account of the experiment."
    a.proposed_confidence = None
    assert review_model_verdict(a, ctx.inventory, attach_judgments(ctx.inventory, a.judgments), "model_guided").failed_check == "missing_confidence"


@pytest.mark.parametrize("kind,expected_check", [
    # an unexplained abstention is a soft finding: accepted, with a note
    ("valid", "accepted"), ("unexplained", "accepted"),
    ("bad_quote", "quote_not_found"), ("unknown_id", "unknown_source"),
])
def test_verification_is_one_assessment_even_when_legacy_retry_flags_are_true(monkeypatch, kind, expected_check):
    settings = copy.deepcopy(workflow.load_tool_settings())
    settings["performance_cost_controls"].update(verdict_method="model_guided",
        verdict_recheck_enabled=True, targeted_search_enabled=True)
    monkeypatch.setattr(workflow, "load_tool_settings", lambda: settings)
    calls=[]
    async def run(agent, prompt, context=None, **kw):
        calls.append(agent.name)
        assert kw["max_turns"] == 2
        context.add_results([source()], [], [])
        a=assessment()
        if kind == "unexplained":a.proposed_verdict="INSUFFICIENT_INFORMATION";a.cited_source_ids=[]
        if kind == "bad_quote":a.judgments[0].key_quotes=["Invented finding."]
        if kind == "unknown_id":a.cited_source_ids=["S99"]
        return SimpleNamespace(final_output=a)
    monkeypatch.setattr(workflow.Runner,"run",run)
    r=asyncio.run(workflow.verify_claims("text",selected_claim_texts=["A claim."])).claim_results[0]
    assert calls == ["metacognitive_orchestrator"] and r.verdict_check == expected_check
    assert len(r.evidence_list) == 1
    assert r.verdict == ("REFUTED" if kind == "valid" else "INSUFFICIENT_INFORMATION")
    assert bool(r.verdict_notes) == (kind == "unexplained")
    assert "verdict_rechecks" not in r.model_dump() and "followup_searches" not in r.model_dump()


@pytest.mark.parametrize("confidence", [0.55,0.9])
def test_clear_usable_single_source_can_produce_a_definite_verdict_at_model_confidence(confidence):
    ctx=ClaimRunContext(claim="A claim")
    ctx.add_results([source(score=0.6)],[],[])
    a=assessment(proposed_confidence=confidence)
    a.judgments[0].evidence_quality="limited"
    a.judgments[0].evidence_quality_reasoning="First-hand finding, but sample and methodology details are abbreviated."
    result=workflow.build_claim_result(ctx.claim,ctx,a,"basic","model_guided")
    assert result.verdict == "REFUTED" and result.verdict_check == "accepted"
    assert result.confidence == confidence


def test_removed_search_request_is_absent_from_model_output_schema():
    schema=ClaimAssessment.model_json_schema()
    assert "evidence_followup" not in schema["properties"]
    assert "EvidenceFollowup" not in schema.get("$defs",{})


def test_evidence_tool_is_not_offered_after_initial_search():
    from agents import RunContextWrapper
    ctx=ClaimRunContext(claim="A claim",limit_initial_search=True)
    wrapper=RunContextWrapper(context=ctx)
    enabled=tools.comprehensive_evidence_tool.is_enabled
    assert enabled(wrapper,None)
    ctx.initial_search_started=True
    assert not enabled(wrapper,None)



def test_model_led_agent_has_consistent_system_policy_and_required_output():
    from app.core.agents import build_verification_agent
    from app.core.models import VerdictAssessment
    from pydantic import ValidationError
    agent=build_verification_agent("model_guided","basic")
    assert agent.output_type is VerdictAssessment
    assert "DECISION: choose SUPPORTED or REFUTED" in agent.instructions
    assert "Do not write URLs, a verdict or a confidence score" not in agent.instructions
    schema=VerdictAssessment.model_json_schema()
    for key in ["proposed_verdict","proposed_confidence","verdict_reasoning"]:
        assert key in schema["required"]
    assert "anyOf" not in schema["properties"]["proposed_verdict"]
    with pytest.raises(ValidationError):VerdictAssessment(judgments=[])
    with pytest.raises(ValidationError):VerdictAssessment(judgments=[],proposed_verdict=None,proposed_confidence=None,verdict_reasoning="No decision.")


def test_workflow_gives_rules_to_agent_and_only_claim_to_user_message(monkeypatch):
    from app.core.models import VerdictAssessment
    calls=[]
    async def run(agent,prompt,context=None,**kw):
        calls.append(agent)
        assert prompt == "Claim to verify: A claim."
        assert agent.output_type is VerdictAssessment and "proposed_verdict" in agent.instructions
        assert "Do not write URLs, a verdict or a confidence score" not in agent.instructions
        context.add_results([source()],[],[])
        return SimpleNamespace(final_output=assessment())
    monkeypatch.setattr(workflow.Runner,"run",run)
    r=asyncio.run(workflow.verify_claims("text",selected_claim_texts=["A claim."])).claim_results[0]
    assert len(calls)==1 and r.verdict=="REFUTED" and r.verdict_check=="accepted"
