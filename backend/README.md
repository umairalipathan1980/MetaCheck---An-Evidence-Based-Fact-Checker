# MetaCheck Backend (FastAPI)

FastAPI service exposing MetaCheck's verification workflow for the React frontend.

## Modular Architecture

The core engine has been refactored into focused modules for better maintainability:

```
app/core/
├── __init__.py      # Public API: verify_claims, FinalAssessment
├── MetaCheck.py     # Facade (backward compatible re-exports)
├── models.py        # 16 Pydantic models (Claim, Evidence, FinalAssessment, etc.)
├── constants.py     # VERDICT_CRITERIA, METACOGNITIVE_INSTRUCTIONS, MODEL_NAME
├── clients.py       # GoogleFactCheckClient, WikipediaClient + singleton instances
├── analysis.py      # MetacognitiveTracker
├── domain.py        # load_domain_config(), classify_web_source(), domain_classification_tool
├── tools.py         # wikipedia_search_tool, google_fact_check_tool
├── agents.py        # Agent definitions (claim_extractor, orchestrator)
├── workflow.py      # Main verify_claims() async function
└── settings.py      # Environment configuration (AppSettings)
```

## Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/health` | GET | Readiness check |
| `/api/config/domain-categories` | GET | Domain credibility taxonomy (from `app/config/config.json`) |
| `/api/extract` | POST | Extract claims from text (no verification), returns claims with worthiness scores |
| `/api/verify` | POST | Fact-check text or selected claims, returns `FinalAssessment` |
| `/api/compare` | POST | Compare student claims with AI results (paired as sent in `pairs`), returns summary, strengths, per-claim and unmatched-claim feedback, and next steps (single LLM call) |
| `/api/settings/tool` | GET | Get current tool settings (verification scope, performance controls) |
| `/api/settings/tool` | PUT | Update tool settings with automatic backend reload |
| `/api/settings/reload` | POST | Manually reload backend modules after settings change |

**POST /api/extract** body:
```json
{
  "text": "string (required, max 2,000 chars)",
  "mode": "basic | comprehensive (optional, default: basic)"
}
```

**Response:**
```json
{
  "claims": [{"text": "...", "worthiness_score": 0.85}],
  "total_extracted": 5,
  "max_verifiable": 5,
  "mode": "basic"
}
```

**POST /api/verify** body:
```json
{
  "text": "string (required, max 2,000 chars)",
  "mode": "basic | comprehensive (optional, default: basic)",
  "selected_claim_indices": "array of integers (optional, 0-indexed)"
}
```

**Claim Count Limits:**
- Basic mode: Maximum 5 claims can be verified (configurable via settings)
- Comprehensive mode: Maximum 3 claims can be verified (configurable via settings)

## Configurable Settings

Settings are stored in `app/config/settings.json` and can be modified via the Settings UI (frontend) or directly edited.

**Verification Scope (per mode):**
- `max_claims_to_verify_per_run`: Maximum claims per verification request
- `max_claims_to_extract`: Maximum claims to extract from text
- `max_web_sources`: Maximum Tavily web search results per claim (1-10)
- `max_wikipedia_sources`: Maximum Wikipedia results per claim (1-10)
- `max_fact_check_sources`: Maximum Google Fact Check results per claim (1-10)
- `wikipedia_enabled`: Search the Wikipedia API (default true). When false, Wikipedia is not
  searched and its search status is `disabled` (not a failure); Wikipedia pages found by the
  web search are still used, with the same 0.80 score

**Wikipedia page choice:** extraction also returns, for each claim, `wikipedia_query`: the title
of the Wikipedia article most likely to cover its subject (`/api/extract` returns it, and
`/api/verify` accepts it as `wikipedia_queries`, a map from claim text to title). Wikipedia is
searched for that title and for the claim's key words. The suggested article (an exact title
match, or Wikipedia's top result for the title, which follows redirects) comes first; any other
page is kept only if its title and short description share at least two different words with the
claim. Pages that are not about the claim are dropped even if fewer than the limit remain.

**Web result copies:** Tavily is asked for twice `max_web_sources` (at most 20). A result whose
excerpt is the same text as an earlier one, ignoring case, punctuation and markup but not the sign or
comparison in front of a number ("+25%" is not "-25%"), or a shorter cut of it (the same article on another site), is dropped, and the next result takes its place; the fuller
copy is kept. A version that starts the same way but goes on differently (a correction or an update)
is kept. A result with no text besides its title, or with raw data (JSON) as its text, is dropped
the same way; text that starts with a markdown link or a citation mark ("[1]") is kept. No model
call is involved.

