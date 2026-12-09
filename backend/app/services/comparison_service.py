"""
Comparison Analysis Service

Feedback on a student's assessment compared with the AI's. Claims are paired
in the app by wording (claimMatching.js), so the feedback, the agreement
figures and the side-by-side view all use the same pairs.
"""

import json
import os
from typing import Optional

from openai import AsyncOpenAI

from app.core.constants import MODEL_NAME, REASONING_EFFORT
from app.core.models import ComparisonAnalysis

# Key sources sent per AI claim; the justification already names the decisive ones
AI_SOURCES_SHOWN = 6

SYSTEM_PROMPT = """You give feedback to a student who fact-checked claims before an AI fact-checker checked them. Help the student improve their own fact-checking; do not just restate the AI's results.

Fill these fields:
- overall_summary: 2-3 sentences. State the verdict agreement using the figures given, then the most important pattern in the student's work.
- strengths: up to 3 specific things the student did well, naming claim numbers. Empty if none stand out.
- claim_feedback: one entry for every compared pair, using its claim numbers. In 2-3 sentences: whether the student's reasoning supports their verdict for the right reason; evidence the AI used that the student missed, or evidence the student found that the AI did not, naming the source; and whether the student's confidence fits the evidence they cite. When the verdicts differ, say which side the cited evidence favours. The AI can be wrong, so do not assume it is right.
- unmatched_feedback: one short note for each claim only one side checked. For a student claim, say whether the verdict and reasoning are sound on their own terms. For an AI claim, say briefly whether it was worth checking.
- areas_for_improvement: up to 3 concrete next steps, each tied to a claim number. Empty if the work was strong.

Base every statement on the data given. Do not invent sources or findings. Address the student as "you". Be direct and encouraging."""


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _norm(text) -> str:
    return " ".join(str(text or "").casefold().split())


def _ai_claims(ai_result) -> list:
    return list(_get(ai_result, "claim_results", []) or [])


def valid_pairs(pairs, n_student: int, n_ai: int, student_claims=None, ai_claims=None) -> list[tuple[int, int]]:
    """In-range, one-to-one (student, ai) index pairs in the order given. Without
    pairs from the app, claims with identical wording are paired."""
    if pairs is None:
        ai_by_text = {}
        for j, c in enumerate(ai_claims or []):
            ai_by_text.setdefault(_norm(_get(c, "claim")), j)
        pairs = [{"student": i, "ai": ai_by_text[_norm(_get(c, "claim"))]}
                 for i, c in enumerate(student_claims or []) if _norm(_get(c, "claim")) in ai_by_text]
    kept, used_s, used_a = [], set(), set()
    for p in pairs:
        s, a = _get(p, "student"), _get(p, "ai")
        if not (isinstance(s, int) and isinstance(a, int)) or not (0 <= s < n_student and 0 <= a < n_ai):
            continue
        if s in used_s or a in used_a:
            continue
        used_s.add(s)
        used_a.add(a)
        kept.append((s, a))
    return kept


def _student_view(claim) -> dict:
    return {
        "claim": _get(claim, "claim"),
        "verdict": _get(claim, "verdict"),
        "confidence": _get(claim, "confidence"),
        "reasoning": _get(claim, "reasoning"),
        "sources": _get(claim, "keySources", []) or [],
        "sources_checked": _get(claim, "sourcesCount"),
        "minutes_spent": _get(claim, "timeSpent"),
    }


def _ai_view(claim) -> dict:
    view = {
        "claim": _get(claim, "claim"),
        "verdict": _get(claim, "verdict"),
        "confidence": _get(claim, "confidence"),
        "justification": _get(claim, "justification"),
        "sources": (_get(claim, "key_sources", []) or [])[:AI_SOURCES_SHOWN],
    }
    notes = _get(claim, "verdict_notes", []) or []
    if notes:
        view["notes"] = notes
    return view


