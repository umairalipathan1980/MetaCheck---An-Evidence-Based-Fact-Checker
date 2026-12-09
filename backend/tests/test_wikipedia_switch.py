"""Wikipedia can be switched off per mode; source limits go up to 10; the
Wikipedia title suggested at extraction reaches the Wikipedia search.

Runs the real settings, API routes, verify_claims and evidence tool; the search
providers and the model are faked, so no network calls or API keys are needed.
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

from app.core import tool_settings, tools, workflow  # noqa: E402
from app.core.evidence import ClaimRunContext, outcome_for  # noqa: E402
from app.core.models import Claim, ClaimList, SearchStatus, SearchStatusSummary  # noqa: E402


@pytest.fixture
def settings_file(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(path))
    return path


def save_basic(**changes):
    return tool_settings.save_tool_settings({"verification_scope": {"basic": changes}})


# --- settings ------------------------------------------------------------------------------

def test_wikipedia_is_on_by_default(settings_file):
    loaded = tool_settings.load_tool_settings()["verification_scope"]
    assert loaded["basic"]["wikipedia_enabled"] is True
    assert loaded["comprehensive"]["wikipedia_enabled"] is True


def test_wikipedia_can_be_switched_off_per_mode(settings_file):
    save_basic(wikipedia_enabled=False)
    loaded = tool_settings.load_tool_settings()["verification_scope"]
    assert loaded["basic"]["wikipedia_enabled"] is False
    assert loaded["comprehensive"]["wikipedia_enabled"] is True


def test_the_switch_must_be_true_or_false(settings_file):
    with pytest.raises(ValueError, match="wikipedia_enabled"):
        save_basic(wikipedia_enabled="no")


@pytest.mark.parametrize("key", ["max_web_sources", "max_wikipedia_sources", "max_fact_check_sources"])
def test_each_source_allows_up_to_ten_results(settings_file, key):
    assert save_basic(**{key: 10})["verification_scope"]["basic"][key] == 10
    with pytest.raises(ValueError, match="between 1 and 10"):
        save_basic(**{key: 11})
    with pytest.raises(ValueError, match="between 1 and 10"):
        save_basic(**{key: 0})


# --- evidence tool and workflow --------------------------------------------------------------

@pytest.fixture
def searches(monkeypatch):
    """Fake providers; returns the Wikipedia calls made, as (claim, topic)."""
    wiki_calls = []

    def fake(tool):
        async def search(claim, **kwargs):
            if tool == "wikipedia":
                wiki_calls.append((claim, kwargs.get("topic")))
            return [], SearchStatus(tool=tool, status="success", results_count=1)
        return search

    monkeypatch.setattr(tools.tavily_client, "search_async", fake("web_search"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", fake("wikipedia"))
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", fake("google_fact_check"))

    async def fake_run(agent, prompt, context=None, **_):
        claim = prompt.rsplit("Claim to verify: ", 1)[1]
        arguments = json.dumps({"claim": claim})
        tool_context = ToolContext(context=context, tool_name="comprehensive_evidence_tool",
                                   tool_call_id=claim, tool_arguments=arguments)
        await tools.comprehensive_evidence_tool.on_invoke_tool(tool_context, arguments)

        class Result:
            final_output = None
            new_items = []
        return Result()

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    return wiki_calls


def verify(claims, **kwargs):
    return asyncio.run(workflow.verify_claims("text", mode="basic", selected_claim_texts=claims, **kwargs))


def test_switched_off_wikipedia_is_not_searched_and_reports_disabled(settings_file, searches):
    save_basic(wikipedia_enabled=False)
    result = verify(["claim A", "claim B"])
    assert searches == []
    assert result.search_status.wikipedia.status == "disabled"
    assert result.search_status.web_search.status == "success"


def test_the_suggested_title_reaches_the_wikipedia_search(settings_file, searches):
    verify(["claim A", "claim B"], wikipedia_queries={"claim A": " Topic A "})
    assert sorted(searches) == [("claim A", "Topic A"), ("claim B", "")]


def test_extraction_inside_verify_passes_its_titles_on(settings_file, searches, monkeypatch):
    real_run = workflow.Runner.run

    async def run(agent, prompt, **kwargs):
        if agent is workflow.claim_extractor:
            class Extracted:
                final_output = ClaimList(claims=[Claim(text="claim A", wikipedia_query="Topic A")])
            return Extracted()
        return await real_run(agent, prompt, **kwargs)

    monkeypatch.setattr(workflow.Runner, "run", run)
    asyncio.run(workflow.verify_claims("text", mode="basic"))
    assert searches == [("claim A", "Topic A")]


def test_a_switched_off_source_does_not_count_as_a_failed_search():
    def ctx(wiki):
        record = ClaimRunContext(claim="c")
        record.statuses.append(SearchStatusSummary(
            web_search=SearchStatus(tool="web_search", status="error"),
            wikipedia=SearchStatus(tool="wikipedia", status=wiki),
            google_fact_check=SearchStatus(tool="google_fact_check", status="error")))
        return record

    assert outcome_for(ctx("disabled"), None, False) == "search_failed"
    assert outcome_for(ctx("no_results"), None, False) == "no_evidence"


# --- API -------------------------------------------------------------------------------------

@pytest.fixture
def client(settings_file):
    from fastapi.testclient import TestClient
    from app.api import routes
    from main import app

    app.dependency_overrides[routes.require_admin] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def settings_body(client, **basic_changes):
    config = client.get("/api/config/settings").json()
    fields = ("max_claims_to_verify_per_run", "max_claims_to_extract", "max_web_sources",
              "max_wikipedia_sources", "max_fact_check_sources", "wikipedia_enabled", "low_priority_max")
    body = {mode: {k: config[mode][k] for k in fields} for mode in ("basic", "comprehensive")}
    body["basic"].update(basic_changes)
    body["performance_cost_controls"] = {"model_choice": "gpt-6-luna", "reasoning_level": "medium",
                                         "per_claim_timeout_seconds": 90, "tavily_search_depth": "basic"}
    return body


def test_settings_page_reads_and_saves_the_switch_and_the_new_range(client):
    config = client.get("/api/config/settings").json()
    assert config["basic"]["wikipedia_enabled"] is True and config["ranges"]["max_sources"] == "1-10"
    body = settings_body(client, wikipedia_enabled=False, max_web_sources=8)
    assert client.put("/api/config/settings", json=body).status_code == 200
    saved = client.get("/api/config/settings").json()["basic"]
    assert saved["wikipedia_enabled"] is False and saved["max_web_sources"] == 8
    assert client.put("/api/config/settings", json=settings_body(client, max_web_sources=11)).status_code == 422


def test_extract_returns_each_claims_wikipedia_title(client, monkeypatch):
    from app.api import routes

    async def extract(text, mode="basic"):
        return ClaimList(claims=[Claim(text="claim A", wikipedia_query="Topic A")])

    monkeypatch.setattr(routes, "run_claim_extraction", extract)
    claims = client.post("/api/extract", json={"text": "claim A", "mode": "basic"}).json()["claims"]
    assert claims[0]["wikipedia_query"] == "Topic A"


def test_verify_passes_the_titles_on(client, monkeypatch):
    from app.api import routes
    received = {}

    async def run(text, **kwargs):
        received.update(kwargs)
        return workflow.FinalAssessment(input_text=text, total_claims=0, claim_results=[],
                                        overall_credibility="", mode="basic")

    monkeypatch.setattr(routes, "run_verification", run)
    body = {"text": "claim A", "mode": "basic", "selected_claim_texts": ["claim A"],
            "wikipedia_queries": {"claim A": "Topic A"}}
    assert client.post("/api/verify", json=body).status_code == 200
    assert received["wikipedia_queries"] == {"claim A": "Topic A"}