**Title of the text:** when the text starts with a short title line (at most 12 words, not ending
like a sentence), the title is given to the model with each claim. A claim that shares no word
with the title ("Some trials have reported reductions in burnout" under "Four-day working week")
is searched on the web and in fact checks as "title: claim". Wikimedia refuses requests whose User-Agent has no URL or contact address; set
`WIKIPEDIA_USER_AGENT` to name your own contact.

**Web search query:** in its existing evidence-tool call, the verifier supplies a separate
`web_query` aimed at evidence testing the assertion. The query is neutral and preserves the
claim's entities and scope; universal assertions are searched for evidence of their generality
and possible exceptions. It replaces the existing Tavily query, without adding a model call or
search request. An empty query falls back to the original claim. Wikipedia and fact checks use
the original claim from the run context, and the verdict always assesses that original claim.
Credible research explicitly establishing exceptions can refute a universal assertion without
naming an individual example; findings must still match the asserted property and setting.
- `low_priority_max`: Lower-priority cutoff (0.0-1.0, default 0.5). Claims whose worthiness score is at or below it are listed as lower priority and not pre-selected for verification

**Performance/Cost Controls:**
- `model_choice`: AI model (gpt-6-luna (default), gpt-6.1-terra, gpt-6.2-sol)
- `reasoning_level`: low, medium (default) or high; applies to all gpt-6 models
- `per_claim_timeout_seconds`: Timeout for each claim verification
- `tavily_search_depth`: Tavily API mode ("basic" or "advanced")

**Module Reload System:**
When settings are saved via `/api/settings/tool` PUT endpoint, the backend automatically reloads affected modules:
- `app.core.tool_settings` → `app.core.settings` → `app.core.constants` → `app.core.tools` → `app.core.agents` → `app.core.workflow` → services

This enables runtime configuration changes without server restart.

## Setup

1. `cd backend`

2. Create `.env` (see `.env.example`):
   - `OPENAI_API_KEY` (required)
   - `GOOGLE_FACT_CHECK_API_KEY` (optional - enables fact-check database queries)
   - `WIKIPEDIA_ACCESS_TOKEN` (optional - Wikipedia works without auth)

3. Create venv & install deps:
   ```bash
   python -m venv .venv && .\.venv\Scripts\activate  # Windows
   # source .venv/bin/activate  # macOS/Linux
   pip install -r requirements.txt
   ```

4. Run server:
   ```bash
   uvicorn main:app --reload --host 0.0.0.0 --port 8000
   ```

## Usage

### Import Options

```python
# New minimal API (recommended)
from app.core import verify_claims, FinalAssessment

# Backward compatible import (all exports)
from app.core.MetaCheck import verify_claims, FinalAssessment

# Direct module imports (for advanced use)
from app.core.models import Claim, Evidence, VerificationResult
from app.core.clients import GoogleFactCheckClient, WikipediaClient
from app.core.analysis import MetacognitiveTracker
from app.core.domain import classify_web_source, load_domain_config
from app.core.agents import claim_extractor, orchestrator
```

### Run Verification

```python
import asyncio
from app.core import verify_claims

async def main():
    result = await verify_claims(
        "Donald Trump increased military recruitment in 2025.",
        mode="comprehensive"  # or "basic"
    )
    print(f"Claims: {result.total_claims}")
    for claim_result in result.claim_results:
        print(f"  {claim_result.verdict}: {claim_result.claim}")

asyncio.run(main())
```

## Agentic Workflow (Detailed)

### Step 1: Claim Extraction

```
INPUT TEXT → claim_extractor agent → ClaimList
```

**Agent:** `claim_extractor` (defined in `agents.py`)
**Instructions:** `EXTRACTION_INSTRUCTIONS` in `constants.py`

**Process:**
1. Receives raw input text
2. Identifies verifiable, falsifiable claims
3. Skips opinions, recommendations, unattributed forecasts, general possibilities, definitions, pure arithmetic and logical tautologies. Well-known facts about the real world are still extracted, with a low verification priority. Two kinds of forecast are extracted, with a high priority: a forecast presented as following from a fact or source in the text ("This means that…"), and a forecast stated without exception ("every", "all", "never", "eliminate")
4. **Splits compound claims** (e.g., "Tower is 330m tall and attracts 7M visitors" → 2 claims)
5. Returns `ClaimList` with extracted claims. `/api/extract` also returns `skipped`: the sentences no claim came from, worked out in code from each claim's `source_sentence` (`unchecked_sentences` in `metacheck_service.py`), not by the model. A sentence counts as covered when most of its words, and all its numbers and names, appear in a claim's source sentence, and both are negated or neither, so a parallel sentence about another country or figure, or with the opposite polarity, is still listed. Asking the model to report its skips made it skip hedged claims more often. The claim list in the app shows them, collapsed, as "Not extracted as claims"; they are never pre-selected, but the user can tick any of them to verify it as written