def build_prompt(student_claims: list, ai_result, pairs: list[tuple[int, int]]) -> tuple[str, str]:
    """System and user prompts; claims are numbered from 1 as on the Compare page."""
    ai_claims = _ai_claims(ai_result)
    agreements = sum(_get(student_claims[s], "verdict") == _get(ai_claims[a], "verdict") for s, a in pairs)
    paired_s = {s for s, _ in pairs}
    paired_a = {a for _, a in pairs}

    sections = [f"The student assessed {len(student_claims)} claims; the AI verified {len(ai_claims)}. "
                f"Verdict agreement: {agreements} of {len(pairs)} compared claims."]
    if pairs:
        blocks = [f"Pair: student claim {s + 1} / AI claim {a + 1}\n"
                  f"Student: {json.dumps(_student_view(student_claims[s]), ensure_ascii=False)}\n"
                  f"AI: {json.dumps(_ai_view(ai_claims[a]), ensure_ascii=False)}" for s, a in pairs]
        sections.append("COMPARED CLAIMS\n" + "\n\n".join(blocks))
    only_student = [f"Student claim {i + 1}: {json.dumps(_student_view(c), ensure_ascii=False)}"
                    for i, c in enumerate(student_claims) if i not in paired_s]
    if only_student:
        sections.append("ONLY IN THE STUDENT'S ASSESSMENT\n" + "\n".join(only_student))
    only_ai = [f"AI claim {j + 1}: {json.dumps(_ai_view(c), ensure_ascii=False)}"
               for j, c in enumerate(ai_claims) if j not in paired_a]
    if only_ai:
        sections.append("ONLY IN THE AI ANALYSIS\n" + "\n".join(only_ai))
    return SYSTEM_PROMPT, "\n\n".join(sections)


def keep_compared(analysis: ComparisonAnalysis, pairs: list[tuple[int, int]]) -> ComparisonAnalysis:
    """Drop claim feedback on pairs that were not compared."""
    numbered = {(s + 1, a + 1) for s, a in pairs}
    analysis.claim_feedback = [f for f in analysis.claim_feedback if (f.student_claim, f.ai_claim) in numbered]
    return analysis


def fallback_analysis(message: str, hint: str = "") -> ComparisonAnalysis:
    return ComparisonAnalysis(overall_summary=message, strengths=[], claim_feedback=[],
                              unmatched_feedback=[], areas_for_improvement=[hint] if hint else [])


async def run_comparison_analysis(student_claims: list, ai_result, pairs: Optional[list] = None) -> ComparisonAnalysis:
    """
    Feedback on the student's assessment compared with the AI result.

    Args:
        student_claims: The student's assessed claims
        ai_result: FinalAssessment from AI verification
        pairs: (student, ai) 0-based index pairs from the app; None pairs identical wording only
    """
    ai_claims = _ai_claims(ai_result)
    compared = valid_pairs(pairs, len(student_claims), len(ai_claims), student_claims, ai_claims)

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return fallback_analysis("Unable to generate comparison analysis: API key not configured.",
                                 "Please configure OPENAI_API_KEY environment variable.")

    system_prompt, user_prompt = build_prompt(student_claims, ai_result, compared)
    api_params = {
        "model": MODEL_NAME,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "response_format": ComparisonAnalysis,
    }
    # Reasoning models count reasoning tokens against the completion limit
    if MODEL_NAME.startswith(("gpt-5", "gpt-6")):
        api_params["max_completion_tokens"] = 6000
    else:
        api_params["max_tokens"] = 3000
        api_params["temperature"] = 0.3
    if REASONING_EFFORT:
        api_params["reasoning_effort"] = REASONING_EFFORT

    try:
        response = await AsyncOpenAI(api_key=api_key).beta.chat.completions.parse(**api_params)
        if response.choices and response.choices[0].message.parsed:
            return keep_compared(response.choices[0].message.parsed, compared)
        return fallback_analysis("Unable to parse comparison analysis response.", "Please try again.")
    except Exception as exc:
        return fallback_analysis(f"Unable to generate comparison analysis: {exc}", "Please try again later.")
