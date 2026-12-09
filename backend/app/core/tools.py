"""
MetaCheck Function Tools

Function tools for agent use (Wikipedia search, Google Fact Check).
Evidence bundles carry the success/failure status of each search.
"""

import asyncio
from agents import RunContextWrapper, function_tool

from app.core.clients import google_fact_check_client, query_with_topic, wikipedia_client, tavily_client
from app.core.evidence import ClaimRunContext, combined_status
from app.core.models import SearchStatus, EvidenceBundle, SearchStatusSummary


# ============================================================================
# WIKIPEDIA SEARCH TOOL
# ============================================================================

@function_tool
async def wikipedia_search_tool(claim: str) -> str:
    """
    Retrieve evidence from Wikipedia.

    Args:
        claim: The factual claim to search for

    Returns:
        Formatted string with Wikipedia evidence and status
    """
    evidence, status = await wikipedia_client.search_for_claim_async(claim, max_results=2)

    # Include status in response so it's visible
    status_prefix = ""
    if status.status == "error":
        status_prefix = f"[SEARCH ERROR: {status.error_message}] "
    elif status.status == "no_results":
        status_prefix = "[SEARCH OK - NO RESULTS] "

    if not evidence:
        if status.status == "error":
            return f"{status_prefix}Wikipedia search failed: {status.error_message}"
        return f"{status_prefix}No Wikipedia evidence found."

    result = f"[SEARCH OK] Retrieved {len(evidence)} pieces of Wikipedia evidence:\n\n"
    for i, ev in enumerate(evidence, 1):
        result += f"{i}. {ev.source_name}\n"
        result += f"   URL: {ev.url}\n"
        result += f"   Snippet: {ev.snippet}\n"
        result += f"   Credibility: {ev.credibility_score}\n\n"

    return result


# ============================================================================
# GOOGLE FACT CHECK TOOL
# ============================================================================

@function_tool
async def google_fact_check_tool(claim: str) -> str:
    """
    Query Google Fact Check API for professional fact-checks.

    Args:
        claim: The factual claim to fact-check

    Returns:
        Formatted string with fact-check results and status
    """
    evidence, status = await google_fact_check_client.search_fact_checks_async(claim, max_results=5)

    # Include status in response so it's visible
    if status.status == "no_api_key":
        return "[NO API KEY] Google Fact Check API key not configured. Fact-check database queries are disabled."
    elif status.status == "error":
        return f"[SEARCH ERROR] Google Fact Check API failed: {status.error_message}"

    if not evidence:
        return "[SEARCH OK - NO RESULTS] No professional fact-checks found for this claim."

    result = f"[SEARCH OK] Found {len(evidence)} professional fact-checks:\n\n"
    for i, ev in enumerate(evidence, 1):
        result += f"{i}. {ev.source_name}\n"
        result += f"   URL: {ev.url}\n"
        result += f"   Assessment: {ev.snippet}\n"
        result += f"   Stance: {ev.stance}\n\n"

    return result


# ============================================================================
# PARALLEL EVIDENCE TOOL (Wikipedia + Fact Check)
# ============================================================================

@function_tool
async def wiki_fact_evidence_tool(claim: str) -> EvidenceBundle:
    """
    Run Wikipedia and Google Fact Check in parallel for a claim and return structured evidence.
    """
    wiki_task = wikipedia_client.search_for_claim_async(claim, max_results=2)
    fact_task = google_fact_check_client.search_fact_checks_async(claim, max_results=5)

    (wiki_evidence, wiki_status), (fact_evidence, fact_status) = await asyncio.gather(
        wiki_task, fact_task
    )

    status_summary = SearchStatusSummary(
        wikipedia=wiki_status,
        google_fact_check=fact_status,
    )

    # Combine evidence from both sources
    combined = []
    combined.extend(wiki_evidence or [])
    combined.extend(fact_evidence or [])

    return EvidenceBundle(evidence=combined, search_status=status_summary)


# ============================================================================
# COMPREHENSIVE EVIDENCE TOOL (Tavily + Wikipedia + Fact Check)
# ============================================================================

def _evidence_search_available(ctx, _agent):
    record = ctx.context
    return not (isinstance(record, ClaimRunContext) and record.limit_initial_search
                and record.initial_search_started)


