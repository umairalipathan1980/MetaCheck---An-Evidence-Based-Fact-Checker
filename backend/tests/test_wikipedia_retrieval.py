"""Wikipedia retrieval: a keyword query built in code, then the page passage that matches the claim.

All HTTP is mocked; no live calls and no model calls.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core import clients  # noqa: E402
from app.core.clients import WikipediaClient, keyword_query, select_passage  # noqa: E402

PAGE = """The Eiffel Tower is a wrought-iron lattice tower in Paris.

== History ==
Construction began in January 1887. The tower was completed on 31 March 1889 and opened for the World's Fair, with Gustave Eiffel's company as builder.

== Design ==
The tower is 330 metres tall and was the tallest structure in the world until 1930.

== References ==
Completed 1889 Eiffel tower history book, Paris 1889."""


# --- query and passage (pure functions) ----------------------------------------------

def test_keyword_query_keeps_names_numbers_and_content_words():
    assert keyword_query("The Eiffel Tower was completed in 1889.") == "Eiffel Tower completed 1889"
    query = keyword_query("Several studies have identified associations between social media use and "
                          "symptoms of depression among adolescents.")
    words = query.split()
    assert not {"Several", "studies", "have", "between", "among"} & set(words)
    assert {"social", "media", "depression", "adolescents"} <= set(words)
    assert "directly" not in keyword_query("Social media directly causes depression.").split()


def test_keyword_query_falls_back_to_the_sentence_when_nothing_is_left():
    assert keyword_query("It may be so.") == "It may be so."


def test_passage_is_the_paragraph_that_matches_the_claim():
    passage = select_passage(PAGE, "The Eiffel Tower was completed in 1889.")
    assert passage.startswith("Construction began in January 1887.")
    assert "References" not in passage and "history book" not in passage


def test_passage_is_capped_at_700_characters():
    long_page = "Intro.\n\n" + "The tower was completed in 1889 in Paris. " * 60
    passage = select_passage(long_page, "The Eiffel Tower was completed in 1889.")
    assert len(passage) <= 701  # 700 plus the ellipsis


def test_passage_is_the_matching_part_of_a_long_paragraph():
    filler = "Smallpox spread along trade routes for centuries and shaped many societies. " * 15
    page = ("Smallpox was an infectious disease. " + filler
            + "The World Health Organization certified smallpox eradicated in 1980. "
            + "It is the only human disease to have been eradicated.")
    passage = select_passage(page, "The World Health Organization declared smallpox eradicated in 1980.")
    assert "eradicated in 1980" in passage and len(passage) <= 701


def test_introduction_and_two_best_passages_in_page_order_without_repeats():
    page = "\n\n".join([
        "Paris is in France.",                                     # 0 claim words
        "The Eiffel Tower stands in Paris.",                       # eiffel, tower
        "Gardens surround the park.",                              # 0
        "The tower was completed in 1889.",                        # tower, completed, 1889
        "The Eiffel Tower was completed in 1889 for the fair.",    # all 4
        "Tower lifts were added later.",                           # tower
    ])
    text = clients.select_passages(page, "The Eiffel Tower was completed in 1889.")
    parts = text.split(clients.PASSAGE_SEPARATOR)
    # the introduction always (it states the page's key facts), then the two best matches
    assert parts == ["Paris is in France.", "The tower was completed in 1889.",
                     "The Eiffel Tower was completed in 1889 for the fair."]


def test_introduction_is_not_repeated_when_it_is_the_best_match():
    page = "The Eiffel Tower was completed in 1889.\n\nIt is in Paris.\n\nThe tower is tall."
    parts = clients.select_passages(page, "The Eiffel Tower was completed in 1889.").split(clients.PASSAGE_SEPARATOR)
    assert parts == ["The Eiffel Tower was completed in 1889.", "The tower is tall."]


def test_each_passage_is_capped_and_the_total_is_bounded():
    page = "\n\n".join(f"Paragraph {i}: the tower was completed in 1889 in Paris. " * 30 for i in range(5))
    text = clients.select_passages(page, "The Eiffel Tower was completed in 1889.")
    parts = text.split(clients.PASSAGE_SEPARATOR)
    assert len(parts) == 3 and all(len(p) <= 701 for p in parts)


def test_passages_fall_back_to_the_introduction():
    assert clients.select_passages(PAGE, "Goldfish have long memories.") == \
        "The Eiffel Tower is a wrought-iron lattice tower in Paris."


def test_no_matching_paragraph_gives_the_introduction():
    assert select_passage(PAGE, "Goldfish have long memories.") == "The Eiffel Tower is a wrought-iron lattice tower in Paris."


def test_query_is_built_in_code_without_a_model():
    import inspect

    source = inspect.getsource(clients)
    assert "Runner" not in source and "openai" not in source.lower()


# --- the client, with mocked HTTP ------------------------------------------------------

def run_client(handler, claim="The Eiffel Tower was completed in 1889.", max_results=2):
    calls = []

    def record(request):
        calls.append(request)
        return handler(request)

    client = WikipediaClient()
    client._transport = httpx.MockTransport(record)
    evidence, status = asyncio.run(client.search_for_claim_async(claim, max_results=max_results))
    return evidence, status, calls


def kind(request):
    if request.url.path.endswith("/search/page"):
        return "search"
    if request.url.path.endswith("/api.php"):
        return "text"
    return "summary"


# Short descriptions Wikipedia returns with each search result
DESCRIPTIONS = {"Gustave Eiffel": "French engineer who built the Eiffel Tower"}


def search_reply(request, titles=("Eiffel Tower", "Gustave Eiffel")):
    return httpx.Response(200, json={"pages": [{"title": t, "description": DESCRIPTIONS.get(t, "")}
                                               for t in titles]})


def text_reply(request, text=PAGE):
    title = parse_qs(urlsplit(str(request.url)).query)["titles"][0]
    return httpx.Response(200, json={"query": {"pages": [{"title": title, "extract": text}]}})


def test_one_search_and_one_text_request_per_page():
    def handler(request):
        return search_reply(request) if kind(request) == "search" else text_reply(request)

    evidence, status, calls = run_client(handler)
    assert [kind(c) for c in calls].count("search") == 1
    assert [kind(c) for c in calls].count("text") == 2
    assert [kind(c) for c in calls].count("summary") == 0
    search = next(c for c in calls if kind(c) == "search")
    assert parse_qs(search.url.query.decode())["q"] == ["Eiffel Tower completed 1889"]
    # candidates before ranking: twice the pages per claim from Settings, at least 6
    assert parse_qs(search.url.query.decode())["limit"] == ["6"]
    assert status.status == "success" and len(evidence) == 2
    assert "Construction began in January 1887." in evidence[0].snippet
    assert "history book" not in evidence[0].snippet
    assert evidence[0].url == "https://en.wikipedia.org/wiki/Eiffel_Tower"
    assert evidence[0].credibility_score == 0.8 and evidence[0].source_name == "Wikipedia: Eiffel Tower"


def test_second_search_only_when_the_keyword_search_finds_nothing():
    def handler(request):
        if kind(request) == "search":
            query = parse_qs(request.url.query.decode())["q"][0]
            return search_reply(request, () if query == "Eiffel Tower completed 1889" else ("Eiffel Tower",))
        return text_reply(request)

    evidence, _, calls = run_client(handler)
    searches = [parse_qs(c.url.query.decode())["q"][0] for c in calls if kind(c) == "search"]
    assert searches == ["Eiffel Tower completed 1889", "The Eiffel Tower was completed in 1889."]
    assert len(evidence) == 1


def test_failed_text_request_falls_back_to_the_introduction():
    def handler(request):
        if kind(request) == "search":
            return search_reply(request, ("Eiffel Tower",))
        if kind(request) == "text":
            return httpx.Response(500)
        return httpx.Response(200, json={"extract": "The Eiffel Tower is in Paris.",
                                         "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Eiffel_Tower"}}})

    evidence, status, _ = run_client(handler)
    assert [e.snippet for e in evidence] == ["The Eiffel Tower is in Paris."]
    assert status.status == "success"


def test_timeouts_drop_the_page_without_failing_the_claim():
    def handler(request):
        if kind(request) == "search":
            return search_reply(request)
        if "Gustave" in str(request.url):
            raise httpx.ReadTimeout("slow", request=request)
        return text_reply(request)

    evidence, status, _ = run_client(handler)
    assert [e.source_name for e in evidence] == ["Wikipedia: Eiffel Tower"]
    assert status.status == "success"


def test_requests_use_a_five_second_timeout():
    assert WikipediaClient()._timeout == 5


def test_oversized_page_is_not_downloaded_in_full():
    huge = "x" * (clients.WIKI_MAX_PAGE_BYTES + 10)
    received = []

    def handler(request):
        if kind(request) == "search":
            return search_reply(request, ("Eiffel Tower",))
        if kind(request) == "text":
            body = json.dumps({"query": {"pages": [{"title": "Eiffel Tower", "extract": huge}]}}).encode()
            received.append(len(body))
            return httpx.Response(200, content=body)
        return httpx.Response(200, json={"extract": "Intro only.", "content_urls": {"desktop": {"page": "u"}}})

    evidence, _, _ = run_client(handler)
    assert received and [e.snippet for e in evidence] == ["Intro only."]


def test_page_text_is_cut_at_the_character_cap():
    assert len(clients.cap_page_text("y" * (clients.WIKI_MAX_PAGE_CHARS + 50))) == clients.WIKI_MAX_PAGE_CHARS
    assert clients.WIKI_MAX_PAGE_CHARS == 200_000


# --- which pages are kept: the suggested title, then pages about the claim ----------------

def page(title, description="", matched_title=None):
    found = {"title": title, "description": description,
             "excerpt": 'the <span class="searchmatch">heated greenhouses</span> energy winter'}
    if matched_title:
        found["matched_title"] = matched_title
    return found


GREENHOUSE = "Growing vegetables in heated greenhouses requires additional energy during winter."


def test_pages_that_share_no_word_with_the_claim_are_dropped():
    # The snippet always contains the searched words, so it must not count
    pages = [page("Refrigerator", "Device that keeps food cold"),
             page("Horticulture", "Growing of vegetables and other plants")]
    assert [p["title"] for p in clients.rank_pages(pages, GREENHOUSE, "", 3)] == ["Horticulture"]


def test_one_shared_word_is_not_enough():
    claim = "Drinking three litres of water every day improves kidney function in all healthy adults."
    pages = [page("Water polo", "Team water sport"), page("Water", "Inorganic compound"),
             page("Kidney", "Organ that filters water from the blood")]
    assert [p["title"] for p in clients.rank_pages(pages, claim, "", 3)] == ["Kidney"]


def test_wikipedias_top_result_for_the_suggested_title_counts_as_it():
    # "Biodegradable plastic" redirects to "Biodegradable polymer" without saying so
    claim = "Biodegradable plastics offer a sustainable alternative to conventional plastics."
    pages = [page("Biodegradable polymer", "Polymers that break down by bacteria"), page("Bioplastic", "Plastics")]
    pages[0]["topic_best"] = True
    assert [p["title"] for p in clients.rank_pages(pages, claim, "Biodegradable plastic", 3)] == \
        ["Biodegradable polymer"]


def test_the_suggested_article_comes_first():
    pages = [page("Greenhouse gas", "Gas that absorbs infrared radiation"),
             page("Energy development"), page("Greenhouse", "Structure for growing plants")]
    ranked = clients.rank_pages(pages, GREENHOUSE, "Greenhouse", 3)
    assert ranked[0]["title"] == "Greenhouse"


def test_a_redirect_to_the_suggested_article_counts_as_it():
    pages = [page("Energy development"), page("Greenhouse", matched_title="Glasshouse")]
    assert clients.rank_pages(pages, GREENHOUSE, "glasshouse", 3)[0]["title"] == "Greenhouse"


def test_a_page_sharing_only_the_suggested_titles_words_is_dropped():
    claim = "Employees working from home are, on average, 25% more productive than office workers."
    pages = [page("Remote work"), page("Remote administration", "Control of a computer from far away"),
             page("Employee productivity", "Output of employees working in an office")]
    assert [p["title"] for p in clients.rank_pages(pages, claim, "Remote work", 3)] == \
        ["Remote work", "Employee productivity"]


def test_more_shared_words_rank_higher_and_ties_keep_the_search_order():
    pages = [page("Heating", "Supplying energy as heat"), page("Winter vegetables", "Vegetables grown in winter"),
             page("Heat energy", "Energy transferred as heat")]
    assert [p["title"] for p in clients.rank_pages(pages, GREENHOUSE, "", 3)] == \
        ["Winter vegetables", "Heat energy", "Heating"]


def test_at_most_the_configured_number_of_pages_is_kept():
    pages = [page(f"Greenhouse energy {i}") for i in range(8)]
    assert len(clients.rank_pages(pages, GREENHOUSE, "", 3)) == 3


def run_with_topic(handler, topic, claim="The Eiffel Tower was completed in 1889.", max_results=2):
    calls = []

    def record(request):
        calls.append(request)
        return handler(request)

    client = WikipediaClient()
    client._transport = httpx.MockTransport(record)
    evidence, status = asyncio.run(client.search_for_claim_async(claim, max_results=max_results, topic=topic))
    return evidence, status, calls


def test_the_suggested_title_is_searched_alongside_the_keywords():
    def handler(request):
        if kind(request) == "search":
            query = parse_qs(request.url.query.decode())["q"][0]
            titles = ("Eiffel Tower",) if query == "Eiffel Tower" else ("Paris Commune", "Gustave Eiffel")
            return search_reply(request, titles)
        return text_reply(request)

    evidence, status, calls = run_with_topic(handler, "Eiffel Tower")
    searches = {parse_qs(c.url.query.decode())["q"][0] for c in calls if kind(c) == "search"}
    assert searches == {"Eiffel Tower", "Eiffel Tower completed 1889"}
    # the suggested article first; "Paris Commune" shares no word with the claim
    assert [e.source_name for e in evidence] == ["Wikipedia: Eiffel Tower", "Wikipedia: Gustave Eiffel"]
    assert status.status == "success"


def test_a_failed_title_search_does_not_fail_the_claim():
    def handler(request):
        if kind(request) == "search":
            query = parse_qs(request.url.query.decode())["q"][0]
            if query == "Eiffel Tower":
                return httpx.Response(500)
            return search_reply(request, ("Eiffel Tower",))
        return text_reply(request)

    evidence, status, _ = run_with_topic(handler, "Eiffel Tower")
    assert status.status == "success" and len(evidence) == 1


def test_no_page_about_the_claim_is_no_results_not_an_error():
    def handler(request):
        return search_reply(request, ("Paris Commune",)) if kind(request) == "search" else text_reply(request)

    evidence, status, calls = run_client(handler)
    assert evidence == [] and status.status == "no_results"
    assert not [c for c in calls if kind(c) == "text"]  # dropped pages are not downloaded


def test_requests_name_a_url_in_the_user_agent(monkeypatch):
    # Wikimedia refuses a User-Agent without a URL or contact address (403)
    monkeypatch.delenv("WIKIPEDIA_USER_AGENT", raising=False)
    assert "https://" in WikipediaClient().headers["User-Agent"]
    monkeypatch.setenv("WIKIPEDIA_USER_AGENT", "MetaCheck/1.0 (https://example.org; ops@example.org)")
    assert WikipediaClient().headers["User-Agent"] == "MetaCheck/1.0 (https://example.org; ops@example.org)"
