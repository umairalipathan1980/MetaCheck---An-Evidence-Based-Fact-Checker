"""A formulated web query replaces one search without changing the assertion."""

import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from agents.tool_context import ToolContext

from app.core import tools
from app.core.evidence import ClaimRunContext
from app.core.models import SearchStatus


@pytest.mark.parametrize("web_query", [
    "independent evaluations of treatment effects in adults",
    "", "   ",
])
def test_web_query_is_separate_from_original_claim_and_replaces_only_one_search(monkeypatch, web_query):
    calls = []

    def provider(name):
        async def search(query, **options):
            calls.append((name, query, options))
            return [], SearchStatus(tool=name, status="no_results", results_count=0)
        return search

    monkeypatch.setattr(tools.tavily_client, "search_async", provider("web_search"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", provider("wikipedia"))
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", provider("google_fact_check"))

    claim = "The treatment always improves recovery in adults."
    ctx = ClaimRunContext(claim=claim, topic="Treatment trial", wikipedia_query="Clinical trial",
                          limit_initial_search=True)
    args = json.dumps({"claim": "A reworded tool argument, not the original assertion.",
                       "mode": "basic", "web_query": web_query})

    async def run():
        for call_id in ("first", "repeated"):
            await tools.comprehensive_evidence_tool.on_invoke_tool(ToolContext(
                context=ctx, tool_name="comprehensive_evidence_tool", tool_call_id=call_id,
                tool_arguments=args), args)

    asyncio.run(run())
    assert Counter(name for name, _, _ in calls) == {
        "web_search": 1, "wikipedia": 1, "google_fact_check": 1,
    }
    found = {name: (query, options) for name, query, options in calls}
    assert found["web_search"][0] == (web_query.strip() or claim)
    assert found["google_fact_check"][0] == claim
    assert found["wikipedia"][0] == claim
    assert found["wikipedia"][1]["topic"] == "Clinical trial"
    assert ctx.claim == claim


def test_a_formulated_web_query_retains_the_text_topic_when_it_omits_it(monkeypatch):
    queries = {}

    def provider(name):
        async def search(query, **_):
            queries[name] = query
            return [], SearchStatus(tool=name, status="no_results", results_count=0)
        return search

    monkeypatch.setattr(tools.tavily_client, "search_async", provider("web_search"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", provider("wikipedia"))
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", provider("google_fact_check"))
    claim = "Some trials have reported reductions in burnout."
    ctx = ClaimRunContext(claim=claim, topic="Four-day working week")
    args = json.dumps({"claim": claim, "web_query": "controlled studies burnout outcomes"})
    asyncio.run(tools.comprehensive_evidence_tool.on_invoke_tool(ToolContext(
        context=ctx, tool_name="comprehensive_evidence_tool", tool_call_id="one",
        tool_arguments=args), args))
    assert queries == {
        "web_search": "Four-day working week: controlled studies burnout outcomes",
        "wikipedia": claim,
        "google_fact_check": "Four-day working week: " + claim,
    }
