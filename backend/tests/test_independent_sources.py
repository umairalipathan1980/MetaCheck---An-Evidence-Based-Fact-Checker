"""Copies of the same text, page or study count once toward the verdict.

Grouping only makes a result more conservative: it never removes the opposing
side and never creates a decisive verdict. Every link stays visible.
"""

import itertools
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.evidence import attach_judgments, build_public_sources  # noqa: E402
from app.core.models import Evidence, SourceJudgment, VerificationResult  # noqa: E402
from app.core.verdict import apply_verdict_policy, tally_evidence  # noqa: E402
from test_verdict_policy import ROWS  # noqa: E402

LONG = ("Goldfish memory lasts for at least five to six months, according to researchers who trained fish "
        "to respond to sounds and lights; the three-second myth is false.")
OTHER = [f"Independent report number {i} with its own wording about the subject and its own reporting details."
         for i in range(10)]


def item(stance="supports", score=0.85, snippet=None, url=None, source_type="web_search", applies=True):
    return dict(stance=stance, score=score, snippet=snippet, url=url, type=source_type, applies=applies)


def run(*items):
    inventory, judgments = [], []
    for i, it in enumerate(items, 1):
        sid = f"S{i}"
        inventory.append(Evidence(
            source_id=sid, source_name=it.get("name") or f"Source {i}", source_type=it["type"],
            url=it["url"] or f"https://site{i}.example.org/page", snippet=it["snippet"] or OTHER[i],
            credibility_score=it["score"],
            stance=it["stance"] if it["type"] == "fact_check" else "neutral",
        ))
        judgments.append(SourceJudgment(source_id=sid, stance=it["stance"], applies_to_claim=it["applies"]))
    judged = attach_judgments(inventory, judgments)
    evidence, *_ = build_public_sources(inventory, judged, "comprehensive")
    result = VerificationResult(claim="claim", verdict="INSUFFICIENT_INFORMATION", confidence=0.0,
                                justification="", key_sources=[], evidence_list=evidence)
    tally = tally_evidence(evidence, judged)
    apply_verdict_policy(result, tally, "comprehensive", "complete")
    return result, tally


def test_identical_text_counts_once():
    result, _ = run(item(snippet=LONG), item(snippet=LONG))
    assert result.verdict == "INSUFFICIENT_INFORMATION"
    assert len(result.evidence_list) == 2 and len(result.key_sources) == 2


def test_short_boilerplate_not_grouped():
    result, _ = run(item(snippet="Read more about this story."), item(snippet="Read more about this story."))
    assert result.verdict == "SUPPORTED"


def test_identical_text_on_opposite_sides_not_grouped():
    result, _ = run(item(), item(snippet=LONG), item(stance="refutes", snippet=LONG))
    assert result.verdict == "CONFLICTING_EVIDENCE"


def test_model_cannot_group_sources():
    from app.core.models import SourceJudgment as Judgment

    assert "same_origin_as" not in Judgment.model_fields


def test_redirect_alias_with_other_title_counts_once():
    text = LONG * 2
    result, _ = run(
        item(snippet=text, source_type="wikipedia", score=0.8,
             url="https://en.wikipedia.org/wiki/Accession_of_Norway_to_the_European_Union"),
        item(snippet=text, source_type="wikipedia", score=0.8,
             url="https://en.wikipedia.org/wiki/Norway%E2%80%93European_Union_relations"),
    )
    assert result.verdict == "INSUFFICIENT_INFORMATION"


def test_same_page_excerpts_count_once():
    page = "https://en.wikipedia.org/wiki/Goldfish"
    same_side, _ = run(item(url=page, source_type="wikipedia", score=0.8),
                       item(url=page, source_type="wikipedia", score=0.8))
    opposite, _ = run(item(url=page, source_type="wikipedia", score=0.8),
                      item(stance="refutes", url=page, source_type="wikipedia", score=0.8))
    assert same_side.verdict == "INSUFFICIENT_INFORMATION"
    assert opposite.verdict == "CONFLICTING_EVIDENCE"


def test_copies_lower_confidence_only():
    result, _ = run(item(), item(snippet=LONG), item(snippet=LONG))
    assert result.verdict == "SUPPORTED" and result.confidence == 0.70


def test_weights_count_groups():
    result, tally = run(item(score=0.85, snippet=LONG), item(score=0.75, snippet=LONG), item(score=0.80))
    assert tally.supporting_weight == pytest.approx(1.65)
    assert result.metacognitive_detail.verdict_reasoning.supporting_weight == pytest.approx(1.65)
    assert "also published as" in result.justification


@pytest.mark.parametrize("name,items,outcome,expected", ROWS, ids=[r[0] for r in ROWS])
def test_grouping_only_makes_results_more_conservative(name, items, outcome, expected):
    rows = [item(stance=x["stance"], score=x["score"], applies=x["applies"], source_type=x["type"]) for x in items]
    if outcome != "complete":
        return  # non-complete outcomes never reach a verdict
    baseline, _ = run(*rows)
    for i, j in itertools.combinations(range(len(rows)), 2):
        if rows[i]["stance"] != rows[j]["stance"]:
            continue
        copied = [dict(r) for r in rows]
        copied[i]["snippet"] = copied[j]["snippet"] = LONG
        result, _ = run(*copied)
        assert result.verdict in (baseline.verdict, "INSUFFICIENT_INFORMATION"), (i, j)
        if baseline.verdict == "CONFLICTING_EVIDENCE":
            assert result.verdict == "CONFLICTING_EVIDENCE"
        assert result.confidence <= baseline.confidence


def test_weight_note_claims_only_text_and_page_grouping():
    jsx = Path(__file__).resolve().parents[2] / "frontend/src/components/analysis/ClaimDetail.jsx"
    text = jsx.read_text(encoding="utf-8")
    assert "or study" not in text
    assert "copies of the same text or page count once" in text


def test_sources_without_links_are_not_one_page():
    result, tally = run(item(url=" "), item(url=" "))
    assert tally.independent_supporting == 2 and result.verdict == "SUPPORTED"


def test_excerpts_of_one_page_are_named_once():
    page = "https://en.wikipedia.org/wiki/Eiffel_Tower"
    result, _ = run(dict(item(url=page, source_type="wikipedia", score=0.8), name="Wikipedia: Eiffel Tower"),
                    dict(item(url=page, source_type="wikipedia", score=0.8), name="Wikipedia: Eiffel Tower"))
    assert "also published as" not in result.justification
    assert "(2 excerpts)" in result.justification