### Step 2: Parallel Orchestrator Per Claim

```
For each claim (max 5 parallel):
  orchestrator agent
    ├── Calls WebSearchTool (OpenAI hosted)
    ├── Calls domain_classification_tool (for each web result URL)
    ├── Calls wikipedia_search_tool
    ├── Calls google_fact_check_tool
    └── Synthesizes ALL evidence → VerificationResult
```

**Agent:** `orchestrator` (defined in `agents.py`)
**Instructions:** `VERDICT_CRITERIA` + `METACOGNITIVE_INSTRUCTIONS` in `constants.py`
**File:** `workflow.py:214-293` (`analyze_claim()` function)

**Evidence Gathering:**

| Tool | Purpose | Credibility |
|------|---------|-------------|
| `WebSearchTool()` | Real-time web search via OpenAI | Varies by domain (0.50-0.85) |
| `domain_classification_tool` | Classifies URL credibility by domain | Returns category + score |
| `wikipedia_search_tool` | Wikipedia API search + summaries | Fixed 0.8 |
| `google_fact_check_tool` | Professional fact-checker verdicts | Fixed 0.95 |

**Verdict Synthesis:**

The model judges each retrieved source by ID (does it apply to the claim, and
which side does it take). Links, snippets and credibility scores always come
from the evidence record, never from the model. The verdict is set in
`app/core/verdict.py` by one of three methods, chosen with
`performance_cost_controls.verdict_method` (Settings page → "Verdict method"):

`build_verification_agent` gives the same `metacognitive_orchestrator` both the
source-assessment policy and the selected verdict policy in its agent instructions.
The user message contains only the claim and never has to override conflicting
agent instructions. Guided mode uses `VerdictAssessment`, whose verdict, confidence
and explanation are required and non-null. The same agent assigns source stances;
search clients/domain classification code provide source types and reputation scores.
Numerical contradictions can refute a quantitative assertion; missing evidence for
a causal assertion must not be confused with a contradictory finding.

**`model_guided` (default): evidence-guided AI verdict.** The model weighs the retrieved
evidence in the existing assessment call. Reputation scores and the number of
sources are guidance, not eligibility gates. A directly relevant technical
source need not be discarded because its host was unlisted. Literal repetition
of a claim is unnecessary: direct logical consequences and counterexamples
count, while correlation and untested hypotheses do not establish causation.
Code requires retrieved, applicable, matching-stance citations with verified
quoted passages. Opposing evidence must be explicitly considered; copies of a
work do not create independent corroboration or disagreement. These checks
establish provenance and internal consistency, not semantic truth. Confidence
is the model's evidence-quality estimate, not a calibrated probability. Source
counts and weights describe applicable evidence and do not vote on the verdict.
The model separately records each source's stance and `evidence_quality` /
`evidence_quality_reasoning`. These judgments explain authority, methods and
limitations without changing the configured reputation score. A low score is
not a veto, and a high score does not prove a particular excerpt is adequate.
Fact-check polarity is interpreted against the reviewed statement, including
negation; the raw publisher rating cannot automatically override that assessment.
Citation checks establish provenance and consistency, not factual correctness.

**`model_checked` (legacy): AI verdict with a credibility threshold.** In the same call,
the model also returns `proposed_verdict`, `cited_source_ids`, optional
`superseded_sources` and a short `verdict_reasoning`. `check_model_verdict`
accepts the proposal only if all of these hold:

- every cited source was retrieved, and every quote it relies on appears in that source;
- SUPPORTED/REFUTED: at least one cited credible source (≥0.70) that applies to
  the claim takes that side and has a quote found in its own text, no cited
  source takes the other side, and no credible applicable source takes the
  other side unless the model marked it as superseded. A superseded source must
  be corrected by a cited credible source on the verdict's side, from a separate
  work, whose quote reports the withdrawal, error or failed replication; the
  justification names every source set aside this way;
