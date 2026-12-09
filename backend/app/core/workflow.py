"""
MetaCheck Workflow

Main verification workflow function.
"""

import asyncio
import os
from typing import Dict, List, Literal, Optional

from agents import Runner

from app.core.models import (
    ClaimAssessment,
    FinalAssessment,
    MetacognitiveDetail,
    MetacognitiveStep,
    SearchStatus,
    SearchStatusSummary,
    SourceQuality,
    VerificationResult,
)
from app.core.agents import build_verification_agent, claim_extractor
from app.core.evidence import (
    ClaimRunContext,
    attach_judgments,
    build_public_sources,
    combined_status,
    missing_credible,
    outcome_for,
)
from app.core.tool_settings import DEFAULT_VERDICT_METHOD, load_tool_settings
from app.core.verdict import FAILURE_TEXT, apply_verdict_policy, review_model_verdict, tally_evidence


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def evidence_failure_result(
    claim: str, ctx: ClaimRunContext, outcome: str, timeout_seconds: float = 0.0, mode: str = "basic"
) -> VerificationResult:
    """Result for a claim that could not be assessed.

    Keeps whatever the searches retrieved. Those sources were not assessed, so
    only fact-checks keep a stance (it comes from the publisher's rating).
    """
    evidence = [
        e if e.source_type == "fact_check" else e.model_copy(update={"stance": "unclear"})
        for e in ctx.inventory
    ]
    justification = FAILURE_TEXT[outcome].format(seconds=timeout_seconds)
    if outcome == "assessment_failed" and not evidence:
        justification = "The AI's assessment failed before any sources were found, so no verdict was reached."
    if outcome == "timeout" and evidence:
        justification += " The sources found before then are listed but were not assessed."
    result = VerificationResult(
        claim=claim,
        verdict="INSUFFICIENT_INFORMATION",
        confidence=0.0,
        justification=justification,
        key_sources=[],
        evidence_list=evidence,
    )
    apply_verdict_policy(result, tally_evidence(evidence, {}), mode, outcome)
    return result


def build_claim_result(
    claim: str, ctx: ClaimRunContext, assessment: ClaimAssessment, mode: str, method: str = "rule"
) -> VerificationResult:
    """Build a claim's result from its evidence record and the model's judgments.

    Every link, snippet and score comes from the record, and the verdict policy
    decides the verdict. If a source that could count toward the verdict was
    left unjudged, the outcome is "assessment_incomplete" and no verdict is reached.
    Both model methods validate the proposal. Guided mode fails closed when it
    cannot be validated; only the legacy method substitutes a rule verdict.
    """
    judged = attach_judgments(ctx.inventory, assessment.judgments,
                              trust_fact_check_interpretation=method == "model_guided")
    missing = ([e.source_id for e in ctx.inventory if e.source_id not in judged]
               if method == "model_guided" else missing_credible(ctx.inventory, judged))
    if missing:
        ctx.outcome = "assessment_incomplete"
    evidence, assessed, rejected, _unassessed = build_public_sources(ctx.inventory, judged, mode)

    result = VerificationResult(
        claim=claim,
        verdict="INSUFFICIENT_INFORMATION",
        confidence=0.0,
        justification="",
        key_sources=[],
        evidence_list=evidence,
    )
    if mode == "comprehensive":
        result.metacognitive_steps = [
            MetacognitiveStep(agent="metacognitive_orchestrator", action=s.action, reasoning=s.reasoning)
            for s in assessment.reasoning_steps
        ]
        result.metacognitive_detail = MetacognitiveDetail(
            claim=claim,
            search_strategy_summary=assessment.search_strategy_summary,
            sources_found=len(ctx.inventory),
            sources_assessed=assessed,
            sources_rejected=rejected,
            ai_uncertainties=assessment.ai_uncertainties,
            assumptions_made=assessment.assumptions_made,
            potential_weaknesses=assessment.potential_weaknesses,
        )
    # The AI's quality rating of every source that applies, in every mode
    result.source_quality = {
        sid: SourceQuality(evidence_quality=j.evidence_quality, reasoning=j.evidence_quality_reasoning)
        for sid, j in judged.items() if j.applies_to_claim
    }
    model = (review_model_verdict(assessment, evidence, judged, method)
             if method in {"model_checked", "model_guided"} else None)
    # Guided counts are informational even if integrity checks fail; they never vote.
    min_score = 0.0 if method == "model_guided" else 0.70
    apply_verdict_policy(result, tally_evidence(evidence, judged, min_score=min_score), mode, ctx.outcome, model)
    return result


TITLE_MAX_WORDS = 12


