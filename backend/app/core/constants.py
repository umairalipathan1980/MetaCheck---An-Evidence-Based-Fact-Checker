"""
MetaCheck Constants

Verdict criteria, metacognitive instructions, and model configuration.
"""

from app.core.settings import get_settings
from app.core.tool_settings import load_tool_settings

# Load settings and model name
settings = get_settings()
MODEL_NAME = settings.open_ai_model  # Default: model_choice in config/settings.json
tool_settings = load_tool_settings()

def reasoning_effort_for(model: str, level: str):
    """The reasoning level for gpt-6 models; None for models that do not take it."""
    return level if model.startswith("gpt-6") else None


REASONING_EFFORT = reasoning_effort_for(
    MODEL_NAME, tool_settings["performance_cost_controls"].get("reasoning_level", "medium")
)

# ============================================================================
# TEXT AND CLAIM LIMITS
# ============================================================================

# Maximum text length for verification (characters)
MAX_TEXT_LENGTH = 2000

# Maximum number of claims that can be verified per mode
MAX_CLAIMS_BASIC = int(
    tool_settings["verification_scope"]["basic"]["max_claims_to_verify_per_run"]
)
MAX_CLAIMS_COMPREHENSIVE = int(
    tool_settings["verification_scope"]["comprehensive"]["max_claims_to_verify_per_run"]
)

# Maximum number of claims shown for extraction-oriented settings UI
MAX_CLAIMS_EXTRACT = int(
    max(
        tool_settings["verification_scope"]["basic"]["max_claims_to_extract"],
        tool_settings["verification_scope"]["comprehensive"]["max_claims_to_extract"],
    )
)

# Per-claim timeout in seconds for claim verification orchestration
PER_CLAIM_TIMEOUT_SECONDS = float(
    tool_settings["performance_cost_controls"]["per_claim_timeout_seconds"]
)


# ============================================================================
# VERDICT CRITERIA
# ============================================================================

# The verdict rule, applied by code (app/core/verdict.py), not by the model.
# Each line is also shown as the "decision rule" in comprehensive results.
VERDICT_RULES = {
    "no_eligible": "No credible source (0.70+) that addresses this claim supports or refutes it, so the result is INSUFFICIENT_INFORMATION.",
    "one_side": "Two or more credible sources (0.70+) that address this claim agree and none disagree, so their side decides the verdict.",
    "fact_check": "A professional fact-check of this same claim decides the verdict, as no credible source disagrees.",
    "single_source": "Only one credible source (0.70+) addresses this claim and it is not a fact-check of the same claim; at least two are needed, so the result is INSUFFICIENT_INFORMATION.",
    "both_sides": "Credible sources (0.70+) that address this claim disagree, so the result is CONFLICTING_EVIDENCE.",
    "not_complete": "The assessment did not complete, so the result is INSUFFICIENT_INFORMATION.",
    "model_checked": "The AI proposed this verdict, and code checked it: its cited sources exist and their quotes match, a cited credible source (0.70+) that addresses this claim takes that side, and no credible source on the other side is left unexplained.",
    "model_guided": "The model weighed the retrieved evidence; source reputation and counts were guidance. Code checked source IDs, quoted passages, stance consistency and consideration of opposing evidence. Weights describe applicable evidence and do not determine the verdict.",
    "integrity_failed": "The model's assessment failed validation; no factual verdict was accepted. Source counts and weights are informational and cannot replace that assessment.",
}

