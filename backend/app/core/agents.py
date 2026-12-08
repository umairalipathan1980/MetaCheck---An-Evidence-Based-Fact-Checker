"""
MetaCheck Agent Definitions

Agent definitions for claim extraction and orchestration.
"""

from agents import Agent, ModelSettings
from openai.types.shared import Reasoning

from app.core.models import ClaimAssessment, ClaimList, ComparisonAnalysis
from app.core.constants import (
    MODEL_NAME,
    REASONING_EFFORT,
    EXTRACTION_INSTRUCTIONS,
)
from app.core.tools import comprehensive_evidence_tool  # Parallel Tavily + Wikipedia + Fact Check
# REVERT TO PARALLEL: Uncomment line below to use wiki_fact_evidence_tool (without Tavily)
# from app.core.tools import wiki_fact_evidence_tool
# REVERT TO WEBSEARCH: Add WebSearchTool import above and use:
# from agents import Agent, WebSearchTool, ModelSettings
# from app.core.tools import wiki_fact_evidence_tool


def _reasoning() -> Reasoning | None:
    return Reasoning(effort=REASONING_EFFORT) if REASONING_EFFORT else None


def _model_settings(max_completion_tokens: int, temperature: float) -> ModelSettings:
    """Build model settings and omit temperature for gpt-5* and gpt-6* models."""
    settings_kwargs = {"max_completion_tokens": max_completion_tokens}
    if not MODEL_NAME.lower().startswith(("gpt-5", "gpt-6")):
        settings_kwargs["temperature"] = temperature
    return ModelSettings(reasoning=_reasoning(), **settings_kwargs)


# ============================================================================
# CLAIM EXTRACTOR AGENT
# ============================================================================

claim_extractor = Agent(
    name="claim_extractor",
    instructions=EXTRACTION_INSTRUCTIONS,
    model=MODEL_NAME,
    model_settings=ModelSettings(reasoning=_reasoning()),
    output_type=ClaimList,
)


# ============================================================================
# METACOGNITIVE ORCHESTRATOR AGENT
# ============================================================================

# ORIGINAL VERBOSE INSTRUCTIONS (commented for potential revert):
# instructions=f"""You are the MetaCheck orchestrator coordinating a fact-checking workflow.
# Your task:
# 1. Use 'claim_extractor' to extract check-worthy claims from input text
# 2. For EACH claim extracted:
#    a. Use 'WebSearchTool' to search the web for evidence
#    b. Use 'wikipedia_search_tool' to search Wikipedia for evidence
#    c. Use 'google_fact_check_tool' to query professional fact-checking databases
#    d. Synthesize ALL evidence and apply VERDICT_CRITERIA to reach a structured verdict
# {VERDICT_CRITERIA}
# {METACOGNITIVE_INSTRUCTIONS}
# For each claim, create VerificationResult with: claim, verdict (SUPPORTED/REFUTED/INSUFFICIENT_INFORMATION/CONFLICTING_EVIDENCE),
# confidence, justification, key_sources with URLs, evidence_list with Evidence objects (source_name, source_type, url, snippet,
# relevance_score, credibility_score, stance). Credibility: fact_check=0.95, wikipedia=0.8, web=0.5-0.85.
# Include actual URLs in all sources. Return OrchestratorOutput with claim_results.
# """

orchestrator = Agent(
    name="metacognitive_orchestrator",
    model=MODEL_NAME,
    model_settings=_model_settings(
        max_completion_tokens=2048,  # Optimized for cost efficiency (was 16384)
        temperature=0.1,  # Lower temperature for more consistent, deterministic factual outputs
    ),
    instructions="""Fact-check source assessor. For the claim you are given:
1. Call comprehensive_evidence_tool once. It searches the web, Wikipedia and fact-check databases in parallel and returns sources, each with a source_id (S1, S2, ...).
2. Return exactly one judgment for every source_id you received, referring to each source only by its source_id:
   - applies_to_claim: true when the source addresses the same factual question as the claim (same entities, and the same period and population where the claim names them), whether it confirms or contradicts the claim; false when it is about a different question, event, study or period (explain in reject_reason)
   - stance: judged separately: "supports", "refutes", "neutral" or "unclear" toward the claim as given, based only on the source's snippet
   - Example: for "a 2019 study found X", a source saying "the 2019 study found no X" applies and refutes; a source about a different study does not apply.
   - Fact-checks ("... Rating: ..."): the rating is about the statement the fact-checker reviewed, which may say the opposite of the claim. First compare that statement with the claim, then give the stance toward the claim. Example: for "smallpox was eradicated", a review of "smallpox was never eradicated" rated False supports the claim. If the reviewed statement is a different question, applies_to_claim is false.
   - relevance_score (0-1) and short reasoning
   - key_quotes: copy text exactly from the snippet, or leave empty
3. Do not write URLs, a verdict or a confidence score. The verdict is computed from your judgments.
""",
    tools=[
        comprehensive_evidence_tool,  # Parallel Tavily + Wikipedia + Fact Check (all-in-one)
        # REVERT TO PARALLEL: Replace line above with these to use wiki_fact_evidence_tool (no Tavily):
        # wiki_fact_evidence_tool,
        # REVERT TO WEBSEARCH: Replace line above with these to use WebSearchTool:
        # WebSearchTool(),
        # wiki_fact_evidence_tool,
    ],
    output_type=ClaimAssessment,
)



# ============================================================================
# COMPARISON ANALYZER AGENT
# ============================================================================

comparison_analyzer = Agent(
    name="comparison_analyzer",
    model=MODEL_NAME,
    model_settings=_model_settings(
        max_completion_tokens=8192,
        temperature=0.3,  # Slightly creative for engaging feedback
    ),
    instructions="""You are an educational feedback specialist analyzing how a student's fact-checking compares to AI analysis.

Your task:
Analyze the student's claims and verdicts against the AI's extracted claims and verdicts, providing CONCISE educational feedback.

You will receive:
1. Student claims: Each with claim text, verdict, confidence, reasoning, sources, and time spent
2. AI claims: Each with claim text, verdict, confidence, justification, and sources

Provide ONLY these two sections:

1. **overall_summary** (2-3 sentences maximum)
   - Brief high-level assessment of the student's performance
   - Note overall agreement/disagreement patterns
   - Keep it simple and encouraging

2. **areas_for_improvement** (2-4 bullet points, or empty array if performance was strong)
   - Specific, actionable suggestions
   - Focus on the most important improvements only
   - Leave empty if student work was already strong
   - Examples: "Consider checking fact-checking databases for controversial claims", "Source credibility assessment could be strengthened"

Do NOT populate: strengths, key_insights, claim_by_claim_feedback, learning_opportunities, or encouragement fields.

Keep all feedback brief, student-friendly, and focused on actionable insights.""",
    output_type=ComparisonAnalysis,
)
