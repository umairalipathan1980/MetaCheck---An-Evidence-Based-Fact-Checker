"""
MetaCheck API Clients

External API client classes for fact-checking and Wikipedia.
"""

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

class WikipediaClient:
    """Client for Wikipedia REST API"""

    def __init__(self):
        self.search_url = "https://en.wikipedia.org/w/rest.php/v1/search/page"
        self.summary_url = "https://en.wikipedia.org/api/rest_v1/page/summary/"
        self._timeout = 10

    @property
    def access_token(self):
        """Lazy load access token to ensure .env is loaded first"""
        return os.getenv("WIKIPEDIA_ACCESS_TOKEN")

    @property
    def headers(self):
        """Build headers with optional auth token"""
        headers = {
            "User-Agent": "MetaCheck/1.0 (Educational Tool)",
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

    async def search_pages_async(self, query: str, limit: int = 5) -> List[dict]:
        """Async Wikipedia search."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(
                    self.search_url,
                    params={"q": query, "limit": limit},
                    headers=self.headers,
                )
            response.raise_for_status()
            data = response.json()
            return data.get("pages", [])
        except httpx.HTTPError as e:
            print(f"Wikipedia search error (async): {e}")
            return []

    async def get_summary_async(self, title: str) -> Optional[dict]:
        """Async page summary."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(
                    self.summary_url + requests.utils.quote(title),
                    headers=self.headers,
                )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as e:
            print(f"Wikipedia summary error (async): {e}")
            return None

    async def search_for_claim_async(
        self, claim: str, max_results: int = 3
    ) -> Tuple[List[Evidence], SearchStatus]:
        """Async variant of search_for_claim."""
        try:
            pages = await self.search_pages_async(claim, limit=max_results)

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
                summary = await self.get_summary_async(title)

                if summary:
                    evidence = Evidence(
                        source_name=f"Wikipedia: {title}",
                        source_type="wikipedia",
                        url=summary.get("content_urls", {}).get("desktop", {}).get("page", ""),
                        snippet=clean_excerpt(summary.get("extract", "")),
                        relevance_score=0.7,
                        credibility_score=0.8,
                        stance="neutral"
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
                "max_results": max_results,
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
                # Tavily returns: title, url, content, score (0-1)
                evidence = Evidence(
                    source_name=result.get("title", "Unknown Source"),
                    source_type="web_search",
                    url=result.get("url", ""),
                    snippet=clean_excerpt(result.get("content", "")),
                    relevance_score=min(1.0, max(0.0, result.get("score", 0.5))),
                    # Scored here, before the model sees it, so the verdict uses the real score
                    credibility_score=classify_web_source(result.get("url", ""))["credibility_score"],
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
                evidence_list.append(evidence)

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