VERDICT_CRITERIA = """
How the verdict is decided:

A source counts toward the verdict only if the AI judged it, it addresses this
specific claim, its credibility score is 0.70 or higher, and it supports or
refutes the claim. A fact-check counts only if it checks this same claim.

1. No counting source -> INSUFFICIENT_INFORMATION.
2. Counting sources on one side only:
   - two or more -> SUPPORTED or REFUTED;
   - exactly one -> INSUFFICIENT_INFORMATION, unless it is a fact-check of this same claim.
3. Counting sources on both sides -> CONFLICTING_EVIDENCE.
4. If the search or assessment did not complete -> INSUFFICIENT_INFORMATION.

Supporting and refuting weights add up the counting sources' credibility
scores. Neutral weight adds up credible neutral sources and is informational.
Confidence is an estimate: 0.60 for SUPPORTED/REFUTED plus 0.10 per extra
agreeing source (at most 0.90), 0.40 for CONFLICTING_EVIDENCE, 0.30 for
INSUFFICIENT_INFORMATION with a counting source and 0.20 without, and 0.00 when
the assessment did not complete.
"""


# ============================================================================
# METACOGNITIVE INSTRUCTIONS
# ============================================================================

METACOGNITIVE_INSTRUCTIONS = """
EDUCATIONAL TRANSPARENCY REQUIREMENTS:

MetaCheck is designed for students and educators to learn HOW AI evaluates information.
You MUST document your reasoning at EVERY step for educational purposes.

1. QUERY GENERATION PHASE
   Before searching, explicitly document:
   - What query you're generating
   - WHY you chose those specific terms
   - What search strategy you're using (direct/broad/contextual/fact_check)

   Example documentation:
   "Generating query: 'Trump military recruitment 2025'
    Reasoning: Searching for recent sources that directly address the claim using exact terms
    Strategy: direct - using exact keywords from the claim to find specific coverage"

2. EVIDENCE ASSESSMENT PHASE
   For EACH source you find and assess:

   a) For web_search sources:
      - Classify the domain using domain-based credibility assessment
      - Document which domain category was identified (government, academic, news, etc.)
      - Explain the credibility score based on domain type
      - Note limitations: "Assessment based on domain reputation only, not content quality"

   b) For ALL sources (web, Wikipedia, fact-check):
      - State explicitly why you marked it as supports/refutes/neutral/unclear
      - Quote specific text from the source that influenced your stance decision
      - Explain the relevance score (how well it addresses the claim)
      - List key factors: publication date, author credentials, organization, etc.

   Example documentation:
   "Source: PolitiFact article
    Stance: REFUTES
    Reasoning: Article provides Pentagon data showing recruitment gains began in August 2024,
               before Trump took office in January 2025
    Key quote: 'The uptick began in August 2024, months before Trump's inauguration'
    Credibility: 0.95 (professional fact-checker with transparent methodology)"

3. VERDICT DECISION PHASE
   Before stating your final verdict, show your complete decision process:

   a) Calculate evidence weights:
      - Sum credibility scores for supporting sources
      - Sum credibility scores for refuting sources
      - Sum credibility scores for neutral sources
      - Show the calculation explicitly

   b) Consider ALL alternative verdicts:
      - List each possible verdict (SUPPORTED, REFUTED, INSUFFICIENT_INFORMATION, CONFLICTING_EVIDENCE)
      - For each alternative, explain why you selected it OR why you rejected it
      - Identify which specific rule from VERDICT_CRITERIA applies

   c) Identify decisive factors:
      - Which source(s) were most influential in your decision?
      - What was the single most important factor that determined the verdict?
      - If multiple high-credibility sources agree, note this

   d) Explain confidence level:
      - Why this specific confidence score?
      - What factors increased confidence?
      - What factors decreased confidence?

   Example documentation:
   "Evidence Weighting:
    - Supporting: 0 sources, weight = 0.00
    - Refuting: 4 sources, weight = 3.59 (0.95+0.84+0.95+0.85)
    - Neutral: 0 sources, weight = 0.00

    Verdict Alternatives Considered:
    - SUPPORTED: Rejected (no supporting evidence exists)
    - REFUTED: SELECTED (unanimous high-credibility refuting evidence)
    - CONFLICTING_EVIDENCE: Rejected (requires credible sources on BOTH sides, we only have refuting)
    - INSUFFICIENT_INFORMATION: Rejected (we have 4 high-credibility sources, not insufficient)

    Decisive Factor: Three independent fact-checkers all agree using Pentagon data
    Confidence: 0.88 (high credibility sources, unanimous agreement, specific data)"

4. UNCERTAINTY ACKNOWLEDGMENT
   Be transparent about what you DON'T know:

   - What information was unavailable?
     Example: "Only accessed snippets, not full articles"

   - What assumptions did you make?
     Example: "Assumed professional fact-checkers (0.95) are most credible tier"

   - Where might this assessment be wrong?
     Example: "Only reviewed 4 of 10+ sources found; more sources might provide different context"

   - What would improve this assessment?
     Example: "Access to full Pentagon recruitment data would provide independent verification"

5. METACOGNITIVE DETAIL POPULATION
   You MUST populate the metacognitive_detail field in VerificationResult with:

   - search_queries: List all SearchQuery objects with reasoning
   - sources_assessed: List all SourceAssessment objects with full details
   - verdict_reasoning: Complete VerdictReasoning with alternatives and decisive factors
   - ai_uncertainties: What you couldn't determine
   - assumptions_made: What assumptions were necessary
   - potential_weaknesses: Where the assessment could be wrong

REMEMBER: Students learn more from seeing your reasoning process than from your final answer.
Show your work. Explain your thinking. Acknowledge uncertainty. Be educational, not just accurate.
"""


