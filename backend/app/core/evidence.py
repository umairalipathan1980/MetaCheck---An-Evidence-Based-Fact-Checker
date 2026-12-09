"""
MetaCheck evidence record

Each claim gets one ClaimRunContext. The evidence tool writes every source it
retrieves into it, so the code (not the model) owns the evidence: IDs are
unique across tool calls, duplicates are kept once, and the evidence and real
search statuses survive if the model fails afterwards.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from app.core.domain import classify_web_source, is_wikipedia_url
from app.core.publication import same_work
from app.core.models import (
    DomainClassification,
    Evidence,
    RejectedSource,
    SearchStatus,
    SearchStatusSummary,
    SourceAssessment,
    SourceJudgment,
)

# When the same page comes from two tools, keep the more specific record.
TOOL_PRIORITY = {"fact_check": 0, "wikipedia": 1, "web_search": 2}
PROVIDERS = ("web_search", "wikipedia", "google_fact_check")
# Worst first: how a provider's statuses combine across a claim's tool calls.
STATUS_ORDER = ("error", "no_api_key", "success", "no_results", "disabled")


def dedupe_key(url: str) -> str:
    """Key for spotting the same page twice; never shown to users.

    Conservative on purpose: only the host's case, tracking parameters and the
    fragment are ignored. Scheme, "www." and trailing slashes stay significant,
    because they can point to different pages.
    """
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not k.lower().startswith("utm_")])
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))


def page_key(e: Evidence) -> str:
    """Which page a source comes from, used only for counting independent sources.

    Wikipedia pages are keyed by edition and decoded article path (mobile hosts
    normalized), never by display title, which is not a reliable identity.
    """
    if not is_wikipedia_url(e.url):
        return dedupe_key(e.url)
    parts = urlsplit(e.url)
    labels = (parts.hostname or "").lower().split(".")
    edition = labels[0] if len(labels) > 2 else ""
    article = " ".join(unquote(parts.path).removeprefix("/wiki/").replace("_", " ").casefold().split())
    return f"wiki:{edition}:{article}"


def same_excerpt(a: str, b: str) -> bool:
    """Equal after normalizing, or one (of at least 40 characters) contained in the other."""
    na, nb = _normalize_text(a or ""), _normalize_text(b or "")
    shorter, longer = sorted((na, nb), key=len)
    return na == nb or (len(shorter) >= 40 and shorter in longer)


@dataclass
class ClaimRunContext:
    """Everything the searches returned while verifying one claim."""

    claim: str
    inventory: List[Evidence] = field(default_factory=list)
    statuses: List[SearchStatusSummary] = field(default_factory=list)
    outcome: str = "complete"
    # Wikipedia article title suggested at extraction; empty when not known
    wikipedia_query: str = ""
    # Title of the text the claim comes from; empty when the text has none
    topic: str = ""
    limit_initial_search: bool = False
    initial_search_started: bool = False

    def add_results(
        self,
        web: List[Evidence],
        wiki: List[Evidence],
        fact: List[Evidence],
        status: Optional[SearchStatusSummary] = None,
    ) -> List[Evidence]:
        """Record one tool call's results and return them with their IDs."""
        self.statuses.append(status or SearchStatusSummary())
        touched: List[str] = []  # IDs this call added or merged into, in first-seen order

        incoming = sorted([*(fact or []), *(wiki or []), *(web or [])],
                          key=lambda e: TOOL_PRIORITY.get(e.source_type, 9))
        for item in incoming:
            # Merge only a true duplicate: same page and same excerpt. A different
            # excerpt of the same page is kept, so no retrieved text is lost.
            existing = next((e for e in self.inventory
                             if item.url and e.url and dedupe_key(e.url) == dedupe_key(item.url)
                             and same_excerpt(e.snippet, item.snippet)), None)
            if existing is None:
                item = item.model_copy(update={"source_id": f"S{len(self.inventory) + 1}"})
                self.inventory.append(item)
            else:
                # The higher-priority entry keeps its type and score; the longer
                # excerpt is kept, so text beyond a contained intro is never lost.
                base = item if TOOL_PRIORITY.get(item.source_type, 9) < TOOL_PRIORITY.get(
                    existing.source_type, 9) else existing
                snippet = max((existing.snippet or "", item.snippet or ""), key=len)
                merged = base.model_copy(update={"source_id": existing.source_id, "snippet": snippet})
                if merged != existing:
                    self.inventory[self.inventory.index(existing)] = merged
                item = merged
            if item.source_id not in touched:
                touched.append(item.source_id)
        # Built from the final record, so a later merge in the same call can
        # never leave the model with two versions of one ID.
        final = {e.source_id: e for e in self.inventory}
        return [final[sid] for sid in touched]