- CONFLICTING_EVIDENCE: cited credible sources on both sides, from separate
  works, with a verified quote on each side.

An INSUFFICIENT_INFORMATION proposal must account for sources the model itself
judged applicable and side-taking. It lists these in `insufficiency_source_ids`
and explains the missing evidence in `insufficiency_reason`. This flags an
abstention that overlooks its own source judgments without automatically forcing
a definite verdict. Genuine evidentiary limitations can still justify abstention.

Verification is **single-pass**: the agent calls the existing evidence tool once
and then returns its final assessment. There are no follow-up searches, repair
agents or second assessments. The SDK run is limited to the evidence-tool turn
and the final answer; repeated evidence-tool requests cannot trigger additional
provider searches. Old extra-pass settings are ignored when loading older files
and are no longer exposed in the API or settings form.

The verdict policy favors SUPPORTED/REFUTED when usable, relevant evidence
clearly establishes a direction. Limited but usable evidence should lower
confidence and appear in the explanation. INSUFFICIENT_INFORMATION requires a
concrete inability to decide, such as no relevant information, ambiguous evidence,
a missing decisive part of the assertion, or only unreliable assertions. Scarcity,
secondary reporting or a low host score alone are not reasons to abstain.
Substantive unresolved disagreement remains CONFLICTING_EVIDENCE. Source quality
and scope still matter: uncertainty does not authorize a guess from background
knowledge or turn an unsupported assertion into a verified fact.

For guided mode, a proposal that fails citation/integrity validation (an unknown
source ID, a quote not found in its source, a citation that does not apply or
takes the other side) becomes INSUFFICIENT_INFORMATION with confidence 0 and a
validation explanation, without a retry. Softer inconsistencies keep the model's
verdict: its confidence is multiplied by 0.75 for each kind found, and each is
listed in `verdict_notes` and appended to the justification. They are: an
applicable source the model labelled as taking the other side that is not in
`opposing_sources_considered`; an INSUFFICIENT_INFORMATION verdict without a
reason or without listing the side-taking sources; and a SUPPORTED/REFUTED
verdict whose decisive sources are all rated `unknown` or `unreliable`. No source-count rule substitutes a factual verdict. Legacy
`model_checked` retains its strict fallback for reproducibility. Invalid extra
quotations are filtered; only citations with verified passages are presented as decisive. An unmatched
additional quotation is filtered without rejecting a verdict that retains
verified backing (on both sides for CONFLICTING_EVIDENCE). Unknown source IDs
and incompatible source stances still fail validation.

`verdict_check` is `"accepted"` or a failed check's key, and is `None` for legacy
rule mode. Exports also record `verdict_method`, `proposed_verdict` and
`verification_seconds`; `decisive_source_ids` identifies the retained citations.
`source_quality` gives the model's evidence-quality rating and reason for each
applicable source by `source_id`, in both modes; comprehensive source
assessments also expose them. Supporting/refuting weights are informational in guided
mode and cannot settle a disagreement. Basic and comprehensive modes share the
same verdict policy; their source limits and presentation can differ.

**`rule` (legacy): code only.** The model is not asked for a verdict. Only applicable
sources with credibility ≥0.70 and a supports/refutes stance count:

| Verdict | Rule |
|---------|------|
| `SUPPORTED` / `REFUTED` | Two independent credible sources (separate works) on that side, or one fact-check, and none on the other side |
| `CONFLICTING_EVIDENCE` | Credible sources on both sides |
| `INSUFFICIENT_INFORMATION` | Anything else |

Measure a method with `python -m evals.verdicts score <fixture> --method rule|model_checked|model_guided`.
Replay uses only saved initial sources and never performs new searches. It
records one model run per claim, elapsed verification time (`seconds`), model-run
time (`model_seconds`), tokens and the final public result. Batches respect the
mode's claim limit so queue time does not distort per-claim timing.

For universal-claim regressions, run:
`python -m evals.verdicts score evals/fixtures/verdict-universal-claims.json --method model_guided --mode basic --repeats 3`.
This set separates saved detection-tip excerpts from a research finding, and includes a food
counterexample, a true universal assertion, a different-setting control, a causal claim and
unreliable evidence. Controlled primary-source excerpts are identified in the fixture notes;
they are not captured search results. The tips-only control requires abstention when no
exception is established; the research finding must be recognized as contrary evidence.

