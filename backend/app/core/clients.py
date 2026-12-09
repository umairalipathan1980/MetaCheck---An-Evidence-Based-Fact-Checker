"""
MetaCheck API Clients

External API client classes for fact-checking and Wikipedia.
"""

import asyncio
import html
import json
import os
import re
from typing import List, Optional, Literal, Tuple
import requests
import httpx

from app.core.domain import classify_web_source, is_wikipedia_url
from app.core.models import Evidence, SearchStatus

# Longest excerpt passed to the model per source. Long enough to hold the
# sentence that decides a claim, which a 300-character cut often lost.
EXCERPT_MAX_CHARS = 700

_HEADING_LINE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t].*$", re.MULTILINE)
_CITATION = re.compile(r"\[\\?\[[^\]\\]*\\?\]\]\([^)]*\)|\[\d+\]|\[edit\]|\(\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def clean_excerpt(text: str, limit: int = EXCERPT_MAX_CHARS) -> str:
    """Excerpt text without markdown headings, edit marks, citations or link
    targets, cut at a word boundary to at most `limit` characters (plus "…")."""
    text = _HEADING_LINE.sub(" ", text or "")
    text = _CITATION.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip() + "…"


_MARKUP_TAG = re.compile(r"</?[A-Za-z][\w-]*(?:\s[^<>]*)?>")


def clean_title(title: str) -> str:
    """A web page title without formatting tags or HTML entities."""
    return " ".join(html.unescape(_MARKUP_TAG.sub("", title or "")).split())


# ============================================================================
# GOOGLE FACT CHECK API CLIENT
# ============================================================================

class GoogleFactCheckClient:
    """Client for Google Fact Check Tools API"""

    def __init__(self):
        self.base_url = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
        self._timeout = 10

    @property
    def api_key(self):
        """Lazy load API key to ensure .env is loaded first"""
        return os.getenv("GOOGLE_FACT_CHECK_API_KEY")

    def search_fact_checks(
        self, query: str, language_code: str = "en", max_results: int = 5
    ) -> Tuple[List[Evidence], SearchStatus]:
        """
        Search for fact-checks related to a query.
        Returns tuple of (evidence_list, status).
        """
        if not self.api_key:
            status = SearchStatus(
                tool="google_fact_check",
                status="no_api_key",
                results_count=0,
                error_message="GOOGLE_FACT_CHECK_API_KEY not configured"
            )
            return [], status

        try:
            params = {
                "query": query,
                "languageCode": language_code,
                "key": self.api_key,
            }

            response = requests.get(self.base_url, params=params, timeout=self._timeout)
            response.raise_for_status()
            data = response.json()

            claims = data.get("claims", [])
            evidence_list = []

            for claim in claims[:max_results]:
                review = claim.get("claimReview", [{}])[0]
                publisher = review.get("publisher", {})

                evidence = Evidence(
                    source_name=publisher.get("name", "Unknown Fact-Checker"),
                    source_type="fact_check",
                    url=review.get("url", ""),
                    snippet=f"{claim.get('text', '')[:200]}... Rating: {review.get('textualRating', 'N/A')}",
                    relevance_score=0.9,  # Fact-checks are highly relevant
                    credibility_score=0.95,  # Professional fact-checkers are highly credible
                    stance=self._interpret_rating(review.get("textualRating", ""), publisher.get("site", ""))
                )
                evidence_list.append(evidence)

            if evidence_list:
                status = SearchStatus(
                    tool="google_fact_check",
                    status="success",
                    results_count=len(evidence_list)
                )
            else:
                status = SearchStatus(
                    tool="google_fact_check",
                    status="no_results",
                    results_count=0
                )

            return evidence_list, status

        except requests.RequestException as e:
            error_msg = str(e)
            print(f"Google Fact Check API error: {error_msg}")
            status = SearchStatus(
                tool="google_fact_check",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status

    async def search_fact_checks_async(
        self,
        query: str,
        language_code: str = "en",
        max_results: int = 5,
    ) -> Tuple[List[Evidence], SearchStatus]:
        """
        Async search for fact-checks using httpx.
        Returns tuple of (evidence_list, status).
        """
        if not self.api_key:
            status = SearchStatus(
                tool="google_fact_check",
                status="no_api_key",
                results_count=0,
                error_message="GOOGLE_FACT_CHECK_API_KEY not configured"
            )
            return [], status

        try:
            params = {
                "query": query,
                "languageCode": language_code,
                "key": self.api_key,
            }

            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(self.base_url, params=params)
            response.raise_for_status()
            data = response.json()

            claims = data.get("claims", [])
            evidence_list = []

            for claim in claims[:max_results]:
                review = claim.get("claimReview", [{}])[0]
                publisher = review.get("publisher", {})

                evidence = Evidence(
                    source_name=publisher.get("name", "Unknown Fact-Checker"),
                    source_type="fact_check",
                    url=review.get("url", ""),
                    snippet=f"{claim.get('text', '')[:200]}... Rating: {review.get('textualRating', 'N/A')}",
                    relevance_score=0.9,
                    credibility_score=0.95,
                    stance=self._interpret_rating(review.get("textualRating", ""), publisher.get("site", ""))
                )
                evidence_list.append(evidence)

            if evidence_list:
                status = SearchStatus(
                    tool="google_fact_check",
                    status="success",
                    results_count=len(evidence_list)
                )
            else:
                status = SearchStatus(
                    tool="google_fact_check",
                    status="no_results",
                    results_count=0
                )

            return evidence_list, status

        except httpx.HTTPError as e:
            error_msg = str(e)
            print(f"Google Fact Check API error (async): {error_msg}")
            status = SearchStatus(
                tool="google_fact_check",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status

    def _interpret_rating(self, rating: str, publisher_site: str = "") -> Literal["supports", "refutes", "neutral", "unclear"]:
        """Interpret fact-checker rating (see interpret_rating)."""
        return interpret_rating(rating, publisher_site)


# Known rating labels. Matching is exact (after normalizing); anything else is
# "unclear", so a partial, negated or unfamiliar rating never picks a side.
RATING_LABELS = {
    **dict.fromkeys(
        ["false", "not true", "incorrect", "untrue", "inaccurate", "not accurate", "not correct",
         "mostly false", "pants on fire", "fake", "fabricated", "wrong",
         "four pinocchios", "three pinocchios", "baseless", "debunked"],
        "refutes",
    ),
    **dict.fromkeys(
        ["true", "accurate", "correct", "mostly true", "correct attribution", "confirmed", "mostly accurate"],
        "supports",
    ),
    **dict.fromkeys(
        ["misleading", "half true", "partly true", "partly false", "partially true", "partially false", "mixture",
         "mixed", "missing context", "lacks context", "needs context", "out of context", "exaggerated",
         "unproven", "unsupported", "no evidence", "unverified", "satire", "two pinocchios",
         "one pinocchio", "outdated", "miscaptioned", "misattributed"],
        "unclear",
    ),
}

# Publisher-specific scales, keyed by the publisher site the API reports.
PUBLISHER_RATINGS = {
    "washingtonpost.com": {
        "four pinocchios": "refutes",
        "three pinocchios": "refutes",
        "two pinocchios": "unclear",
        "one pinocchio": "unclear",
        "geppetto checkmark": "supports",
    },
    "politifact.com": {
        "true": "supports",
        "mostly true": "supports",
        "half true": "unclear",
        "mostly false": "refutes",
        "false": "refutes",
        "pants on fire": "refutes",
    },
}

_RATING_DELIMITER = re.compile(r"\.\s|:|;|\s-\s")


def _normalize_rating(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(text.split())


def interpret_rating(
    rating: str, publisher_site: str = ""
) -> Literal["supports", "refutes", "neutral", "unclear"]:
    """Map a fact-checker's textual rating to a stance on the claim.

    Tries the whole rating, then its leading label ("False. The video..." ->
    "False"). The text is split before punctuation is removed, so the
    delimiter survives.
    """
    rating = rating or ""
    candidates = [rating, _RATING_DELIMITER.split(rating, maxsplit=1)[0]]
    publisher = PUBLISHER_RATINGS.get((publisher_site or "").lower().removeprefix("www."), {})
    for candidate in candidates:
        label = _normalize_rating(candidate)
        if label in publisher:
            return publisher[label]
        if label in RATING_LABELS:
            return RATING_LABELS[label]
    return "unclear"


# ============================================================================
# WIKIPEDIA API CLIENT
# ============================================================================

# Per-request timeout for Wikipedia. A slow page is dropped, not waited for.
WIKI_TIMEOUT = 5
# Longest page text kept, and the most bytes read before a page is given up on
# (JSON escaping and multi-byte characters make the body larger than the text).
WIKI_MAX_PAGE_CHARS = 200_000
WIKI_MAX_PAGE_BYTES = 4 * WIKI_MAX_PAGE_CHARS
WIKI_PAGE_BASE = "https://en.wikipedia.org/wiki/"
# Used when WIKIPEDIA_USER_AGENT is not set. Wikimedia requires a URL or
# contact address in the User-Agent; this one names no person.
DEFAULT_WIKI_USER_AGENT = ("MetaCheck/1.0 (educational fact-checking tool; "
                           "https://www.mediawiki.org/wiki/API:Etiquette)")

# Words left out of the Wikipedia query: function words, and hedges or study
# wording that names no topic ("several studies have found").
_QUERY_STOPWORDS = frozenset("""
a an the and or but nor so yet if then than that this these those there here it its it's
is are was were be been being am do does did done has have had having will would shall should
can could may might must of in on at by for from to into onto with without about above below
over under between among through during before after since until while as per via against
not no only also just very too more most less least much many some any all each every both
either neither other such own same few several various often usually sometimes always never
i you he she we they me him her us them my your his our their who whom whose which what when
where why how because although though whether
study studies research researchers scientists experts evidence report reports reported
show shows showed shown suggest suggests suggested find finds found claim claims claimed
say says said according known believed thought likely possibly probably directly indirectly
""".split())
_QUERY_WORD = re.compile(r"[\w][\w'’.-]*[\w]|[\w]")
_TEXT_WORD = re.compile(r"[a-z0-9]+")
_WIKI_HEADING = re.compile(r"^\s*=+\s*(.*?)\s*=+\s*$")
_WIKI_END_SECTIONS = frozenset({"references", "see also", "external links", "notes", "further reading",
                                "bibliography", "sources", "citations", "footnotes"})


def keyword_query(claim: str) -> str:
    """A Wikipedia search query built from the claim's names, numbers and content
    words, in their original order. The claim itself when no word is left."""
    words = [w for w in _QUERY_WORD.findall(claim or "") if w.casefold() not in _QUERY_STOPWORDS]
    return " ".join(words) if words else claim


def _content_words(text: str) -> set:
    return {w for w in _TEXT_WORD.findall(text.casefold()) if w not in _QUERY_STOPWORDS}


# Candidate pages asked from Wikipedia search per query, before ranking
WIKI_CANDIDATES_MIN = 6
WIKI_CANDIDATES_MAX = 20
# Different claim words a page other than the suggested article must share
WIKI_MIN_SHARED_WORDS = 2


def _stem(word: str) -> str:
    """A rough word stem, so that 'greenhouses', 'heated' and 'produced' match
    'greenhouse', 'heating' and 'production'."""
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word[:5]


def _stems(text: str) -> set:
    return {_stem(w) for w in _content_words(text) if len(w) >= 3}


def query_with_topic(claim: str, topic: str) -> str:
    """The claim as a search query, led by the topic of its text when the claim
    shares no word with it ("Some trials reported less burnout" in a text titled
    "Four-day working week")."""
    if not topic or _stems(topic) & _stems(claim):
        return claim
    return f"{topic}: {claim}"


def rank_pages(pages: List[dict], claim: str, topic: str, limit: int) -> List[dict]:
    """The search results that are about the claim, best first, at most `limit`.

    A page titled exactly as the topic, or Wikipedia's top result for the topic
    (marked "topic_best" by the caller; it follows redirects such as
    "Biodegradable plastic" -> "Biodegradable polymer"), is always about the claim. Any other page
    is when its title, redirect title and short description together share at
    least WIKI_MIN_SHARED_WORDS different words with the claim itself (one shared
    word let in pages such as "Water polo" for a claim about drinking water);
    words shared only with the topic then raise its rank. The search snippet is
    not used: it always contains the searched words, so it says nothing about
    the page's subject. Ties keep the search order.
    """
    claim_words, topic_words = _stems(claim), _stems(topic)
    topic_key = topic.strip().casefold()
    ranked = []
    for order, page in enumerate(pages):
        titles = " ".join(filter(None, (page.get("title"), page.get("matched_title"))))
        exact = bool(page.get("topic_best")) or bool(topic_key) and topic_key in {
            t.strip().casefold() for t in (page.get("title") or "", page.get("matched_title") or "")}
        title_words, description_words = _stems(titles), _stems(page.get("description") or "")
        claim_score = 2 * len(claim_words & title_words) + len(claim_words & description_words)
        topic_score = len(topic_words & (title_words | description_words))
        shared = len(claim_words & (title_words | description_words))
        if exact or shared >= WIKI_MIN_SHARED_WORDS:
            ranked.append((not exact, -(claim_score + topic_score), order, page))
    return [page for *_, page in sorted(ranked, key=lambda r: r[:3])][:limit]


def _paragraphs(text: str) -> List[str]:
    """Body paragraphs of a plain-text page, without headings, up to the
    first end section (References, See also, ...)."""
    paragraphs, current = [], []
    for line in (text or "").splitlines():
        heading = _WIKI_HEADING.match(line)
        if heading or not line.strip():
            if current:
                paragraphs.append(" ".join(current))
                current = []
            if heading and heading.group(1).strip().casefold() in _WIKI_END_SECTIONS:
                return paragraphs
            continue
        current.append(line.strip())
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")


# Passages taken from one Wikipedia page, and how they are joined in its excerpt.
WIKI_PASSAGES_PER_PAGE = 3
PASSAGE_SEPARATOR = " … "


def _windows(paragraph: str, limit: int):
    """(first, last, text) for each run of consecutive sentences of a
    paragraph that fits in `limit` characters (a longer sentence is its own run)."""
    sentences = _SENTENCE_END.split(paragraph)
    for start in range(len(sentences)):
        window, end = sentences[start], start
        for sentence in sentences[start + 1:]:
            if len(window) + 1 + len(sentence) > limit:
                break
            window += " " + sentence
            end += 1
        yield start, end, window


def _ranked_passages(text: str, claim: str, count: int, with_intro: bool = False) -> List[str]:
    """Up to `count` non-overlapping sentence runs that share the most content
    words with the claim (earliest first on a tie), returned in page order.
    With `with_intro`, the opening run of the page is always one of them.
    The introduction when nothing shares any."""
    paragraphs = _paragraphs(text)
    if not paragraphs:
        return []
    wanted = _content_words(claim)
    candidates = []
    for p, paragraph in enumerate(paragraphs):
        if not wanted & _content_words(paragraph):
            continue
        for start, end, window in _windows(paragraph, EXCERPT_MAX_CHARS):
            score = len(wanted & _content_words(window))
            if score:
                candidates.append((-score, p, start, end, window))
    chosen = []
    if with_intro:
        start, end, window = next(_windows(paragraphs[0], EXCERPT_MAX_CHARS))
        chosen.append((0, start, end, window))
    for _, p, start, end, window in sorted(candidates):
        if len(chosen) == count:
            break
        if all(p != q or end < s or start > e for q, s, e, _ in chosen):
            chosen.append((p, start, end, window))
    if not chosen:
        return [clean_excerpt(paragraphs[0])]
    return [clean_excerpt(window) for _, _, _, window in sorted(chosen)]


def select_passage(text: str, claim: str) -> str:
    """The single best-matching passage (see select_passages)."""
    passages = _ranked_passages(text, claim, 1)
    return passages[0] if passages else ""


def select_passages(text: str, claim: str, count: int = WIKI_PASSAGES_PER_PAGE) -> str:
    """The page's introduction (where Wikipedia states the key facts) and its
    `count - 1` best-matching other passages, each at most the excerpt length,
    in page order and joined by PASSAGE_SEPARATOR."""
    return PASSAGE_SEPARATOR.join(_ranked_passages(text, claim, count, with_intro=True))


def cap_page_text(text: str) -> str:
    return (text or "")[:WIKI_MAX_PAGE_CHARS]


def wikipedia_page_url(title: str) -> str:
    return WIKI_PAGE_BASE + requests.utils.quote(title.replace(" ", "_"), safe="_(),:'!/")


class WikipediaClient:
    """Client for Wikipedia REST API"""

    def __init__(self):
        self.search_url = "https://en.wikipedia.org/w/rest.php/v1/search/page"
        self.summary_url = "https://en.wikipedia.org/api/rest_v1/page/summary/"
        self.text_url = "https://en.wikipedia.org/w/api.php"
        self._timeout = WIKI_TIMEOUT
        self._transport = None  # tests inject a mock transport here

    def _async_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self._timeout, transport=self._transport)

    @property
    def access_token(self):
        """Lazy load access token to ensure .env is loaded first"""
        return os.getenv("WIKIPEDIA_ACCESS_TOKEN")

    @property
    def user_agent(self) -> str:
        """Wikimedia refuses clients whose User-Agent has no URL or contact
        address (403 "Please respect our robot policy"). Set WIKIPEDIA_USER_AGENT
        to name your own contact, e.g. "MetaCheck/1.0 (https://your.site; you@your.site)"."""
        return os.getenv("WIKIPEDIA_USER_AGENT", "").strip() or DEFAULT_WIKI_USER_AGENT

    @property
    def headers(self):
        """Build headers with optional auth token"""
        headers = {
            "User-Agent": self.user_agent,
        }
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def search_pages(self, query: str, limit: int = 5) -> List[dict]:
        """Search Wikipedia pages"""
        try:
            response = requests.get(
                self.search_url,
                params={"q": query, "limit": limit},
                headers=self.headers,
                timeout=self._timeout
            )
            response.raise_for_status()
            data = response.json()
            return data.get("pages", [])
        except requests.RequestException as e:
            print(f"Wikipedia search error: {e}")
            return []

    def get_summary(self, title: str) -> Optional[dict]:
        """Get page summary"""
        try:
            response = requests.get(
                self.summary_url + requests.utils.quote(title),
                headers=self.headers,
                timeout=self._timeout
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            print(f"Wikipedia summary error: {e}")
            return None

    def search_for_claim(
        self, claim: str, max_results: int = 3
    ) -> Tuple[List[Evidence], SearchStatus]:
        """
        Search Wikipedia for information related to a claim.
        Returns tuple of (evidence_list, status).
        """
        try:
            pages = self.search_pages(claim, limit=max_results)

            # Check if search itself failed (returned empty due to error)
            if pages is None:
                status = SearchStatus(
                    tool="wikipedia",
                    status="error",
                    results_count=0,
                    error_message="Wikipedia search failed"
                )
                return [], status

            evidence_list = []

            for page in pages:
                title = page.get("title", "")
                summary = self.get_summary(title)

                if summary:
                    evidence = Evidence(
                        source_name=f"Wikipedia: {title}",
                        source_type="wikipedia",
                        url=summary.get("content_urls", {}).get("desktop", {}).get("page", ""),
                        snippet=clean_excerpt(summary.get("extract", "")),
                        relevance_score=0.7,
                        credibility_score=0.8,  # Wikipedia is generally credible but community-edited
                        stance="neutral"  # Wikipedia aims for neutral POV
                    )
                    evidence_list.append(evidence)

            if evidence_list:
                status = SearchStatus(
                    tool="wikipedia",
                    status="success",
                    results_count=len(evidence_list)
                )
            else:
                status = SearchStatus(
                    tool="wikipedia",
                    status="no_results",
                    results_count=0
                )

            return evidence_list, status

        except Exception as e:
            error_msg = str(e)
            print(f"Wikipedia search_for_claim error: {error_msg}")
            status = SearchStatus(
                tool="wikipedia",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status

    async def search_pages_async(self, query: str, limit: int = 5) -> Optional[List[dict]]:
        """Async Wikipedia search. None when the request failed."""
        try:
            async with self._async_client() as client:
                response = await client.get(
                    self.search_url,
                    params={"q": query, "limit": limit},
                    headers=self.headers,
                )
            response.raise_for_status()
            data = response.json()
            return data.get("pages", [])
        except (httpx.HTTPError, ValueError) as e:
            print(f"Wikipedia search error (async): {e}")
            return None

    async def get_summary_async(self, title: str) -> Optional[dict]:
        """Async page summary (the introduction)."""
        try:
            async with self._async_client() as client:
                response = await client.get(
                    self.summary_url + requests.utils.quote(title),
                    headers=self.headers,
                )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as e:
            print(f"Wikipedia summary error (async): {e}")
            return None

    async def get_page_text_async(self, title: str) -> Optional[str]:
        """The page's plain text, cut at WIKI_MAX_PAGE_CHARS. None when the
        request fails or the response is larger than WIKI_MAX_PAGE_BYTES, which
        is read no further. A timeout is raised to the caller."""
        params = {"action": "query", "prop": "extracts", "explaintext": 1, "format": "json",
                  "formatversion": 2, "redirects": 1, "titles": title}
        try:
            async with self._async_client() as client:
                async with client.stream("GET", self.text_url, params=params, headers=self.headers) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > WIKI_MAX_PAGE_BYTES:
                            print(f"Wikipedia page too large, using the introduction: {title}")
                            return None
            pages = json.loads(bytes(body)).get("query", {}).get("pages", [])
            text = pages[0].get("extract", "") if pages else ""
            return cap_page_text(text) or None
        except httpx.TimeoutException:
            raise
        except (httpx.HTTPError, ValueError, AttributeError) as e:
            print(f"Wikipedia page text error (async): {e}")
            return None

    async def _page_evidence(self, title: str, claim: str) -> Optional[Evidence]:
        """The page passage that matches the claim; the introduction when the
        text cannot be fetched; None on a timeout or when neither is available."""
        try:
            text = await self.get_page_text_async(title)
            if text:
                snippet = select_passages(text, claim)
            else:
                summary = await self.get_summary_async(title)
                snippet = clean_excerpt((summary or {}).get("extract", ""))
        except httpx.TimeoutException:
            print(f"Wikipedia page timed out, dropped: {title}")
            return None
        if not snippet:
            return None
        return Evidence(
            source_name=f"Wikipedia: {title}",
            source_type="wikipedia",
            url=wikipedia_page_url(title),
            snippet=snippet,
            relevance_score=0.7,
            credibility_score=0.8,
            stance="neutral",
        )

    async def search_for_claim_async(
        self, claim: str, max_results: int = 3, topic: str = ""
    ) -> Tuple[List[Evidence], SearchStatus]:
        """Search with the suggested article title (`topic`, when given) and a
        keyword query built from the claim (the full sentence only when that
        finds nothing). Keep the pages that are about the claim (rank_pages),
        then take from each the passages that match the claim. Pages are
        fetched in parallel."""
        try:
            topic = (topic or "").strip()
            pool = min(max(2 * max_results, WIKI_CANDIDATES_MIN), WIKI_CANDIDATES_MAX)
            query = keyword_query(claim)
            searches = ([topic] if topic else []) + [query]
            results = await asyncio.gather(*(self.search_pages_async(q, limit=pool) for q in searches))
            if not any(results) and query != claim:
                results.append(await self.search_pages_async(claim, limit=pool))
            if all(r is None for r in results):
                pages = None
            else:
                if topic and results[0]:
                    # Wikipedia's top result for the suggested title is that article
                    results[0] = [{**results[0][0], "topic_best": True}, *results[0][1:]]
                seen, pages = set(), []
                for page in (p for r in results if r for p in r):
                    if page.get("title") and page["title"] not in seen:
                        seen.add(page["title"])
                        pages.append(page)
                pages = rank_pages(pages, claim, topic, max_results)

            if pages is None:
                status = SearchStatus(
                    tool="wikipedia",
                    status="error",
                    results_count=0,
                    error_message="Wikipedia search failed"
                )
                return [], status

            titles = [p.get("title", "") for p in pages[:max_results] if p.get("title")]
            found = await asyncio.gather(*(self._page_evidence(t, claim) for t in titles))
            evidence_list = [e for e in found if e is not None]

            if evidence_list:
                status = SearchStatus(
                    tool="wikipedia",
                    status="success",
                    results_count=len(evidence_list)
                )
            else:
                status = SearchStatus(
                    tool="wikipedia",
                    status="no_results",
                    results_count=0
                )

            return evidence_list, status

        except Exception as e:
            error_msg = str(e)
            print(f"Wikipedia search_for_claim_async error: {error_msg}")
            status = SearchStatus(
                tool="wikipedia",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status


# ============================================================================
# TAVILY CLIENT (Web Search)
# ============================================================================

# Web results asked from Tavily per wanted result, before copies are removed
# (Tavily returns at most 20). The same article is often published on several
# sites or language versions of one site with the same text.
WEB_CANDIDATES_PER_RESULT = 2
WEB_CANDIDATES_MAX = 20
# Excerpts shorter than this ("Read more...") are no evidence of copying
COPY_MIN_CHARS = 120


_TITLE_LABEL = re.compile(r"^\s*title\s*:\s*", re.IGNORECASE)
# An object, or a list of objects, strings or numbers: raw data, not prose
_DATA_START = re.compile(r'^(\{|\[\s*[\{\["\d-])')


def has_own_text(content: str, title: str) -> bool:
    """False for a web result whose content is only its title or raw data (JSON),
    which gives the model nothing to judge. Markdown links and citation marks
    ("[1]") are removed first, so prose that starts with them is kept."""
    text = clean_excerpt(content, limit=len(content or ""))
    if _DATA_START.match(text):
        return False
    rest = _TITLE_LABEL.sub("", text)
    if title and rest.casefold().startswith(title.strip().casefold()):
        rest = rest[len(title.strip()):]
    return bool(re.search(r"\w", rest))


_MINUS_STYLES = str.maketrans({"−": "-", "–": "-", "—": "-"})
# Words, plus what changes a number's meaning: a sign right before it, or a comparison
_COPY_TOKEN = re.compile(r"[-+](?=\d)|[<>≤≥]|\w+")


def _copy_text(text: str) -> str:
    """The excerpt without case, punctuation or spacing differences, keeping the
    signs and comparisons that change a number ("+25%" is not "-25%")."""
    return " ".join(_COPY_TOKEN.findall((text or "").casefold().translate(_MINUS_STYLES)))


def is_copy(a: str, b: str) -> bool:
    """Two excerpts are copies of one text when, without case, punctuation or
    spacing differences, they are the same or one contains the other in full
    (a shorter cut). A version that goes on differently, such as a correction
    or an update, is not a copy, even if it starts the same way."""
    shorter, longer = sorted((_copy_text(a), _copy_text(b)), key=len)
    return len(shorter) >= COPY_MIN_CHARS and shorter in longer


class TavilyClient:
    """Client for Tavily Search API - fast web search with relevance scoring"""

    def __init__(self):
        self.base_url = "https://api.tavily.com/search"
        self._timeout = 10

    @property
    def api_key(self):
        """Lazy load API key to ensure .env is loaded first"""
        return os.getenv("TAVILY_API_KEY")

    async def search_async(
        self,
        query: str,
        max_results: int = 5,
        search_depth: str = "basic"  # "basic" or "advanced"
    ) -> Tuple[List[Evidence], SearchStatus]:
        """
        Search using Tavily API.

        Args:
            query: Search query (claim text)
            max_results: Max number of results to return
            search_depth: "basic" for faster, "advanced" for more thorough

        Returns:
            Tuple of (evidence_list, status)
        """
        if not self.api_key:
            status = SearchStatus(
                tool="web_search",
                status="no_api_key",
                results_count=0,
                error_message="TAVILY_API_KEY not configured"
            )
            return [], status

        try:
            payload = {
                "api_key": self.api_key,
                "query": query,
                # Extra candidates replace copies of a text already found
                "max_results": min(max_results * WEB_CANDIDATES_PER_RESULT, WEB_CANDIDATES_MAX),
                "search_depth": search_depth,
                "include_answer": False,  # We want raw results, not AI summary
                "include_raw_content": False,  # Save bandwidth
            }

            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(self.base_url, json=payload)
                response.raise_for_status()
                data = response.json()

            evidence_list = []
            results = data.get("results", [])

            for result in results:
                if len(evidence_list) == max_results:
                    break
                if not has_own_text(result.get("content", ""), result.get("title", "")):
                    continue  # a title or raw data only; another candidate takes its place
                # Tavily returns: title, url, content, score (0-1)
                evidence = Evidence(
                    source_name=clean_title(result.get("title", "")) or "Unknown Source",
                    source_type="web_search",
                    url=result.get("url", ""),
                    snippet=clean_excerpt(result.get("content", "")),
                    relevance_score=min(1.0, max(0.0, result.get("score", 0.5))),
                    # Scored here, before the model sees it, so the verdict uses the real score
                    credibility_score=classify_web_source(
                        result.get("url", ""), result.get("title", ""), result.get("content", "")
                    )["credibility_score"],
                    stance="neutral"  # Will be determined by agent
                )
                if is_wikipedia_url(evidence.url):
                    # Same type and score as the Wikipedia API, whichever search finds the page
                    title = evidence.source_name.removesuffix(" - Wikipedia")
                    evidence = evidence.model_copy(update={
                        "source_type": "wikipedia",
                        "credibility_score": 0.8,
                        "source_name": f"Wikipedia: {title}",
                    })
                # Compare the cleaned excerpts: raw texts of one page can differ only in markup
                kept = next((i for i, e in enumerate(evidence_list) if is_copy(e.snippet, evidence.snippet)), None)
                if kept is None:
                    evidence_list.append(evidence)
                elif len(evidence.snippet) > len(evidence_list[kept].snippet):
                    evidence_list[kept] = evidence  # the fuller copy of the same text replaces the cut one

            if evidence_list:
                status = SearchStatus(
                    tool="web_search",
                    status="success",
                    results_count=len(evidence_list)
                )
            else:
                status = SearchStatus(
                    tool="web_search",
                    status="no_results",
                    results_count=0
                )

            return evidence_list, status

        except httpx.HTTPStatusError as e:
            error_msg = f"HTTP {e.response.status_code}: {str(e)}"
            print(f"Tavily API error: {error_msg}")
            status = SearchStatus(
                tool="web_search",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status
        except Exception as e:
            error_msg = str(e)
            print(f"Tavily API error: {error_msg}")
            status = SearchStatus(
                tool="web_search",
                status="error",
                results_count=0,
                error_message=error_msg
            )
            return [], status


# ============================================================================
# SINGLETON INSTANCES
# ============================================================================

# Create singleton instances for use throughout the application
google_fact_check_client = GoogleFactCheckClient()
wikipedia_client = WikipediaClient()
tavily_client = TavilyClient()
