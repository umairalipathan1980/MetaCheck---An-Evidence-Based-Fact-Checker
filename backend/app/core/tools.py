"""
MetaCheck Function Tools

Function tools for agent use (Wikipedia search, Google Fact Check).
Evidence bundles carry the success/failure status of each search.
"""

import asyncio
from agents import RunContextWrapper, function_tool

from app.core.clients import google_fact_check_client, wikipedia_client, tavily_client
from app.core.evidence import ClaimRunContext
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

@function_tool
async def comprehensive_evidence_tool(
    ctx: RunContextWrapper[ClaimRunContext], claim: str, mode: str = "basic"
) -> EvidenceBundle:
    """
    Run Tavily, Wikipedia, and Google Fact Check in parallel for comprehensive evidence gathering.

    Args:
        claim: The factual claim to verify
        mode: "basic" or "comprehensive" - affects result limits

    Returns:
        EvidenceBundle with all evidence and search status summary. Every source
        carries a source_id that is unique within this claim's run.
    """
    # Load source limits from settings
    from app.core.tool_settings import load_tool_settings
    tool_settings = load_tool_settings()
    mode_settings = tool_settings["verification_scope"][mode]
    perf_settings = tool_settings["performance_cost_controls"]

    max_web = int(mode_settings.get("max_web_sources", 3 if mode == "basic" else 5))
    max_wiki = int(mode_settings.get("max_wikipedia_sources", 2 if mode == "basic" else 3))
    max_fact = int(mode_settings.get("max_fact_check_sources", 2 if mode == "basic" else 3))
    tavily_depth = perf_settings.get("tavily_search_depth", "basic")

    # Create parallel tasks
    tavily_task = tavily_client.search_async(claim, max_results=max_web, search_depth=tavily_depth)
    wiki_task = wikipedia_client.search_for_claim_async(claim, max_results=max_wiki)
    fact_task = google_fact_check_client.search_fact_checks_async(claim, max_results=max_fact)

    # Execute in parallel
    (web_evidence, web_status), (wiki_evidence, wiki_status), (fact_evidence, fact_status) = await asyncio.gather(
        tavily_task, wiki_task, fact_task
    )

    # Create status summary
    status_summary = SearchStatusSummary(
        web_search=web_status,
        wikipedia=wiki_status,
        google_fact_check=fact_status,
    )

    # Record everything in the claim's run context; it, not the model, owns the evidence
    record = ctx.context if isinstance(ctx.context, ClaimRunContext) else ClaimRunContext(claim=claim)
    combined = record.add_results(web_evidence, wiki_evidence, fact_evidence, status_summary)

    return EvidenceBundle(evidence=combined, search_status=status_summary)
