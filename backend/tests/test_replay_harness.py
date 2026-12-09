"""The replay harness feeds saved search results to the real workflow.

The model is faked here, so no network calls are made.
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
from app.core.models import ClaimAssessment  # noqa: E402
from evals.replay import agreement, replay  # noqa: E402

FIXTURE = [{
    "claim": "claim A",
    "inventory": [
        {"source_name": "Web", "source_type": "web_search", "url": "https://a.example.org/1",
         "snippet": "web text", "credibility_score": 0.85, "stance": "neutral"},
        {"source_name": "Wikipedia: A", "source_type": "wikipedia", "url": "https://en.wikipedia.org/wiki/A",
         "snippet": "wiki text", "credibility_score": 0.8, "stance": "neutral"},
    ],
}]


def test_replay_feeds_fixture_sources(monkeypatch):
    async def fake_run(agent, prompt, context=None, **_):
        args = '{"claim": "claim A"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(
            ToolContext(context=context, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
            args,
        )

        class Run:
            final_output = ClaimAssessment(judgments=[])

        return Run()

    async def no_network(*_, **__):
        raise AssertionError("network search called")

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    monkeypatch.setattr(tools.tavily_client, "search_async", no_network)

    rows = asyncio.run(replay(FIXTURE, "basic", repeats=2))

    assert [r["repeat"] for r in rows] == [0, 1]
    for row in rows:
        assert row["claim"] == "claim A"
        assert row["record"] == {
            "https://a.example.org/1": "web text",
            "https://en.wikipedia.org/wiki/A": "wiki text",
        }
    assert tools.tavily_client.search_async is no_network  # restored afterwards


def test_items_sharing_a_claim_each_replay_their_own_sources(monkeypatch):
    # a weak-evidence copy of a claim must not replace the original's sources
    from evals.verdicts import summarize

    async def fake_run(agent, prompt, context=None, **_):
        args = '{"claim": "claim A"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(
            ToolContext(context=context, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
            args)

        class Run:
            final_output = ClaimAssessment(judgments=[])
        return Run()

    weak = {"id": "a1w", "claim": "claim A", "inventory": [
        {"source_name": "Blog", "source_type": "web_search", "url": "https://blog.example.com/1",
         "snippet": "blog text", "credibility_score": 0.5, "stance": "neutral"}]}
    fixture = [{**FIXTURE[0], "id": "a1"}, weak]
    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    rows = asyncio.run(replay(fixture, "basic", repeats=1))
    by_id = {r["id"]: r["record"] for r in rows}
    assert set(by_id["a1"]) == {"https://a.example.org/1", "https://en.wikipedia.org/wiki/A"}
    assert set(by_id["a1w"]) == {"https://blog.example.com/1"}
    # the scorer matches rows to items by id, not by claim text
    items = [{**i, "truth": "true", "evidence_verdict": "INSUFFICIENT_INFORMATION", "evidence_acceptable": [],
              "source_labels": {}} for i in fixture]
    assert summarize(items, rows)["verdicts"] == {"a1": ["INSUFFICIENT_INFORMATION"],
                                                   "a1w": ["INSUFFICIENT_INFORMATION"]}


def test_replay_rows_record_the_checked_proposal(monkeypatch):
    from app.core.models import SourceJudgment
    from evals.verdicts import verdict_method

    async def fake_run(agent, prompt, context=None, **_):
        args = '{"claim": "claim A"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(
            ToolContext(context=context, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
            args,
        )

        class Run:
            final_output = ClaimAssessment(
                judgments=[SourceJudgment(source_id="S1", stance="supports", applies_to_claim=True,
                                          key_quotes=["wiki text"]),
                           SourceJudgment(source_id="S2", stance="unclear", applies_to_claim=False)],
                proposed_verdict="SUPPORTED", cited_source_ids=["S1"], verdict_reasoning="r")
        return Run()

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    before = workflow.load_tool_settings
    with verdict_method("model_checked"):
        assert workflow.load_tool_settings()["performance_cost_controls"]["verdict_method"] == "model_checked"
        rows = asyncio.run(replay(FIXTURE, "basic", repeats=1))
    assert workflow.load_tool_settings is before  # the patch is undone
    row = rows[0]
    assert row["verdict"] == "SUPPORTED" and row["check"] == "accepted"
    assert row["proposed"] == "SUPPORTED" and row["cited"] == ["S1"]


def test_agreement():
    a = [{"claim": "c", "judgments": {"S1": (True, "supports"), "S2": (False, "neutral")}}]
    b = [{"claim": "c", "judgments": {"S1": (True, "supports"), "S2": (True, "refutes")}}]
    assert agreement(a, b) == 0.5


def test_saved_web_sources_are_rescored_with_the_current_list():
    from evals.replay import rescored

    saved = {"source_name": "A paper", "source_type": "web_search", "url": "https://www.researchgate.net/publication/1",
             "snippet": "text", "credibility_score": 0.80}
    assert rescored(saved).credibility_score == 0.60
    wiki = {"source_name": "Wikipedia: A", "source_type": "wikipedia", "url": "https://en.wikipedia.org/wiki/A",
            "snippet": "text", "credibility_score": 0.80}
    assert rescored(wiki).credibility_score == 0.80


def test_replay_records_one_run_time_and_tokens_without_network(monkeypatch):
    import importlib
    from types import SimpleNamespace
    replay_module=importlib.import_module("evals.replay")
    ticks=iter([1.0,3.0])
    monkeypatch.setattr(replay_module,"time",SimpleNamespace(time=lambda:next(ticks)))
    async def no_network(*args,**kw):
        raise AssertionError("saved replay attempted a paid network search")
    async def run(agent,prompt,context=None,**kw):
        args='{"claim":"claim A"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(ToolContext(
            context=context,tool_name="comprehensive_evidence_tool",tool_call_id="1",tool_arguments=args),args)
        return SimpleNamespace(final_output=ClaimAssessment(judgments=[]),
                               context_wrapper=SimpleNamespace(usage=SimpleNamespace(output_tokens=13)))
    monkeypatch.setattr(tools.tavily_client,"search_async",no_network)
    monkeypatch.setattr(workflow.Runner,"run",run)
    row=asyncio.run(replay(FIXTURE,"basic",repeats=1))[0]
    assert row["model_runs"] == 1 and row["model_seconds"] == 2.0 and row["output_tokens"] == 13
    assert len(row["record"]) == 2 and tools.tavily_client.search_async is no_network
    assert "followup_searches" not in row and "rechecks" not in row


def test_failed_assessment_is_recorded_as_one_attempt_not_a_successful_abstention(monkeypatch):
    async def run(agent,prompt,context=None,**kw):
        args='{"claim":"claim A"}'
        await tools.comprehensive_evidence_tool.on_invoke_tool(ToolContext(
            context=context,tool_name="comprehensive_evidence_tool",tool_call_id="1",tool_arguments=args),args)
        raise RuntimeError("assessment failed")
    monkeypatch.setattr(workflow.Runner,"run",run)
    row=asyncio.run(replay(FIXTURE,"basic",repeats=1))[0]
    assert row["model_runs"] == 1 and row["assessment_error"] == "RuntimeError"
    assert row["assessment"] is None and len(row["record"]) == 2
    assert row["result"]["confidence"] == 0