**Concurrency Model:**
```python
semaphore = asyncio.Semaphore(5)  # Max 5 claims running concurrently
# Configurable via METACHECK_MAX_CONCURRENCY env var

async def analyze_claim(claim_text):
    async with semaphore:
        # Run orchestrator (tools called sequentially by agent)
        agent_result = await Runner.run(orchestrator, ...)
        return VerificationResult

# All claims in parallel (or selected subset via selected_claim_indices)
claim_tasks = [analyze_claim(claim.text) for claim in claims]
results = await asyncio.gather(*claim_tasks)
```

**Two-Step Workflow Support:**

MetaCheck supports two modes of operation:

1. **Direct verification** (legacy): Submit text, all extracted claims are automatically verified
2. **Two-step workflow** (recommended):
   - Step 1: Call `/api/extract` to get claims with worthiness scores
   - Step 2: User selects claims, call `/api/verify` with `selected_claim_indices` parameter
   - Benefits: User control, cost savings, handles large texts gracefully

### Step 3: Result Aggregation

```
Collect all VerificationResults
  ├── Aggregate search statuses (success/error/no_results/no_api_key)
  ├── Calculate overall confidence (average across claims)
  └── Build FinalAssessment
```

**Output:** `FinalAssessment` with:
- `claim_results`: List of `VerificationResult` objects
- `search_status`: Aggregated `SearchStatusSummary`
- `overall_credibility`: Average confidence score
- `mode`: "basic" or "comprehensive"

## Module Descriptions

| Module | Purpose |
|--------|---------|
| `models.py` | All Pydantic data models (Claim, Evidence, FinalAssessment, MetacognitiveDetail, SearchStatus, etc.) |
| `constants.py` | Verdict criteria rules, metacognitive instructions, extraction instructions (including compound claim splitting), MODEL_NAME, text/claim limits (MAX_TEXT_LENGTH=2000, MAX_CLAIMS_BASIC=5, MAX_CLAIMS_COMPREHENSIVE=5) |
| `clients.py` | API clients for Google Fact Check and Wikipedia with singleton instances (lazy API key loading) |
| `analysis.py` | MetacognitiveTracker (reasoning steps, contradiction detection) |
| `domain.py` | Config-driven domain credibility classification (0.50-0.85 score range) |
| `tools.py` | Function tools for agents: `wikipedia_search_tool`, `google_fact_check_tool` (with status tracking) |
| `agents.py` | Agent definitions: `claim_extractor`, `orchestrator` (with ALL tools) |
| `services/comparison_service.py` | Comparison analysis via direct LLM call (concise feedback: summary + improvements) |
| `workflow.py` | Main `verify_claims()` async function with parallel orchestrators, search status tracking, and claim filtering support |

## Search Status Tracking

Every verification includes detailed status tracking for evidence gathering operations:

**Tracked Searches:**
- Wikipedia API (`wikipedia_search_tool`)
- Google Fact Check API (`google_fact_check_tool`)
- Web Search (via OpenAI agents library)

**Status Types:**
- `success` - Search completed successfully with results
- `no_results` - Search worked but found no relevant evidence
- `error` - Search failed due to API error or exception
- `no_api_key` - API key not configured (Google Fact Check only)

**Implementation:**
- `tools.py`: Evidence tools return the search statuses inside their `EvidenceBundle`
- `workflow.py`: Reads each claim's statuses from its own orchestrator run, then aggregates them into `SearchStatusSummary`
- `models.py`: `SearchStatus` and `SearchStatusSummary` models
- `clients.py`: Each client returns `(evidence_list, status)` tuple

**API Response:**
```json
{
  "input_text": "...",
  "claim_results": [...],
  "search_status": {
    "web_search": {"tool": "web_search", "status": "success", "results_count": 3},
    "wikipedia": {"tool": "wikipedia", "status": "success", "results_count": 2},
    "google_fact_check": {"tool": "google_fact_check", "status": "no_api_key", "results_count": 0}
  }
}
```

This helps distinguish between "no evidence found" (legitimate outcome) vs "search failed" (configuration/API issue).

## Testing

```bash
# Run all tests
pytest tests/ -v

# Test imports
python -c "from app.core import verify_claims, FinalAssessment; print('OK')"
```

## Notes

- Domain config lives at `app/config/config.json`; `METACHECK_CONFIG_PATH` env var can override
- Frontend uses `VITE_API_URL` (defaults to `http://localhost:8000`)
- Requests can take 30-120s; frontend timeout is 120s
- Basic mode: concise output; Comprehensive mode: full metacognitive detail