@function_tool(is_enabled=_evidence_search_available)
async def comprehensive_evidence_tool(
    ctx: RunContextWrapper[ClaimRunContext], claim: str, mode: str = "basic", web_query: str = ""
) -> EvidenceBundle:
    """
    Run Tavily, Wikipedia, and Google Fact Check in parallel for comprehensive evidence gathering.

    Args:
        claim: The factual claim to verify
        mode: "basic" or "comprehensive" - affects result limits
        web_query: Optional neutral query for the existing web search, aimed at
            evidence testing the assertion. This replaces the web query only;
            the original claim remains the assertion assessed and is used by
            Wikipedia and fact-check searches. Empty uses the original claim.

    Returns:
        EvidenceBundle with all evidence and search status summary. Every source
        carries a source_id that is unique within this claim's run.
    """
    # Load source limits from settings
    from app.core.tool_settings import load_tool_settings
    tool_settings = load_tool_settings()
    mode_settings = tool_settings["verification_scope"][mode]
    perf_settings = tool_settings["performance_cost_controls"]

    max_web = int(mode_settings.get("max_web_sources", 5))
    max_wiki = int(mode_settings.get("max_wikipedia_sources", 3))
    max_fact = int(mode_settings.get("max_fact_check_sources", 3))
    tavily_depth = perf_settings.get("tavily_search_depth", "basic")

    # The claim's run context, not the model, owns the evidence
    record = ctx.context if isinstance(ctx.context, ClaimRunContext) else ClaimRunContext(claim=claim)
    if record.limit_initial_search and record.initial_search_started:
        return EvidenceBundle(evidence=list(record.inventory), search_status=combined_status(record))
    record.initial_search_started = True
    # Keep the assertion anchored to the run context even if the model rewords
    # the tool argument. Only Tavily uses the separately formulated query.
    original_claim = record.claim
    claim_query = query_with_topic(original_claim, record.topic)
    web_search_query = query_with_topic(web_query.strip() or original_claim, record.topic)

    # Each provider runs on its own: an error in one becomes that provider's
    # "error" status and never discards another provider's results.
    # A source switched off on the Settings page is not searched and reports "disabled".
    if mode_settings.get("wikipedia_enabled", True):
        wiki_search = wikipedia_client.search_for_claim_async(
            original_claim, max_results=max_wiki, topic=record.wikipedia_query)
    else:
        wiki_search = _disabled("wikipedia")
    tasks = [
        asyncio.ensure_future(_isolated("web_search", tavily_client.search_async(
            web_search_query, max_results=max_web, search_depth=tavily_depth))),
        asyncio.ensure_future(_isolated("wikipedia", wiki_search)),
        asyncio.ensure_future(_isolated("google_fact_check", google_fact_check_client.search_fact_checks_async(
            claim_query, max_results=max_fact))),
    ]
    try:
        results = await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        # The claim timed out mid-search: keep what the finished providers found.
        _record(record, [task.result() if task.done() and not task.cancelled() else None for task in tasks])
        raise

    combined, status_summary = _record(record, results)
    return EvidenceBundle(evidence=combined, search_status=status_summary)


_PROVIDERS = ("web_search", "wikipedia", "google_fact_check")


async def _disabled(tool: str):
    return [], SearchStatus(tool=tool, status="disabled", results_count=0)


async def _isolated(tool: str, search):
    """Run one provider search; any exception becomes an error status."""
    try:
        return await search
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # parsing errors, unexpected responses, etc.
        return [], SearchStatus(tool=tool, status="error", results_count=0,
                                error_message=f"{type(exc).__name__}: {exc}")


def _record(record: ClaimRunContext, results):
    """Add provider results (None = did not finish) to the record, in fixed order."""
    statuses = {}
    evidence = {}
    for tool, result in zip(_PROVIDERS, results):
        if result is None:
            statuses[tool] = SearchStatus(tool=tool, status="error", results_count=0,
                                          error_message="Search did not finish before the claim timed out")
            evidence[tool] = []
        else:
            evidence[tool], statuses[tool] = result
    summary = SearchStatusSummary(**statuses)
    combined = record.add_results(evidence["web_search"], evidence["wikipedia"],
                                  evidence["google_fact_check"], summary)
    return combined, summary
