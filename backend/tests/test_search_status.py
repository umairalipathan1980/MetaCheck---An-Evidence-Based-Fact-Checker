"""Search statuses must belong to the claim that ran the search.

Runs the real verify_claims and evidence tool; only the search providers and
the model are faked, so no network calls or API keys are needed.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from agents.tool_context import ToolContext  # noqa: E402

from app.core import tools, workflow  # noqa: E402
from app.core.models import SearchStatus  # noqa: E402

# claim -> (result count, search delay in seconds). A finishes first, C last, and
# every "model" keeps writing until after C's search has finished.
CLAIMS = {"claim A": (1, 0.01), "claim B": (2, 0.03), "claim C": (3, 0.05)}
VERDICT_DELAY = 0.2


class FakeRunResult:
    def __init__(self, new_items):
        self.new_items = new_items
        self.final_output = None


@pytest.fixture
def run_claims(monkeypatch):
    """Return a function that verifies claims and captures each claim's status."""
    failing = set()

    def fake_search(tool):
        async def search(claim, **_):
            count, delay = CLAIMS[claim]
            await asyncio.sleep(delay)
            if claim in failing:
                return [], SearchStatus(tool=tool, status="error", error_message="HTTP 500")
            return [], SearchStatus(tool=tool, status="success", results_count=count)

        return search

    monkeypatch.setattr(tools.tavily_client, "search_async", fake_search("web_search"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", fake_search("wikipedia"))
    monkeypatch.setattr(
        tools.google_fact_check_client, "search_fact_checks_async", fake_search("google_fact_check")
    )

    async def fake_run(agent, prompt, context=None, **_):
        claim = prompt.rsplit("Claim to verify: ", 1)[1]
        arguments = json.dumps({"claim": claim})
        context = ToolContext(
            context=context,
            tool_name="comprehensive_evidence_tool",
            tool_call_id=claim,
            tool_arguments=arguments,
        )
        await tools.comprehensive_evidence_tool.on_invoke_tool(context, arguments)
        await asyncio.sleep(VERDICT_DELAY)
        return FakeRunResult([])

    monkeypatch.setattr(workflow.Runner, "run", fake_run)

    def run(claims, fail=()):
        failing.update(fail)
        return asyncio.run(
            workflow.verify_claims("text", mode="basic", selected_claim_texts=list(claims))
        )

    return run


def test_concurrent_claims_report_their_own_result_counts(run_claims):
    status = run_claims(CLAIMS).search_status

    assert status.web_search.results_count == 6
    assert status.wikipedia.results_count == 6
    assert status.google_fact_check.results_count == 6


def test_a_failed_search_is_not_hidden_by_other_claims(run_claims):
    status = run_claims(CLAIMS, fail={"claim A"}).search_status

    assert status.web_search.status == "error"
    assert status.web_search.error_message == "HTTP 500"
    assert status.web_search.results_count == 5