def text_title(text: str) -> str:
    """The text's title: a short first line, not ending like a sentence, with
    more text after it. Empty when the text has none."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return ""
    first = lines[0]
    if first[-1] in ".!?:;" or len(first.split()) > TITLE_MAX_WORDS:
        return ""
    return first


# ============================================================================
# MAIN WORKFLOW
# ============================================================================

async def verify_claims(
    text: str,
    mode: Literal["basic", "comprehensive"] = "basic",
    selected_claim_indices: Optional[List[int]] = None,
    selected_claim_texts: Optional[List[str]] = None,
    wikipedia_queries: Optional[Dict[str, str]] = None,
) -> FinalAssessment:
    """
    Main MetaCheck workflow with Phase 2 metacognitive layer.

    Args:
        text: Input text containing one or more claims.
        mode: "basic" for concise output or "comprehensive" for full detail.
        selected_claim_indices: Optional list of 0-indexed claim indices to verify.
                                Used only when selected_claim_texts is not provided.
        selected_claim_texts: Optional pre-extracted claim texts selected by the user.
                              If provided, verification skips extraction and uses these claims directly.
        wikipedia_queries: Optional Wikipedia article title for each claim text, from extraction.

    Returns:
        FinalAssessment with all results and metacognitive analysis
    """
    selected_mode = mode.lower()
    if selected_mode not in {"basic", "comprehensive"}:
        raise ValueError(f"Invalid mode '{mode}'. Expected 'basic' or 'comprehensive'.")

    tool_settings = load_tool_settings()
    per_claim_timeout_seconds = float(
        tool_settings.get("performance_cost_controls", {}).get("per_claim_timeout_seconds", 90)
    )
    verdict_method = tool_settings.get("performance_cost_controls", {}).get("verdict_method", DEFAULT_VERDICT_METHOD)

    # ----------------------------------------------------------------------
    # Step 1: Determine claims to verify
    # ----------------------------------------------------------------------
    if selected_claim_texts:
        claim_texts = [claim_text for claim_text in selected_claim_texts if claim_text]
    else:
        extracted = await Runner.run(
            claim_extractor,
            text,
        )
        claim_list = extracted.final_output
        claims = claim_list.claims if claim_list else []
        claim_texts = [claim.text for claim in claims]
        wikipedia_queries = {claim.text: claim.wikipedia_query for claim in claims if claim.wikipedia_query}
    wikipedia_queries = wikipedia_queries or {}

    if not claim_texts:
        assessment = FinalAssessment(
            input_text=text,
            total_claims=0,
            claim_results=[],
            overall_credibility="Average Confidence: 0.00",
            mode=selected_mode,
        )
        return assessment

    # Filter claims by selected indices if provided (only when we extracted inside verify)
    if selected_claim_indices is not None and not selected_claim_texts:
        # Validate indices
        valid_indices = [i for i in selected_claim_indices if 0 <= i < len(claim_texts)]
        if not valid_indices:
            assessment = FinalAssessment(
                input_text=text,
                total_claims=0,
                claim_results=[],
                overall_credibility="Average Confidence: 0.00",
                mode=selected_mode,
            )
            return assessment
        # Filter claims to only selected ones
        claim_texts = [claim_texts[i] for i in sorted(valid_indices)]

    # ----------------------------------------------------------------------
    # Step 2: Analyze each claim in parallel via orchestrator agents
    # Each claim gets its own orchestrator agent with:
    # - comprehensive_evidence_tool (Tavily + Wikipedia + Fact Check all in parallel)
    # Sources are scored when retrieved; the model judges them by ID and the
    # code builds the result.
    # All claims run in parallel (bounded by semaphore)
    # ----------------------------------------------------------------------
    semaphore = asyncio.Semaphore(int(os.getenv("METACHECK_MAX_CONCURRENCY", "5")))
    topic = text_title(text)

    async def analyze_claim(claim_text: str, ctx: ClaimRunContext):
        """
        Analyze a single claim using the orchestrator agent.

        The orchestrator gathers evidence with comprehensive_evidence_tool, which
        records every source in ctx, and returns judgments by source ID.
        """
        async with semaphore:
            agent = build_verification_agent(verdict_method, selected_mode)
            title_line = f"Title of the text the claim comes from: {ctx.topic}\n" if ctx.topic else ""
            agent_result = await Runner.run(
                agent,
                f"{title_line}Claim to verify: {claim_text}",
                context=ctx,
                max_turns=2,  # One evidence-tool turn followed by the final assessment
            )

            assessment: Optional[ClaimAssessment] = agent_result.final_output if agent_result else None
            claim_search_status = combined_status(ctx)
            outcome = outcome_for(ctx, None, False)
            if outcome == "complete" and not isinstance(assessment, ClaimAssessment):
                outcome = "assessment_failed"
            if outcome != "complete":
                ctx.outcome = outcome
                return evidence_failure_result(claim_text, ctx, outcome, mode=selected_mode), claim_search_status

            return build_claim_result(claim_text, ctx, assessment, selected_mode, verdict_method), claim_search_status

    async def analyze_claim_with_timeout(claim_text: str):
        """Run one claim; any failure stays with that claim."""
        ctx = ClaimRunContext(claim=claim_text, limit_initial_search=True, topic=topic,
                              wikipedia_query=(wikipedia_queries.get(claim_text) or "").strip())
        deadline = asyncio.get_running_loop().time() + per_claim_timeout_seconds
        try:
            result, status = await asyncio.wait_for(
                analyze_claim(claim_text, ctx),
                timeout=per_claim_timeout_seconds,
            )
            result.verification_seconds = round(per_claim_timeout_seconds - deadline + asyncio.get_running_loop().time(), 3)
            return result, status
        except asyncio.TimeoutError:
            outcome = outcome_for(ctx, None, True)
        except Exception as exc:  # model, parsing or processing error
            print(f"[VERIFY] Claim assessment failed for {claim_text[:60]!r}: {exc!r}")
            outcome = outcome_for(ctx, exc, False)
        ctx.outcome = outcome
        result = evidence_failure_result(claim_text, ctx, outcome, per_claim_timeout_seconds, selected_mode)
        result.verification_seconds = round(per_claim_timeout_seconds - deadline + asyncio.get_running_loop().time(), 3)
        return result, combined_status(ctx)

    # Run all claim analyses in parallel (bounded by semaphore)
    claim_tasks = [analyze_claim_with_timeout(claim_text) for claim_text in claim_texts]
    claim_task_results = await asyncio.gather(*claim_tasks)

    # Extract results and statuses
    claim_results = [cr for cr, _ in claim_task_results if cr]
    claim_statuses = [status for _, status in claim_task_results if status]

    # Trim results for basic mode to avoid returning extra reasoning fields
    if selected_mode == "basic":
        for cr in claim_results:
            cr.metacognitive_steps = []
            cr.metacognitive_detail = None

    # Aggregate search statuses from all claims
    # For each search type, aggregate results (total counts, worst status wins for errors)
    def aggregate_status(statuses: List[SearchStatus], tool: str) -> SearchStatus:
        """Aggregate statuses: sum counts, prefer errors over success."""
        if not statuses:
            return SearchStatus(tool=tool, status="no_results", results_count=0)
        if all(s.status == "disabled" for s in statuses):
            return SearchStatus(tool=tool, status="disabled", results_count=0)

        total_count = sum(s.results_count for s in statuses if s)
        has_error = any(s and s.status == "error" for s in statuses)
        has_no_api_key = any(s and s.status == "no_api_key" for s in statuses)
        has_success = any(s and s.status == "success" for s in statuses)

        if has_error:
            error_msg = next((s.error_message for s in statuses if s and s.error_message), None)
            return SearchStatus(tool=tool, status="error", results_count=total_count, error_message=error_msg)
        elif has_no_api_key:
            return SearchStatus(tool=tool, status="no_api_key", results_count=0)
        elif has_success:
            return SearchStatus(tool=tool, status="success", results_count=total_count)
        else:
            return SearchStatus(tool=tool, status="no_results", results_count=0)

    web_statuses = [s.web_search for s in claim_statuses if s and s.web_search]
    wiki_statuses = [s.wikipedia for s in claim_statuses if s and s.wikipedia]
    fact_statuses = [s.google_fact_check for s in claim_statuses if s and s.google_fact_check]

    search_status_summary = SearchStatusSummary(
        web_search=aggregate_status(web_statuses, "web_search"),
        wikipedia=aggregate_status(wiki_statuses, "wikipedia"),
        google_fact_check=aggregate_status(fact_statuses, "google_fact_check"),
    )

    # Calculate overall confidence from structured results
    overall_confidence = sum(cr.confidence for cr in claim_results) / len(claim_results) if claim_results else 0.5

    # Create final assessment with structured results
    assessment = FinalAssessment(
        input_text=text,
        total_claims=len(claim_results),
        claim_results=claim_results,  # Use the structured VerificationResults
        overall_credibility=f"Average Confidence: {overall_confidence:.2f}",
        mode=selected_mode,
        search_status=search_status_summary,
    )

    return assessment
