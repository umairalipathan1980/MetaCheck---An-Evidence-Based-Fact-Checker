"""Each claim keeps one record of what its searches returned.

Source IDs stay unique across tool calls, duplicates are kept once, web results
are scored when they arrive, and failures keep the evidence and real statuses.
Searches and the model are faked; no network calls are made.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from agents.tool_context import ToolContext  # noqa: E402

from app.core import clients, tools, workflow  # noqa: E402
from app.core.evidence import (  # noqa: E402
    ClaimRunContext,
    combined_status,
    dedupe_key,
    outcome_for,
)
from app.core.models import Evidence, SearchStatus  # noqa: E402


def ev(url, source_type="web_search", stance="neutral", name="Source"):
    return Evidence(source_name=name, source_type=source_type, url=url, snippet="s", stance=stance)


def status(tool, state, count=0):
    return SearchStatus(tool=tool, status=state, results_count=count)


def test_dedupe_key():
    assert dedupe_key("https://Example.com/a?utm_source=x#top") == dedupe_key("https://example.com/a")
    assert dedupe_key("https://example.com/a?id=1") != dedupe_key("https://example.com/a?id=2")
    assert dedupe_key("http://example.com/a") != dedupe_key("https://example.com/a")
    assert dedupe_key("https://www.example.com/a") != dedupe_key("https://example.com/a")
    assert dedupe_key("https://example.com/a/") != dedupe_key("https://example.com/a")


def test_ids_unique_across_tool_calls():
    ctx = ClaimRunContext(claim="c")
    first = ctx.add_results([ev("https://a.com/1"), ev("https://a.com/2"), ev("https://a.com/3")], [], [])
    second = ctx.add_results([ev("https://b.com/1"), ev("https://a.com/2?utm_medium=x"), ev("https://b.com/3")], [], [])

    assert [e.source_id for e in first] == ["S1", "S2", "S3"]
    assert [e.source_id for e in second] == ["S4", "S2", "S5"]
    assert len({e.source_id for e in ctx.inventory}) == len(ctx.inventory) == 5
    assert next(e for e in ctx.inventory if e.source_id == "S2").url == "https://a.com/2"


def test_cross_tool_duplicate_kept_once():
    ctx = ClaimRunContext(claim="c")
    wiki_url = "https://en.wikipedia.org/wiki/Great_Wall_of_China"
    ctx.add_results([ev(wiki_url, name="Web copy")], [ev(wiki_url, "wikipedia", name="Wikipedia")], [])

    assert [(e.source_type, e.source_name) for e in ctx.inventory] == [("wikipedia", "Wikipedia")]


def test_clean_excerpt_strips_headings_and_markup():
    raw = ("# Venus Facts\n## Our Solar System\n\nVenus is the second planet from the Sun.\n"
           "### March 2020\n[edit]\n- On 11 March, the WHO declared a pandemic.[\\[39\\]](#cite_note-39) "
           "See [the WHO site](https://who.int) for more.")
    assert clients.clean_excerpt(raw) == (
        "Venus is the second planet from the Sun. - On 11 March, the WHO declared a pandemic. "
        "See the WHO site for more.")
    assert clients.clean_excerpt(
        "as of 2024[\\[update\\]](), it orbits at about 400 km (250 mi),()() roughly every 93 minutes."
    ) == "as of 2024, it orbits at about 400 km (250 mi), roughly every 93 minutes."


def test_clean_excerpt_limit_cuts_at_a_word():
    text = " ".join(["word"] * 400)
    cut = clients.clean_excerpt(text)
    assert clients.EXCERPT_MAX_CHARS == 700
    assert len(cut) <= 701 and cut.endswith("word…")
    assert clients.clean_excerpt("short text") == "short text"


def test_web_and_wikipedia_excerpts_are_cleaned(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    long_text = "# Title\n" + "Fact sentence here. " * 60
    body = {"results": [{"title": "NASA", "url": "https://www.nasa.gov/a", "content": long_text, "score": 0.9}]}

    async def fake_post(self, url, **_):
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    async def fake_pages(self, query, limit=5):
        return [{"title": "Venus", "description": "Second planet, with a very high surface temperature"}]

    async def fake_text(self, title):
        return "It is hot. " * 80

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(clients.WikipediaClient, "get_page_text_async", fake_text)
    monkeypatch.setattr(clients.WikipediaClient, "search_pages_async", fake_pages)
    (web,), _ = asyncio.run(clients.TavilyClient().search_async("claim"))
    # The claim must share a word with the page title, or the page is not about it.
    # No paragraph matches the claim, so the excerpt is the (capped) introduction.
    (wiki,), _ = asyncio.run(clients.WikipediaClient().search_for_claim_async("Venus temperature"))

    assert web.snippet.startswith("Fact sentence here.") and 600 <= len(web.snippet) <= 701
    assert 600 <= len(wiki.snippet) <= 701


def test_web_results_scored_by_domain(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    body = {"results": [
        {"title": "NASA", "url": "https://www.nasa.gov/a", "content": "c", "score": 0.9},
        {"title": "Reddit", "url": "https://www.reddit.com/b", "content": "c", "score": 0.9},
    ]}

    async def fake_post(self, url, **_):
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, _ = asyncio.run(clients.TavilyClient().search_async("claim"))

    assert [e.credibility_score for e in evidence] == [0.85, 0.5]


def test_outcomes():
    def ctx_with(web, wiki, fact, inventory=()):
        ctx = ClaimRunContext(claim="c")
        ctx.add_results(list(inventory), [], [])
        ctx.statuses[-1].web_search = status("web_search", *web)
        ctx.statuses[-1].wikipedia = status("wikipedia", *wiki)
        ctx.statuses[-1].google_fact_check = status("google_fact_check", *fact)
        return ctx

    empty = ctx_with(("no_results",), ("no_results",), ("no_results",))
    assert outcome_for(empty, None, False) == "no_evidence"

    failed = ctx_with(("error",), ("error",), ("no_api_key",))
    assert outcome_for(failed, None, False) == "search_failed"

    partial = ctx_with(("success", 1), ("error",), ("no_results",), [ev("https://a.com/1")])
    assert outcome_for(partial, None, False) == "complete"
    assert combined_status(partial).wikipedia.status == "error"

    assert outcome_for(partial, RuntimeError("boom"), False) == "assessment_failed"
    assert outcome_for(partial, None, True) == "timeout"

    never_ran = ClaimRunContext(claim="c")
    assert combined_status(never_ran).web_search.status == "no_results"


# --- whole-workflow failures -------------------------------------------------

@pytest.fixture
def fake_searches(monkeypatch):
    def search(tool, url):
        async def run(claim, **_):
            return [ev(f"{url}/{claim.replace(' ', '-')}", tool)], status(
                {"web_search": "web_search", "wikipedia": "wikipedia", "fact_check": "google_fact_check"}[tool],
                "success",
                1,
            )
        return run

    monkeypatch.setattr(tools.tavily_client, "search_async", search("web_search", "https://news.example.com"))
    monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", search("wikipedia", "https://en.wikipedia.org/wiki"))
    monkeypatch.setattr(
        tools.google_fact_check_client, "search_fact_checks_async", search("fact_check", "https://snopes.com")
    )


async def call_tool(claim, context):
    args = json.dumps({"claim": claim})
    tool_context = ToolContext(
        context=context, tool_name="comprehensive_evidence_tool", tool_call_id=claim, tool_arguments=args
    )
    await tools.comprehensive_evidence_tool.on_invoke_tool(tool_context, args)


def test_model_error_after_retrieval(monkeypatch, fake_searches):
    async def fake_run(agent, prompt, context=None, **_):
        claim = prompt.rsplit("Claim to verify: ", 1)[1]
        await call_tool(claim, context)
        if claim == "claim A":
            raise RuntimeError("model output could not be parsed")
        await asyncio.sleep(0.05)
        raise RuntimeError("claim B also fails, after A")

    monkeypatch.setattr(workflow.Runner, "run", fake_run)
    result = asyncio.run(workflow.verify_claims("x", selected_claim_texts=["claim A", "claim B"]))

    first = result.claim_results[0]
    assert first.verdict == "INSUFFICIENT_INFORMATION" and first.confidence == 0.0
    assert len(first.evidence_list) == 3
    assert all(e.stance == "unclear" for e in first.evidence_list if e.source_type != "fact_check")
    assert "assessment" in first.justification.lower()
    assert result.search_status.web_search.status == "success"
    assert len(result.claim_results) == 2


def test_timeout_keeps_retrieved_evidence(monkeypatch, fake_searches):
    async def fake_run(agent, prompt, context=None, **_):
        await call_tool(prompt.rsplit("Claim to verify: ", 1)[1], context)
        await asyncio.sleep(5)

    settings = workflow.load_tool_settings()
    settings["performance_cost_controls"]["per_claim_timeout_seconds"] = 0.2
    monkeypatch.setattr(workflow, "load_tool_settings", lambda: settings)
    monkeypatch.setattr(workflow.Runner, "run", fake_run)

    result = asyncio.run(workflow.verify_claims("x", selected_claim_texts=["claim A"])).claim_results[0]

    assert result.verdict == "INSUFFICIENT_INFORMATION" and result.confidence == 0.0
    assert len(result.evidence_list) == 3
    assert "timed out" in result.justification.lower()


# --- Wikipedia scoring and excerpt preservation ------------------------------

def tavily(monkeypatch, url, title, content="c"):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    body = {"results": [{"title": title, "url": url, "content": content, "score": 0.9}]}

    async def fake_post(self, post_url, **_):
        return httpx.Response(200, json=body, request=httpx.Request("POST", post_url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, _ = asyncio.run(clients.TavilyClient().search_async("claim"))
    return evidence[0]


def test_tavily_wikipedia_result_is_wikipedia(monkeypatch):
    e = tavily(monkeypatch, "https://en.wikipedia.org/wiki/Accession_of_Norway_to_the_European_Union",
               "Norway–European Union relations - Wikipedia")
    assert (e.source_type, e.credibility_score, e.source_name) == (
        "wikipedia", 0.8, "Wikipedia: Norway–European Union relations")


@pytest.mark.parametrize("url,is_wiki", [
    ("https://en.m.wikipedia.org/wiki/Great_Wall_of_China", True),
    ("https://fi.wikipedia.org/wiki/Kiinan_muuri", True),
    ("https://wikipedia.org.example.com/wiki/X", False),
])
def test_wikipedia_hosts(monkeypatch, url, is_wiki):
    e = tavily(monkeypatch, url, "Page - Wikipedia")
    assert (e.source_type == "wikipedia") is is_wiki


def wiki(url, snippet, name="Wikipedia: X"):
    return Evidence(source_name=name, source_type="wikipedia", url=url, snippet=snippet, credibility_score=0.8)


def test_same_url_different_excerpts_both_kept():
    ctx = ClaimRunContext(claim="c")
    url = "https://en.wikipedia.org/wiki/X"
    ctx.add_results([ev(url, name="X - Wikipedia")], [wiki(url, "Opening paragraph about X.")], [])
    web = Evidence(source_name="Wikipedia: X", source_type="wikipedia", url=url,
                   snippet="In 1994 voters rejected membership.", credibility_score=0.8)
    ctx.add_results([web], [], [])

    assert [(e.source_id, e.snippet) for e in ctx.inventory] == [
        ("S1", "Opening paragraph about X."), ("S2", "s"), ("S3", "In 1994 voters rejected membership.")]


def test_same_url_same_excerpt_kept_once():
    ctx = ClaimRunContext(claim="c")
    url = "https://en.wikipedia.org/wiki/X"
    ctx.add_results([Evidence(source_name="X", source_type="web_search", url=url, snippet="Same text here.")],
                    [wiki(url, "Same text here.")], [])
    assert [(e.source_id, e.source_type) for e in ctx.inventory] == [("S1", "wikipedia")]


def test_contained_excerpt_merge_keeps_longer_text():
    url = "https://en.wikipedia.org/wiki/Norway"
    intro = "Norway is a Nordic country located on the western side of the Scandinavian Peninsula."
    longer = intro + " Norway is not a member state of the European Union; voters rejected membership in 1994."
    web = Evidence(source_name="Wikipedia: Norway", source_type="wikipedia", url=url, snippet=longer,
                   credibility_score=0.8)

    same_call = ClaimRunContext(claim="c")
    same_call.add_results([web], [wiki(url, intro)], [])
    later_call = ClaimRunContext(claim="c")
    later_call.add_results([], [wiki(url, intro)], [])
    later_call.add_results([web], [], [])
    fact_first = ClaimRunContext(claim="c")
    fact_url = "https://www.politifact.com/factchecks/x"
    fact_first.add_results(
        [Evidence(source_name="Web", source_type="web_search", url=fact_url, snippet=longer)], [], [])
    fact_first.add_results([], [], [Evidence(source_name="PolitiFact", source_type="fact_check",
                                             url=fact_url, snippet=intro)])

    for ctx in (same_call, later_call):
        assert [(e.source_id, e.snippet) for e in ctx.inventory] == [("S1", longer)]
    assert [(e.source_id, e.source_type, e.snippet) for e in fact_first.inventory] == [
        ("S1", "fact_check", longer)]


def test_returned_sources_match_final_record_once_per_id():
    url = "https://en.wikipedia.org/wiki/Smallpox"
    intro = "Smallpox was an infectious disease caused by variola virus, eradicated in 1980 by WHO."
    longer = intro + " The last natural case was diagnosed in October 1977 in Somalia."
    web = Evidence(source_name="Wikipedia: Smallpox", source_type="wikipedia", url=url, snippet=longer,
                   credibility_score=0.8)

    ctx = ClaimRunContext(claim="c")
    returned = ctx.add_results([web, ev("https://b.org/1")], [wiki(url, intro)], [])

    assert [(e.source_id, e.snippet) for e in returned] == [(e.source_id, e.snippet) for e in ctx.inventory]
    assert [e.source_id for e in returned] == ["S1", "S2"] and returned[0].snippet == longer


# --- provider failures during retrieval ----------------------------------------

def _invoke_tool(ctx):
    args = '{"claim": "c"}'
    return tools.comprehensive_evidence_tool.on_invoke_tool(
        ToolContext(context=ctx, tool_name="comprehensive_evidence_tool", tool_call_id="1", tool_arguments=args),
        args,
    )


@pytest.fixture
def providers(monkeypatch):
    def install(web=None, wiki=None, fact=None):
        async def found(*_, **__):
            return [ev("https://a.org/1")], status("web_search", "success", 1)

        async def empty_wiki(*_, **__):
            return [], status("wikipedia", "no_results")

        async def empty_fact(*_, **__):
            return [], status("google_fact_check", "no_results")

        monkeypatch.setattr(tools.tavily_client, "search_async", web or found)
        monkeypatch.setattr(tools.wikipedia_client, "search_for_claim_async", wiki or empty_wiki)
        monkeypatch.setattr(tools.google_fact_check_client, "search_fact_checks_async", fact or empty_fact)
    return install


def test_provider_exception_keeps_other_results(providers):
    async def broken(*_, **__):
        raise ValueError("bad JSON from fact-check API")

    providers(fact=broken)
    ctx = ClaimRunContext(claim="c")
    output = asyncio.run(_invoke_tool(ctx))

    assert [e.url for e in ctx.inventory] == ["https://a.org/1"]
    assert "https://a.org/1" in str(output)
    summary = combined_status(ctx)
    assert summary.web_search.status == "success"
    assert summary.google_fact_check.status == "error"
    assert "bad JSON" in summary.google_fact_check.error_message


def test_timeout_keeps_finished_providers(providers):
    async def slow(*_, **__):
        await asyncio.sleep(5)
        return [], status("wikipedia", "no_results")

    providers(wiki=slow)
    ctx = ClaimRunContext(claim="c")

    async def run():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(_invoke_tool(ctx), timeout=0.3)

    asyncio.run(run())
    assert [e.url for e in ctx.inventory] == ["https://a.org/1"]
    assert combined_status(ctx).web_search.status == "success"


def test_page_key():
    from app.core.evidence import page_key

    mobile = wiki("https://en.m.wikipedia.org/wiki/Great_Wall_of_China", "a")
    encoded = wiki("https://en.wikipedia.org/wiki/Great%20Wall%20of%20China", "b")
    finnish = wiki("https://fi.wikipedia.org/wiki/Kiinan_muuri", "c")
    english = wiki("https://en.wikipedia.org/wiki/Great_Wall_of_China", "d")
    alias = wiki("https://en.wikipedia.org/wiki/Accession_of_Norway_to_the_European_Union", "e",
                 name="Wikipedia: Norway–European Union relations")
    target = wiki("https://en.wikipedia.org/wiki/Norway%E2%80%93European_Union_relations", "f",
                  name="Wikipedia: Norway–European Union relations")

    assert page_key(mobile) == page_key(encoded) == page_key(english)
    assert page_key(finnish) != page_key(english)
    assert page_key(alias) != page_key(target)  # equal titles are not enough


def test_copies_of_one_text_count_once_and_extra_results_take_their_place(monkeypatch):
    # The same article on several language versions of one site must not fill every slot
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    article = "Heating systems such as soil cables or hot water radiators can provide consistent warmth. " * 3
    results = [{"title": "Guide", "url": f"https://plants.example.{tld}/{lang}/guide", "content": article, "score": 0.9}
               for tld, lang in (("com", "en"), ("eu", "lv"), ("eu", "pt"))]
    results += [{"title": f"Other {i}", "url": f"https://other{i}.example.org/a", "score": 0.5,
                 "content": f"Independent report number {i} on greenhouse heating in winter."} for i in range(3)]
    sent = {}

    async def fake_post(self, url, json=None, **_):
        sent.update(json)
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, status = asyncio.run(clients.TavilyClient().search_async("claim", max_results=3))
    assert sent["max_results"] == 6  # twice the wanted number, to replace copies
    assert [e.url for e in evidence] == ["https://plants.example.com/en/guide",
                                         "https://other0.example.org/a", "https://other1.example.org/a"]
    assert status.results_count == 3


def test_copies_that_differ_only_in_markup_count_once(monkeypatch):
    # One page found twice (a tracking parameter on the URL); the raw texts differ in a
    # heading line and link markup, but the excerpts shown to the model are identical
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    body = "The Apollo programme landed twelve astronauts on the Moon between 1969 and 1972. " * 3
    linked = body.replace("Apollo programme", "[Apollo programme](https://nasa.example.gov/apollo)", 1)
    results = [
        {"title": "Apollo", "url": "https://nasa.example.gov/apollo", "content": body, "score": 0.9},
        {"title": "Apollo", "url": "https://nasa.example.gov/apollo?adb_sid=x1",
         "content": "# Apollo\n" + linked, "score": 0.8},
        {"title": "Other", "url": "https://other.example.org/a", "score": 0.5,
         "content": "An independent history of crewed lunar landings."},
    ]

    async def fake_post(self, url, json=None, **_):
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, _ = asyncio.run(clients.TavilyClient().search_async("claim", max_results=3))
    assert [e.url for e in evidence] == ["https://nasa.example.gov/apollo", "https://other.example.org/a"]


def _tavily(monkeypatch, results):
    monkeypatch.setenv("TAVILY_API_KEY", "test")

    async def fake_post(self, url, json=None, **_):
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, _ = asyncio.run(clients.TavilyClient().search_async("claim", max_results=len(results)))
    return [e.url for e in evidence]


OPENING = ("The ministry published its annual report on regional air quality, covering 42 monitoring "
           "stations across the country and comparing pollutant levels with five years of measurements. ") * 2


def test_a_version_with_a_different_ending_is_kept(monkeypatch):
    # An original report and its correction share a long opening but reach opposite conclusions
    results = [
        {"title": "Report", "url": "https://a.example.org/report", "score": 0.9,
         "content": OPENING + "Pollution fell by 12% overall."},
        {"title": "Report (corrected)", "url": "https://b.example.org/report", "score": 0.8,
         "content": OPENING + "Correction: pollution rose by 12% overall."},
    ]
    assert _tavily(monkeypatch, results) == ["https://a.example.org/report", "https://b.example.org/report"]


SIGNED = ("The regional statistics office reported on Tuesday that, compared with the same quarter last year, "
          "household energy use in the northern districts changed by {}25% after the new tariffs.")


def test_excerpts_differing_only_in_a_sign_are_both_kept(monkeypatch):
    for plus, minus in (("+", "−"), ("+", "-"), ("<", ">"), ("≤ ", "≥ ")):
        results = [
            {"title": "Up", "url": "https://a.example.org/up", "score": 0.9, "content": SIGNED.format(plus)},
            {"title": "Down", "url": "https://b.example.org/down", "score": 0.8, "content": SIGNED.format(minus)},
        ]
        assert _tavily(monkeypatch, results) == ["https://a.example.org/up", "https://b.example.org/down"]


def test_minus_sign_styles_and_hyphenated_words_still_match_as_copies():
    text = ("Household energy use in the four-day pilot districts changed by {}25% after the new tariffs "
            "were introduced this year, the regional statistics office said.")
    assert clients.is_copy(text.format("−"), text.format("-"))
    assert clients.is_copy(text.format("-"), text.format("-").replace("four-day", "four day"))


def test_a_shorter_cut_of_the_same_text_counts_once(monkeypatch):
    full = OPENING + "Pollution fell by 12% overall."
    results = [
        {"title": "Report", "url": "https://a.example.org/report", "score": 0.9, "content": full},
        {"title": "Report", "url": "https://mirror.example.net/report", "score": 0.8, "content": full[:250]},
    ]
    assert _tavily(monkeypatch, results) == ["https://a.example.org/report"]
    # Found the other way round, the fuller copy replaces the cut one in its place
    assert _tavily(monkeypatch, results[::-1]) == ["https://a.example.org/report"]


def test_web_candidates_never_exceed_tavilys_limit(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    sent = {}

    async def fake_post(self, url, json=None, **_):
        sent.update(json)
        return httpx.Response(200, json={"results": []}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    asyncio.run(clients.TavilyClient().search_async("claim", max_results=10))
    assert sent["max_results"] == 20


def test_markup_is_removed_from_web_titles(monkeypatch):
    # Journal sites put formatting tags and entities in titles; a "<" in plain text stays
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    content = "A longitudinal study compared three classes of students over a full semester of teaching."
    results = [
        {"title": "Generative <fc>AI</fc> and Learning Dynamics &amp; Outcomes", "url": "https://a.example.org/1",
         "score": 0.9, "content": content},
        {"title": "Effects at p < 0.05 in <i>two</i> trials", "url": "https://b.example.org/2",
         "score": 0.8, "content": content + " A second cohort was added."},
    ]

    async def fake_post(self, url, json=None, **_):
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", url))

    monkeypatch.setattr(clients.httpx.AsyncClient, "post", fake_post)
    evidence, _ = asyncio.run(clients.TavilyClient().search_async("claim", max_results=2))
    assert [e.source_name for e in evidence] == [
        "Generative AI and Learning Dynamics & Outcomes",
        "Effects at p < 0.05 in two trials",
    ]
