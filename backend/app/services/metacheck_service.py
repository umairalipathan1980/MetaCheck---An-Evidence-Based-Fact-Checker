import os
import re
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from agents import Runner

# Load backend .env before importing MetaCheck (required for API keys)
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=ENV_PATH)

# Set config path for MetaCheck domain classification (app/config/config.json)
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "config.json"
os.environ.setdefault("METACHECK_CONFIG_PATH", str(CONFIG_PATH))

try:
    from app.core.MetaCheck import FinalAssessment, verify_claims, ClaimList  # type: ignore
    from app.core.agents import claim_extractor
    from app.core.tool_settings import DEFAULT_LOW_PRIORITY_MAX, load_tool_settings
    from app.core.workflow import text_title
    from app.core.clients import _QUERY_STOPWORDS

    # Ensure forward references are resolved for FastAPI schema generation
    FinalAssessment.model_rebuild()
except Exception as exc:  # pragma: no cover - import-time failure surfaced to API
    raise ImportError(f"Failed to import MetaCheck core: {exc}") from exc


# Default lower-priority cutoff; the value in use comes from each mode's settings.
LOW_PRIORITY_MAX = DEFAULT_LOW_PRIORITY_MAX


def priority_selection(scores: list[float], limit: int, min_score: Optional[float] = None) -> list[int]:
    """Indices of the `limit` highest-priority claims, returned in text order.
    Equal scores keep text order. With `min_score`, only claims scoring above it
    qualify. The frontend pre-selects claims the same way."""
    eligible = [i for i in range(len(scores)) if min_score is None or scores[i] > min_score]
    ranked = sorted(eligible, key=lambda i: (-scores[i], i))
    return sorted(ranked[:limit])


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
COVERED_SHARE = 0.75  # share of a sentence's words found in a claim's source sentence


_NOT = re.compile(r"n['’]t\b", re.IGNORECASE)  # "didn't" -> "did not"
_NEGATIONS = frozenset({"not", "no", "never", "none", "nor", "neither", "cannot", "without"})


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _NOT.sub(" not", text or "").casefold())


def _key_words(sentence: str) -> set[str]:
    """Words whose difference makes it another statement: numbers and names
    ("Norway joined in 1995" is not "Finland joined in 1995")."""
    keys = set()
    for word in re.findall(r"\w+", sentence):
        low = word.casefold()
        if any(ch.isdigit() for ch in word) or (len(word) > 1 and word[0].isupper() and low not in _QUERY_STOPWORDS):
            keys.add(low)
    return keys


def _negated(text: str) -> bool:
    """Whether the text is negated; "never" and "did not" count alike, so a reworded
    claim keeps its sentence's polarity."""
    return bool(_NEGATIONS.intersection(_words(text)))


def unchecked_sentences(text: str, claims: list) -> list[str]:
    """Sentences of the text that no claim came from (forecasts, opinions, ...), in text order.

    Decided in code from each claim's source_sentence, not by the model. A sentence
    counts as covered when its words appear, almost all, in a claim's source sentence
    (or in the claim itself), so small copying differences and splits at
    abbreviations do not list a sentence that was extracted. Its numbers and names must
    all be in that source sentence too, and both must be negated or neither, so a
    parallel sentence about another country, year or figure, or with the opposite
    polarity, is still listed. A line break
    also ends a sentence, and the text's title line is not a statement, so it is not listed.
    """
    sources = []
    for c in claims:
        source_sentence = getattr(c, "source_sentence", "") or ""
        # Polarity from the sentence the claim came from, or the claim when it has none
        sources.append((set(_words(source_sentence)) | set(_words(c.text)), _negated(source_sentence or c.text)))
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if lines and lines[0] == text_title(text):
        lines = lines[1:]
    unchecked = []
    for sentence in (s for line in lines for s in _SENTENCE_END.split(line)):
        words = _words(sentence)
        if not words:
            continue
        keys, negated = _key_words(sentence), _negated(sentence)
        if not any(sum(w in source for w in words) >= COVERED_SHARE * len(words) and keys <= source
                   and negated == source_negated for source, source_negated in sources):
            unchecked.append(sentence.strip())
    return unchecked


async def run_claim_extraction(text: str, mode: str = "basic") -> ClaimList:
    """
    Extract claims from text without verifying them.

    Args:
        text: Input text containing one or more claims.
        mode: "basic" or "comprehensive" (affects max claim limit).

    Returns:
        ClaimList containing extracted claims with worthiness scores.
    """
    # Run claim extraction
    extracted = await Runner.run(claim_extractor, text)
    claim_list = extracted.final_output if extracted else None

    if not claim_list or not claim_list.claims:
        return ClaimList(claims=[], extraction_method="AI claim extractor")

    file_settings = load_tool_settings()
    mode_settings = file_settings.get("verification_scope", {}).get(mode, {})
    max_extract = int(mode_settings.get("max_claims_to_extract", 10))
    # Over the limit: keep the highest-priority claims, still in text order.
    keep = priority_selection([c.worthiness_score for c in claim_list.claims], max_extract)
    claim_list.claims = [claim_list.claims[i] for i in keep]
    return claim_list


async def run_verification(
    text: str,
    mode: str = "basic",
    selected_claim_indices: Optional[list[int]] = None,
    selected_claim_texts: Optional[list[str]] = None,
    wikipedia_queries: Optional[dict[str, str]] = None,
) -> FinalAssessment:
    """
    Run the MetaCheck verification workflow.

    Args:
        text: Input text containing one or more claims.
        mode: "basic" for concise output or "comprehensive" for full metacognitive detail.
        selected_claim_indices: Optional list of 0-indexed claim indices to verify.
        selected_claim_texts: Optional pre-extracted selected claim texts for direct verification.
        wikipedia_queries: Optional Wikipedia article title for each claim text (from extraction).

    Returns:
        FinalAssessment containing claim results and metacognitive detail.
    """
    return await verify_claims(
        text,
        mode=mode,
        selected_claim_indices=selected_claim_indices,
        selected_claim_texts=selected_claim_texts,
        wikipedia_queries=wikipedia_queries,
    )
