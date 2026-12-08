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


def test_agreement():
    a = [{"claim": "c", "judgments": {"S1": (True, "supports"), "S2": (False, "neutral")}}]
    b = [{"claim": "c", "judgments": {"S1": (True, "supports"), "S2": (True, "refutes")}}]
    assert agreement(a, b) == 0.5