def combined_status(ctx: ClaimRunContext) -> SearchStatusSummary:
    """One status per provider across all of a claim's tool calls."""
    combined = {}
    for provider in PROVIDERS:
        found = [getattr(s, provider) for s in ctx.statuses if getattr(s, provider)]
        if not found:
            combined[provider] = SearchStatus(tool=provider, status="no_results")
            continue
        worst = min(found, key=lambda s: STATUS_ORDER.index(s.status))
        combined[provider] = SearchStatus(
            tool=provider,
            status=worst.status,
            results_count=sum(s.results_count for s in found),
            error_message=next((s.error_message for s in found if s.error_message), None),
        )
    return SearchStatusSummary(**combined)


def outcome_for(ctx: ClaimRunContext, error: Optional[BaseException], timed_out: bool) -> str:
    """Name what happened to a claim, for the justification text."""
    if timed_out:
        return "timeout"
    if error is not None or not ctx.statuses:
        # The model failed, or never ran the evidence search.
        return "assessment_failed"
    if ctx.inventory:
        return "complete"
    statuses = combined_status(ctx)
    searched = [getattr(statuses, p).status for p in PROVIDERS if getattr(statuses, p).status != "disabled"]
    if searched and all(s in ("error", "no_api_key") for s in searched):
        return "search_failed"
    return "no_evidence"


# ============================================================================
# MODEL JUDGMENTS -> PUBLIC SOURCES
# ============================================================================

CREDIBLE = 0.70  # Same threshold as the verdict rule

_FIXED_CREDIBILITY_REASONS = {
    "fact_check": "Professional fact-checker reached through the fact-check API (fixed score 0.95)",
    "wikipedia": "Wikipedia: community-edited encyclopedia (fixed score 0.80)",
}


def attach_judgments(
    inventory: List[Evidence], judgments: List[SourceJudgment], *, trust_fact_check_interpretation: bool = False,
) -> Dict[str, SourceJudgment]:
    """Key the model's judgments by source ID.

    Unknown IDs are dropped and the first judgment per ID wins. A fact-check's
    rating describes the assertion the fact-checker reviewed, which may be the
    opposite of the claim. It counts only when the model's own stance toward
    the claim agrees with the rating in the legacy methods; otherwise the
    fact-check is "unclear". Guided mode trusts the model's interpretation of
    the reviewed statement's polarity, including negation, and checks its citations.
    """
    by_id = {e.source_id: e for e in inventory if e.source_id}
    judged: Dict[str, SourceJudgment] = {}
    for judgment in judgments or []:
        source = by_id.get(judgment.source_id)
        if source is None or judgment.source_id in judged:
            continue
        if source.source_type == "fact_check" and not trust_fact_check_interpretation:
            rating = source.stance or "unclear"
            agrees = rating in ("supports", "refutes") and judgment.stance == rating
            judgment = judgment.model_copy(update={"stance": rating if agrees else "unclear"})
        judged[judgment.source_id] = judgment
    return judged


def missing_credible(inventory: List[Evidence], judged: Dict[str, SourceJudgment]) -> List[str]:
    """IDs of sources that could count toward a verdict but were not judged."""
    return [e.source_id for e in inventory
            if e.credibility_score >= CREDIBLE and e.source_id not in judged]


def _normalize_text(text: str) -> str:
    text = text.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'}))
    return " ".join(re.sub(r"[\"']", "", text).casefold().split())


def verified_quotes(quotes: List[str], snippet: str) -> List[str]:
    """Keep only quotes that actually appear in the source's snippet."""
    haystack = _normalize_text(snippet)
    return [q for q in quotes or [] if _normalize_text(q) and _normalize_text(q) in haystack]


