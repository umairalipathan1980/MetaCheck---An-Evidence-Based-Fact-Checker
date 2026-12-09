"""Comparison of a student's assessment with the AI's: claim pairing and feedback."""

import asyncio

from fastapi.testclient import TestClient

from app.api import routes
from app.core.models import ClaimFeedback, ComparisonAnalysis
from app.services import comparison_service as cs
from main import app

STUDIES = "Experimental studies have investigated the effects of AI-assisted learning on academic performance."
TWENTY = "Students who regularly use generative AI achieve at least 20% higher academic results than students who do not use AI."
DEPENDS = "The effectiveness of AI-assisted learning may depend on how students interact with AI."


def _student(claim, verdict, confidence=0.8):
    return {"claim": claim, "verdict": verdict, "confidence": confidence, "sourcesCount": 2, "timeSpent": 5,
            "reasoning": f"My reasoning on: {claim}", "keySources": ["Bastani et al. 2025"], "timestamp": "t"}


def _ai(claim, verdict, confidence=0.7):
    return {"claim": claim, "verdict": verdict, "confidence": confidence,
            "justification": f"AI justification on: {claim}", "key_sources": ["VoxDev [https://voxdev.org/x]"]}


STUDENT = [_student(STUDIES, "SUPPORTED", 0.9), _student(TWENTY, "REFUTED", 0.75), _student(DEPENDS, "SUPPORTED", 0.85)]
AI = {"claim_results": [_ai(TWENTY, "REFUTED", 0.72), _ai(DEPENDS, "INSUFFICIENT_INFORMATION", 0.6)]}


def test_invalid_and_repeated_pairs_are_dropped():
    pairs = [{"student": 1, "ai": 0}, {"student": 1, "ai": 1}, {"student": 2, "ai": 0},
             {"student": 5, "ai": 1}, {"student": 2, "ai": 1}]
    assert cs.valid_pairs(pairs, 3, 2) == [(1, 0), (2, 1)]


def test_without_pairs_only_identical_claims_are_paired():
    assert cs.valid_pairs(None, 3, 2, STUDENT, AI["claim_results"]) == [(1, 0), (2, 1)]


def test_prompt_puts_each_pair_together_with_the_counts():
    _, user = cs.build_prompt(STUDENT, AI, [(1, 0), (2, 1)])
    assert "Verdict agreement: 1 of 2 compared claims" in user
    assert "Pair: student claim 2 / AI claim 1" in user
    assert "Pair: student claim 3 / AI claim 2" in user
    # The unpaired student claim is listed separately, with its reasoning
    unpaired = user.split("ONLY IN THE STUDENT'S ASSESSMENT")[1]
    assert STUDIES in unpaired and "My reasoning on: Experimental" in unpaired
    assert "ONLY IN THE AI ANALYSIS" not in user


def test_feedback_on_pairs_that_were_not_compared_is_dropped():
    analysis = ComparisonAnalysis(
        overall_summary="s", strengths=[], unmatched_feedback=[], areas_for_improvement=[],
        claim_feedback=[ClaimFeedback(student_claim=2, ai_claim=1, feedback="kept"),
                        ClaimFeedback(student_claim=1, ai_claim=1, feedback="not a pair")],
    )
    kept = cs.keep_compared(analysis, [(1, 0), (2, 1)])
    assert [f.feedback for f in kept.claim_feedback] == ["kept"]


def test_missing_api_key_gives_a_readable_analysis(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = asyncio.run(cs.run_comparison_analysis(STUDENT, AI, None))
    assert "API key" in result.overall_summary
    assert result.claim_feedback == []


def test_compare_route_passes_the_pairs(monkeypatch):
    seen = {}

    async def fake_run(student_claims, ai_result, pairs):
        seen["pairs"] = pairs
        return cs.fallback_analysis("ok")

    monkeypatch.setattr(routes, "run_comparison_analysis", fake_run)
    body = {
        "student_claims": STUDENT,
        "ai_result": {"input_text": "t", "total_claims": 2, "overall_credibility": "x",
                      "claim_results": AI["claim_results"]},
        "pairs": [{"student": 1, "ai": 0}],
    }
    resp = TestClient(app).post("/api/compare", json=body)
    assert resp.status_code == 200
    assert [p.model_dump() for p in seen["pairs"]] == [{"student": 1, "ai": 0}]
    assert set(resp.json()) == {"overall_summary", "strengths", "claim_feedback",
                                "unmatched_feedback", "areas_for_improvement"}