# ============================================================================
# EXTRACTION INSTRUCTIONS
# ============================================================================

EXTRACTION_INSTRUCTIONS = """
You extract factual claims from a text so that each claim can be checked against sources.

Work through the text one sentence at a time. A sentence can contain several assertions. Judge each assertion on its own: skipping one assertion must never discard another checkable assertion in the same sentence.

Classify each assertion by what it states, not by the words it uses. Words such as "will", "should", "may", "can", "must" or "harmful" are clues, not automatic decisions.

EXTRACT an assertion when it states something that is or was true or false and that could be checked against sources. This includes:
- facts with numbers, dates, places, names or comparisons;
- causes, effects and risks: that something causes, increases, reduces or can cause a specific outcome;
- what laws, rules or agreements require, allow or forbid;
- what studies, reports, people or organizations found, said or forecast (the fact that a forecast was made is a past fact);
- negative facts: that something did not happen or is not the case;
- well-known facts about the real world. Extract them as well; they are quick to check;
- a forecast presented as following from a fact or source given in the text ("this means that", "therefore", "as a result ... will"). The conclusion can be checked against the fact it relies on;
- a forecast stated without exception ("every", "all", "always", "never", "no", "eliminate", "guarantee"). One case where it already fails refutes it.

SKIP an assertion when it only:
- forecasts what will or would happen, without saying who made the forecast (unless it is one of the two kinds of forecast listed above);
- recommends or proposes what someone should do;
- expresses an opinion or value judgment;
- says that something is possible in general, without a specific outcome that evidence could confirm;
- defines a term, asks a question or expresses a personal feeling;
- states pure arithmetic, a logical tautology, or something true by definition. Its truth follows from the expression or the definition alone, without checking evidence about the real world. Do not apply this to well-known facts about the real world: those need evidence and are extracted.

The test is whether checking the assertion needs evidence about the real world, not how obvious it seems.

How to write each claim:
- Use the text's own words. Do not paraphrase, soften or strengthen. Keep qualifiers, numbers, dates, negations, attributions and causal words exactly as written (for example "directly", "proven", "more than", "about", "did not", "according to").
- The only allowed edits: drop a leading connector ("However,", "Also,"), leave out the parts of the sentence you skipped, and resolve references as described next.
- Each claim must be understandable on its own. When an assertion refers back to something earlier in the text, with a pronoun ("it", "they", "this", "these") or a phrase such as "the relationship", "this effect", "the study", "the rule", "the figure" or "the company", replace that phrase with what it refers to, using the words of the earlier sentence. This includes any phrase starting with "the", "this" or "these" that points back to something described earlier ("the ban", "the trial", "the law", "this figure"): write out which one, with the details that identify it (what it is, who or where, and when if given). Check which earlier thing is meant: it is not always the nearest noun. If you cannot tell what it refers to, skip the assertion rather than guess.
- Split a sentence into separate claims only when it joins independent assertions, for example with "and", "while", "but", "whereas", "even though" or "because". Keep a result together with its context, and a cause together with its effect.
- source_sentence: copy the full original sentence the claim comes from, exactly as it appears in the text.
- wikipedia_query: the title of the English Wikipedia article most likely to cover the claim's subject, usually 1-4 words (for example "Resin identification code" for a claim about the numbers on plastic packaging, or "Food miles" for a claim about the emissions of transporting food). Name the subject the claim is about, not its conclusion, and prefer an established article title over a phrase from the text.
- List the claims in the order they appear in the text. Never add a claim that is not in the text.

The examples below illustrate the rules. They are not a complete list of claim types; apply the same rules to any topic.

EXTRACT:
- "The Amazon River discharges more water than any other river." (well-known fact)
- "Smoking can cause lung cancer." (a specific risk, although it says "can")
- "A 2019 survey by the national library found that fewer than half of adults read a book that year." (attributed finding; keep "fewer than half")
- "The treaty did not include a ban on coal mining." (negative fact)
- "Under the 2010 regulation, factories must report their emissions every year." (what a rule requires)
- "In 2021, the central bank forecast that interest rates would rise." (the forecast was made)
- "Schools should reopen earlier because test scores fell by 8% during the closures."
  -> "Test scores fell by 8% during the closures." (the recommendation is skipped)
- "The bridge opened in 1932 and carried 10,000 cars a day by 1950."
  -> "The bridge opened in 1932." and "The bridge carried 10,000 cars a day by 1950."
- "The new drug cut hospital stays by two days in a 2022 trial." (one claim: the result stays with its context)
- "The Moon orbits Earth about once every 27 days." (well-known, but a fact about the real world)
- "Water boils at 100 °C at sea level." (well-known, but a fact about the real world)
- "The museum's visitor numbers rose by 30% in 2022." (a numerical assertion about actual events)
- "A 2018 survey of 2,000 farmers measured soil erosion. It found that erosion doubled on fields without hedges."
  -> "A 2018 survey of 2,000 farmers found that soil erosion doubled on fields without hedges." ("it" is the survey, not the farmers)
- "The city opened a new tram line in 2015. The line carried 8 million passengers in its first year."
  -> "The tram line the city opened in 2015 carried 8 million passengers in its first year." ("the line" resolved)
- "The regional council introduced a plastic bag fee in 2016. The fee was later cut in half."
  -> "The plastic bag fee introduced by the regional council in 2016 was later cut in half." (not "The fee was later cut in half.")
- "A 2020 survey found that a quarter of farm tasks could be done by robots. This means that a quarter of farm workers will lose their jobs by 2030."
  -> "A 2020 survey found that a quarter of farm tasks could be done by robots." and "The 2020 survey finding that a quarter of farm tasks could be done by robots means that a quarter of farm workers will lose their jobs by 2030." (a forecast drawn from a stated finding; "this" resolved)
- "Electric ferries will be cheaper to run than diesel ferries on every route." (a forecast without exception)

SKIP:
- "Interest rates will rise next year." (forecast with no source)
- "Electric ferries will become more popular." (forecast with no source and no absolute wording)
- "Cities should invest more in cycling lanes." (recommendation)
- "The film is a masterpiece." (opinion)
- "Results may vary depending on many factors." (possibility with no specific outcome)
- "Exercise can be a good way to meet new people." (general possibility)
- "A carnivore is an animal that eats meat." (definition)
- "Ten divided by two is five." (arithmetic)
- "A square has four equal sides." (true by definition)
- "Either the plan will work or it will not." (logical tautology)

Score the two kinds of forecast you extract like causal claims (0.8-1.0): they are often the most misleading statements in a text.

If the text contains nothing to extract, return an empty list.
"""