def _assessment(source: Evidence, judgment: SourceJudgment, stance: str) -> SourceAssessment:
    classification = None
    credibility_reason = _FIXED_CREDIBILITY_REASONS.get(source.source_type, "")
    if source.source_type == "web_search":
        found = classify_web_source(source.url, source.source_name, source.snippet)
        classification = DomainClassification(**found)
        credibility_reason = found["reasoning"]
    return SourceAssessment(
        source_id=source.source_id,
        source_name=source.source_name,
        source_type=source.source_type,
        url=source.url,
        title=source.source_name,
        domain_category=classification.category if classification else None,
        domain_classification=classification,
        relevance_score=judgment.relevance_score,
        relevance_reasoning=judgment.relevance_reasoning or judgment.applicability_note,
        stance=stance,
        stance_reasoning=judgment.stance_reasoning,
        key_quotes=verified_quotes(judgment.key_quotes, source.snippet),
        evidence_quality=judgment.evidence_quality,
        evidence_quality_reasoning=judgment.evidence_quality_reasoning,
        credibility_score=source.credibility_score,
        credibility_reasoning=credibility_reason,
        snippet=source.snippet,
    )


def build_public_sources(
    inventory: List[Evidence], judged: Dict[str, SourceJudgment], mode: str
) -> Tuple[List[Evidence], List[SourceAssessment], List[RejectedSource], List[str]]:
    """Build what users see from the evidence record plus the model's judgments.

    Links, snippets and scores always come from the record. Sources judged as
    not addressing the claim stay visible as evidence with stance "unclear" (so
    the call can be checked) and are also listed as rejected. Sources
    without a judgment stay visible with stance "unclear" (fact-checks keep
    their rating).

    Returns (evidence, assessed, rejected, unassessed URLs).
    """
    evidence: List[Evidence] = []
    assessed: List[SourceAssessment] = []
    rejected: List[RejectedSource] = []
    unassessed: List[str] = []

    for source in inventory:
        judgment = judged.get(source.source_id)
        if judgment is None:
            stance = source.stance if source.source_type == "fact_check" else "unclear"
            evidence.append(source.model_copy(update={"stance": stance}))
            unassessed.append(source.url)
            continue
        if not judgment.applies_to_claim:
            rejected.append(RejectedSource(
                source_id=source.source_id,
                url=source.url,
                reason=judgment.reject_reason or judgment.applicability_note or "Does not address this claim",
            ))
            evidence.append(source.model_copy(update={"stance": "unclear"}))
            continue
        evidence.append(source.model_copy(update={
            "stance": judgment.stance,
            "relevance_score": judgment.relevance_score,
        }))
        if mode == "comprehensive":
            assessed.append(_assessment(source, judgment, judgment.stance))

    return evidence, assessed, rejected, unassessed


# ============================================================================
# INDEPENDENT ORIGINS (for counting only; every source stays visible)
# ============================================================================

def _same_text(a: str, b: str) -> bool:
    """Long excerpts that are (nearly) the same text, e.g. syndicated copies."""
    na, nb = _normalize_text(a or ""), _normalize_text(b or "")
    if len(na) < 120 or len(nb) < 120:
        return False  # short boilerplate ("Read more...") is not evidence of copying
    return SequenceMatcher(None, na, nb, autojunk=False).ratio() >= 0.90


def _id_number(source_id: str) -> int:
    return int(source_id[1:]) if source_id[1:].isdigit() else 10**6


def origin_groups(evidence: List[Evidence], judged: Dict[str, SourceJudgment]) -> Dict[str, str]:
    """Map each source ID to the root ID of its origin group.

    Sources are grouped when they repeat the same text, come from the same
    page, or present the same publication (app.core.publication); all three
    rules are deterministic. Only sources with the same stance are
    ever grouped, so grouping can lower a side's count but never remove the
    other side. The root is the group's lowest ID.
    """
    parent = {e.source_id: e.source_id for e in evidence if e.source_id}
    stance = {e.source_id: judged[e.source_id].stance if e.source_id in judged else e.stance
              for e in evidence if e.source_id}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        if stance[a] != stance[b]:
            return
        ra, rb = find(a), find(b)
        if ra != rb:
            low, high = sorted((ra, rb), key=_id_number)
            parent[high] = low

    sources = [e for e in evidence if e.source_id]
    for a, b in combinations(sources, 2):
        same_page = bool(a.url.strip() and b.url.strip()) and page_key(a) == page_key(b)
        if same_page or same_work(a, b) or _same_text(a.snippet, b.snippet):
            union(a.source_id, b.source_id)
    return {sid: find(sid) for sid in parent}
