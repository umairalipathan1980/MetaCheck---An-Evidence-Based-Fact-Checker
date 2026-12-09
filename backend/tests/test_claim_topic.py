"""A claim is searched and judged with the title of the text it comes from,
and web results with no text of their own are not kept.

Searches and the model are faked; no network calls are made.
"""

import asyncio
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from agents.tool_context import ToolContext  # noqa: E402

from app.core import clients, tools, workflow  # noqa: E402
from app.core.evidence import ClaimRunContext  # noqa: E402
from app.core.models import SearchStatus  # noqa: E402

TITLED = "Four-day working week\nOrganizations have tried four-day weeks. Some trials have reported reductions in burnout."


# --- the title of the text ------------------------------------------------------

def test_title_is_a_short_first_line_without_sentence_end():
    assert workflow.text_title(TITLED) == "Four-day working week"
    assert workflow.text_title("  \nUrban green spaces and public health\n\nTrees cool cities.") == \
        "Urban green spaces and public health"


def test_text_without_title_has_none():
    assert workflow.text_title("Trees cool cities. Parks help health.") == ""
    assert workflow.text_title("Trees cool cities.\nParks help health.") == ""  # first line is a sentence
    assert workflow.text_title("Four-day working week") == ""  # nothing after it
    long_line = "This first line has far too many words to be the title of the text at all really"
    assert workflow.text_title(long_line + "\nMore text.") == ""


# --- the search query -----------------------------------------------------------

def test_title_is_added_to_a_claim_that_does_not_name_the_topic():
    assert clients.query_with_topic("Some trials have reported reductions in burnout.", "Four-day working week") \
        == "Four-day working week: Some trials have reported reductions in burnout."


def test_claim_naming_the_topic_is_searched_as_it_is():
    claim = "Organizations have experimented with four-day working weeks."
    assert clients.query_with_topic(claim, "Four-day working week") == claim
    assert clients.query_with_topic(claim, "") == claim


def test_web_and_fact_check_searches_use_the_title(monkeypatch):
    queries = {}

    async def web(query, **_):
        queries["web"] = query
        return [], SearchStatus(tool="web_search", status="no_results", results_count=0)

    async def wiki(query, **_):
        queries["wiki"] = query
        return [], SearchStatus(tool="wikipedia", status="no_results", results_count=0)

    async def fact(query, **_):
        queries["fact"] = query
        return [], SearchStatus(tool="google_fact_check", status="no_results", results_count=0)

    monkeypatch.setattr(tools.tavily_client, "search_async", web)
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", wiki)
    monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", fact)

    claim = "Some trials have reported reductions in burnout."
    ctx = ClaimRunContext(claim=claim, topic="Four-day working week")
    args = '{"claim": "Some trials have reported reductions in burnout."}'
    asyncio.run(tools.comprehensive_evidence_tool.on_invoke_tool(
        ToolContext(context=ctx, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
        args))

    expected = "Four-day working week: " + claim
    assert queries == {"web": expected, "fact": expected, "wiki": claim}


def test_model_is_given_the_title_before_the_claim(monkeypatch):
    prompts = []

    class Result:
        final_output = None

    async def fake_run(agent, prompt, **_):
        prompts.append(prompt)
        return Result()

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    asyncio.run(workflow.verify_claims(TITLED, selected_claim_texts=["Some trials have reported reductions in burnout."]))
    assert prompts == ["Title of the text the claim comes from: Four-day working week\n"
                       "Claim to verify: Some trials have reported reductions in burnout."]


# --- web results without text ---------------------------------------------------

def test_web_results_without_text_of_their_own_are_dropped(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    results = [
        {"title": "Physical Activity and Mental Health", "url": "https://a.example.com/1", "score": 0.9,
         "content": "Title: Physical Activity and Mental Health"},
        {"title": "Benefits of Exercise", "url": "https://b.example.com/2", "score": 0.8,
         "content": "Benefits of Exercise"},
        {"title": "Weather in Global", "url": "https://c.example.com/3", "score": 0.7,
         "content": '{"location": {"name": "Global", "region": "X"}, "current": {"temp_c": 29.7}}'},
        {"title": "Exercise and memory", "url": "https://d.example.org/4", "score": 0.6,
         "content": "Title: Exercise and memory. Thirty minutes of exercise improved recall slightly."},
        {"title": "Other", "url": "https://e.example.org/5", "score": 0.5,
         "content": "An independent history of crewed lunar landings."},
    ]

    async def fake_post(self, url, json=None, **_):
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, status = asyncio.run(clients.TavilyClient().search_async("claim", max_results=5))
    assert [e.url for e in evidence] == ["https://d.example.org/4", "https://e.example.org/5"]
    assert status.results_count == 2


def test_text_starting_with_markdown_or_a_citation_mark_is_kept():
    assert clients.has_own_text("[Read the study](https://x.example.org) The trial found no improvement.", "T")
    assert clients.has_own_text("[1] The trial found no improvement.", "T")
    assert clients.has_own_text("[Editor's note] The trial found no improvement.", "T")


def test_raw_json_data_is_dropped_even_when_cut_short():
    assert not clients.has_own_text('{"location": {"name": "Global"}, "current": {"temp_c": 29.7', "T")
    assert not clients.has_own_text('[{"id": 1, "value": 3.5}, {"id": 2', "T")
    assert not clients.has_own_text('["alpha", "beta"]', "T")
