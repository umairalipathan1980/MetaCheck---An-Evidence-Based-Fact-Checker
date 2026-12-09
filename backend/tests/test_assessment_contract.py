"""The model judges sources by ID; the code builds everything users see.

The model's output schema carries no links, snippets, scores, verdict or
confidence. Public source objects come from the claim's evidence record.
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core import workflow  # noqa: E402
from app.core.evidence import (  # noqa: E402
    ClaimRunContext,
    attach_judgments,
    build_public_sources,
    missing_credible,
)
from app.core.models import ClaimAssessment, Evidence, SourceJudgment  # noqa: E402

FORBIDDEN = {"url", "snippet", "credibility_score", "verdict", "confidence"}


def ev(url, source_type="web_search", score=0.85, snippet="The wall is not visible from the Moon.", stance="neutral"):
    return Evidence(source_name=f"Name {url[-1]}", source_type=source_type, url=url,
                    snippet=snippet, credibility_score=score, stance=stance)


def judge(source_id, stance="refutes", applies=True, **extra):
    return SourceJudgment(source_id=source_id, stance=stance, applies_to_claim=applies, **extra)


def record(*items):
    ctx = ClaimRunContext(claim="claim")
    ctx.add_results([i for i in items if i.source_type == "web_search"],
                    [i for i in items if i.source_type == "wikipedia"],
                    [i for i in items if i.source_type == "fact_check"])
    return ctx


def property_names(schema):
    names = set()
    for node in [schema, *schema.get("$defs", {}).values()]:
        names |= set(node.get("properties", {}))
    return names


def test_model_schema_has_no_source_data():
    assert not property_names(ClaimAssessment.model_json_schema()) & FORBIDDEN

    sample = ClaimAssessment.model_validate({
        "judgments": [{"source_id": "S1", "stance": "refutes", "applies_to_claim": True,
                       "relevance_reasoning": "r", "stance_reasoning": "s", "key_quotes": ["q"]}],
        "search_strategy_summary": "one search",
        "ai_uncertainties": ["u"], "assumptions_made": ["a"], "potential_weaknesses": ["w"],
        "reasoning_steps": [{"action": "read sources", "reasoning": "all agree"}],
    })
    assert sample.judgments[0].source_id == "S1"


def test_public_objects_built_from_inventory():
    ctx = record(ev("https://www.nasa.gov/1"), ev("https://other.example.com/2", score=0.6))
    judged = attach_judgments(ctx.inventory, [
        judge("S1", relevance_reasoning="direct", stance_reasoning="says no", relevance_score=0.9),
        judge("S2", stance="supports", applies=False, reject_reason="about Mars, not the Moon"),
    ])
    evidence, assessed, rejected, unassessed = build_public_sources(ctx.inventory, judged, "comprehensive")

    assert [(e.url, e.stance, e.credibility_score, e.snippet) for e in evidence] == [
        ("https://www.nasa.gov/1", "refutes", 0.85, "The wall is not visible from the Moon."),
        ("https://other.example.com/2", "unclear", 0.6, "The wall is not visible from the Moon."),
    ]
    [a] = assessed
    assert (a.url, a.snippet, a.credibility_score, a.stance, a.stance_reasoning, a.source_id) == (
        "https://www.nasa.gov/1", "The wall is not visible from the Moon.", 0.85, "refutes", "says no", "S1")
    assert a.domain_classification.credibility_score == 0.85
    assert [(r.url, r.reason, r.source_id) for r in rejected] == [
        ("https://other.example.com/2", "about Mars, not the Moon", "S2")]
    assert unassessed == []


def test_unknown_and_repeated_ids():
    ctx = record(ev("https://www.nasa.gov/1"))
    judged = attach_judgments(ctx.inventory, [judge("S1"), judge("S1", stance="supports"), judge("S99")])

    assert set(judged) == {"S1"} and judged["S1"].stance == "refutes"


@pytest.mark.parametrize("model_stance,counted", [
    ("refutes", "refutes"),    # the model confirms the rating applies this way round
    ("neutral", "unclear"),    # non-committal: the rating is not transferred
    ("unclear", "unclear"),
    ("supports", "unclear"),   # opposite: the fact-check rated the opposite assertion
])
def test_fact_check_counts_only_when_model_agrees(model_stance, counted):
    ctx = record(ev("https://snopes.com/1", "fact_check", 0.95, stance="refutes"))
    judged = attach_judgments(ctx.inventory, [judge("S1", stance=model_stance)])
    evidence, *_ = build_public_sources(ctx.inventory, judged, "basic")

    assert judged["S1"].stance == counted and evidence[0].stance == counted


SMALLPOX = "WHO declared smallpox eradicated in 1980"
SMALLPOX_FACT_CHECK = ev("https://www.factcheck.example.org/smallpox", "fact_check", 0.95, stance="refutes",
                         snippet="Smallpox was never eradicated, vaccines did nothing.... Rating: False")
SMALLPOX_SUPPORT = [
    ev("https://www.who.int/1", snippet="In 1980 the World Health Assembly declared smallpox eradicated."),
    ev("https://en.wikipedia.org/wiki/Smallpox", "wikipedia", 0.8,
       snippet="Smallpox was an infectious disease; WHO certified its global eradication in 1980."),
]


@pytest.mark.parametrize("model_stance", ["neutral", "unclear", "supports"])
def test_smallpox_fact_check_of_opposite_assertion(run_with, model_stance):
    # The review rated "smallpox was never eradicated" False. That rating must not
    # count against "WHO declared smallpox eradicated in 1980".
    result, _ = run_with(
        [*SMALLPOX_SUPPORT, SMALLPOX_FACT_CHECK],
        [judge("S1", stance=model_stance), judge("S2", stance="supports"), judge("S3", stance="supports")],
        claim=SMALLPOX,
    )
    assert result.verdict == "SUPPORTED"
    assert result.metacognitive_detail is None or not result.metacognitive_detail.contradiction_detection.detected


def test_lone_opposite_fact_check_decides_nothing(run_with):
    result, _ = run_with([SMALLPOX_FACT_CHECK], [judge("S1", stance="neutral")], claim=SMALLPOX)
    assert result.verdict == "INSUFFICIENT_INFORMATION"


def test_assessor_told_to_check_reviewed_assertion():
    from app.core.agents import orchestrator

    text = " ".join(orchestrator.instructions.split())
    assert "the statement the fact-checker reviewed" in text
    assert "opposite" in text


def test_quotes_must_appear_in_snippet():
    ctx = record(ev("https://www.nasa.gov/1", snippet="It said “the wall is  not visible” today."))
    judged = attach_judgments(ctx.inventory, [
        judge("S1", key_quotes=['the wall is not visible"', "the wall glows at night"]),
    ])
    _, [assessed], _, _ = build_public_sources(ctx.inventory, judged, "comprehensive")

    assert assessed.key_quotes == ['the wall is not visible"']


def test_missing_credible_ignores_weak_sources():
    ctx = record(ev("https://www.nasa.gov/1"), ev("https://www.nasa.gov/2"), ev("https://blog.example.com/3", score=0.6))
    judged = attach_judgments(ctx.inventory, [judge("S1")])

    assert missing_credible(ctx.inventory, judged) == ["S2"]


# --- through verify_claims ---------------------------------------------------

@pytest.fixture
def run_with(monkeypatch):
    import copy
    settings = copy.deepcopy(workflow.load_tool_settings())
    settings["performance_cost_controls"]["verdict_method"] = "rule"
    monkeypatch.setattr(workflow, "load_tool_settings", lambda: settings)
    def run(inventory, judgments, mode="basic", claim="claim"):
        calls = []

        async def fake_run(agent, prompt, context=None, **_):
            calls.append(prompt)
            context.add_results(*[[e for e in inventory if e.source_type == t]
                                  for t in ("web_search", "wikipedia", "fact_check")])

            class Run:
                final_output = ClaimAssessment(judgments=judgments)

            return Run()

        monkeypatch.setattr(workflow.Runner, "run", fake_run)
        result = asyncio.run(workflow.verify_claims("x", mode=mode, selected_claim_texts=[claim]))
        return result.claim_results[0], calls

    return run


def test_skipped_credible_source_gives_incomplete(run_with):
    result, calls = run_with(
        [ev("https://www.nasa.gov/1", stance="neutral"), ev("https://www.esa.int/2")],
        [judge("S1", stance="supports")],
    )

    assert result.verdict == "INSUFFICIENT_INFORMATION"
    assert "not all" in result.justification.lower()
    assert len(calls) == 1


def test_skipped_weak_source_does_not_block(run_with):
    result, _ = run_with(
        [ev("https://www.nasa.gov/1"), ev("https://blog.example.com/2", score=0.6)],
        [judge("S1")],
    )

    weak = next(e for e in result.evidence_list if e.url.endswith("/2"))
    assert weak.stance == "unclear"
    assert "not all" not in result.justification.lower()


def test_fact_check_of_opposite_claim_is_not_counted():
    # The user's claim is true; the fact-check rated the opposite claim False.
    ctx = record(ev("https://snopes.com/1", "fact_check", 0.95, stance="refutes"))
    judged = attach_judgments(ctx.inventory, [judge("S1", stance="supports")])
    evidence, *_ = build_public_sources(ctx.inventory, judged, "basic")

    assert judged["S1"].stance == "unclear" and evidence[0].stance == "unclear"


def test_not_applicable_sources_stay_visible():
    ctx = record(ev("https://www.nasa.gov/1"), ev("https://snopes.com/2", "fact_check", 0.95, stance="refutes"))
    judged = attach_judgments(ctx.inventory, [judge("S2"), judge("S1", applies=False, reject_reason="other claim")])
    evidence, _, rejected, _ = build_public_sources(ctx.inventory, judged, "comprehensive")

    assert [(e.url, e.stance) for e in evidence] == [
        ("https://snopes.com/2", "unclear"), ("https://www.nasa.gov/1", "refutes")]
    assert [r.reason for r in rejected] == ["other claim"]


def test_applicability_instruction_is_direction_neutral():
    from app.core.agents import orchestrator

    text = orchestrator.instructions
    applies_line = next(line for line in text.splitlines() if "applies_to_claim:" in line)
    assert "same direction" not in applies_line and "opposite" not in applies_line
    assert "whether it confirms or contradicts the claim" in applies_line


def _instructions():
    from app.core.agents import orchestrator

    return " ".join(orchestrator.instructions.split())


def test_refutes_only_when_the_source_says_false_or_incompatible():
    text = _instructions()
    assert '"refutes" only when the source states that the claim is false, or states something incompatible with it' in text
    assert "only fails to establish the claim" in text
    assert "is \"unclear\", not \"refutes\"" in text


def test_superseded_results_rules():
    text = _instructions()
    assert "later withdrawn, corrected or disproved" in text
    assert "can refute a present-tense claim that repeats the withdrawn result" in text
    assert "claim about the history" in text


def test_different_outcome_or_population_does_not_apply():
    text = _instructions()
    assert "different outcome, population or period" in text


def test_orchestrator_prompt_contains_no_verdict_set_claims():
    import json

    fixtures = Path(__file__).resolve().parents[1] / "evals" / "fixtures"
    text = _instructions().casefold()
    for name in ("verdict-dev.json", "verdict-check.json"):
        for item in json.loads((fixtures / name).read_text(encoding="utf-8")):
            words = item["claim"].casefold().rstrip(".").split()
            for start in range(max(1, len(words) - 5)):
                assert " ".join(words[start:start + 6]) not in text, (item["id"], words[start:start + 6])
