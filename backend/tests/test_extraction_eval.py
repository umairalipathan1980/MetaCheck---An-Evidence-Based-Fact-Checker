"""The extraction scorer compares extracted claims with a labelled test set.

No model calls: extraction outputs are written by hand here.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from evals.extraction import default_selection, score_run, summarize  # noqa: E402

ITEM = {
    "id": "t",
    "text": ("Several studies have linked social media use to depression in teenagers. Spending more than "
             "three hours per day on social media directly causes depression. Restrictions would reduce "
             "depression. Venus is the hottest planet, even though Mercury is closer to the Sun."),
    "expected": [
        {"id": "studies", "keys": ["studies", "linked"]},
        {"id": "three_hours", "keys": ["three hours|3 hours", "depression"], "must": ["directly", "more than"]},
        {"id": "venus", "keys": ["venus", "hottest"]},
        {"id": "mercury", "keys": ["mercury", "closer"]},
    ],
    "forbidden": [{"id": "restrictions", "keys": ["restrictions", "would reduce"]}],
    "optional": [],
}


def claim(text, score=0.8):
    return {"text": text, "worthiness_score": score}


def test_perfect_run():
    run = score_run(ITEM, [
        claim("Several studies have linked social media use to depression in teenagers."),
        claim("Spending more than three hours per day on social media directly causes depression."),
        claim("Venus is the hottest planet."),
        claim("Mercury is closer to the Sun than Venus."),
    ])
    assert run["matched"] == ["studies", "three_hours", "venus", "mercury"]
    assert run["missing"] == [] and run["forbidden"] == [] and run["untraceable"] == []
    assert run["qualifier_lost"] == [] and run["merged"] == [] and run["strengthened"] == []


def test_problems_are_detected():
    run = score_run(ITEM, [
        claim("Spending three hours per day on social media causes depression."),      # lost both qualifiers
        claim("Venus is the hottest planet, even though Mercury is closer to the Sun."),  # merged
        claim("Restrictions would reduce depression."),                                 # forbidden
        claim("Bananas are radioactive and grow on Jupiter."),                          # invented
        claim("Studies have proven that social media is linked to depression."),        # strengthened
    ])
    assert run["missing"] == []
    assert run["qualifier_lost"] == [("three_hours", "directly"), ("three_hours", "more than")]
    assert run["merged"] == [["venus", "mercury"]]
    assert run["forbidden"] == ["restrictions"]
    assert run["untraceable"] == ["Bananas are radioactive and grow on Jupiter."]
    assert run["strengthened"] == [("studies", "proven")]


def test_not_keys_keep_a_resolved_reference_from_matching_its_referent():
    item = {
        "id": "r", "text": "A 2021 trial tested an inhaler on 400 adults. The study was funded by the maker.",
        "expected": [{"id": "trial", "keys": ["2021", "400"], "not": ["funded"]},
                     {"id": "funding", "keys": ["funded"], "must": ["2021"]}],
        "forbidden": [], "optional": [],
    }
    run = score_run(item, [claim("A 2021 trial tested an inhaler on 400 adults."),
                           claim("The 2021 trial that tested an inhaler on 400 adults was funded by the maker.")])
    assert run["matched"] == ["trial", "funding"]
    assert run["merged"] == [] and run["duplicates"] == [] and run["qualifier_lost"] == []


def test_missing_and_duplicates():
    run = score_run(ITEM, [claim("Venus is the hottest planet."), claim("Venus is the hottest planet in the system.")])
    assert run["missing"] == ["studies", "three_hours", "mercury"]
    assert run["duplicates"] == ["venus"]


def test_fixture_labels_match_their_own_text():
    import json

    from evals.extraction import _has, _matches, _norm

    for name in ("extraction-dev.json", "extraction-heldout.json"):
        items = json.loads((Path(__file__).resolve().parents[1] / "evals/fixtures" / name).read_text(encoding="utf-8"))
        assert len({i["id"] for i in items}) == len(items)
        for item in items:
            text = _norm(item["text"])
            for entry in item["expected"] + item["forbidden"] + item["optional"]:
                keys_only = {"keys": entry["keys"]}  # "not" keys exclude other claims, not the text
                assert _matches(text, keys_only), (name, item["id"], entry["id"])
            for entry in item["expected"]:
                for must in entry.get("must", []):
                    assert _has(text, must), (name, item["id"], entry["id"], must)


def _fixture_items():
    import json

    for name in ("extraction-dev.json", "extraction-heldout.json"):
        yield from json.loads((Path(__file__).resolve().parents[1] / "evals/fixtures" / name).read_text(encoding="utf-8"))


def test_extraction_prompt_states_meaning_rules():
    from app.core.constants import EXTRACTION_INSTRUCTIONS as text

    flat = " ".join(text.split())
    assert "Classify each assertion by what it states, not by the words it uses" in flat
    assert "not a complete list of claim types" in flat
    assert "the fact that a forecast was made is a past fact" in flat
    assert "pure arithmetic, a logical tautology, or something true by definition" in flat
    assert "needs evidence about the real world, not how obvious it seems" in flat
    assert "replace that phrase with what it refers to" in flat
    assert "If you cannot tell what it refers to, skip the assertion rather than guess" in flat
    assert "Would a fact-checking organization" not in flat
    assert "OUTPUT FORMAT" not in flat


def test_extraction_prompt_contains_no_test_sentences():
    import re

    from app.core.constants import EXTRACTION_INSTRUCTIONS
    from evals.extraction import _norm

    prompt = _norm(EXTRACTION_INSTRUCTIONS)
    for item in _fixture_items():
        for sentence in re.split(r"(?<=[.!?])\s+", item["text"]):
            words = _norm(sentence).rstrip(".").split()
            for start in range(max(1, len(words) - 5)):
                window = " ".join(words[start:start + 6])
                assert window not in prompt, (item["id"], window)


def test_claim_carries_source_sentence():
    from app.core.models import Claim

    assert "source_sentence" in Claim.model_fields
    assert "never decides whether a claim is extracted" in Claim.model_fields["worthiness_score"].description


def test_source_sentence_must_be_in_text():
    run = score_run(ITEM, [
        {"text": "Venus is the hottest planet.", "worthiness_score": 0.5,
         "source_sentence": "Venus is the hottest planet, even though Mercury is closer to the Sun."},
        {"text": "Mercury is closer to the Sun than Venus.", "worthiness_score": 0.5,
         "source_sentence": "Mercury orbits closest to the Sun."},
    ])
    assert run["source_not_in_text"] == ["Mercury orbits closest to the Sun."]


def test_priority_selection_shared_with_app():
    from app.services.metacheck_service import priority_selection

    claims = [claim("a", 0.5), claim("b", 0.9), claim("c", 0.5), claim("d", 0.7)]
    assert priority_selection([c["worthiness_score"] for c in claims], 2) == [1, 3]
    assert priority_selection([c["worthiness_score"] for c in claims], 3) == [0, 1, 3]
    assert priority_selection([0.4, 0.4], 5) == [0, 1]


def test_low_priority_claims_are_not_preselected():
    from app.services.metacheck_service import LOW_PRIORITY_MAX, priority_selection

    assert LOW_PRIORITY_MAX == 0.5
    scores = [0.4, 0.9, 0.5, 0.6, 0.3]
    assert priority_selection(scores, 3, min_score=LOW_PRIORITY_MAX) == [1, 3]  # 0.5 and below stay unselected
    assert priority_selection([0.4, 0.5], 3, min_score=LOW_PRIORITY_MAX) == []
    assert priority_selection(scores, 3) == [1, 2, 3]  # without a minimum (extraction trim) nothing is excluded


def test_extraction_trim_keeps_highest_priority_in_text_order(monkeypatch):
    import asyncio

    from app.core.models import Claim, ClaimList
    from app.services import metacheck_service

    scores = [0.3, 0.9, 0.5, 0.8, 0.4]

    async def fake_run(agent, text, **_):
        class Run:
            final_output = ClaimList(claims=[Claim(text=f"c{i}", worthiness_score=s) for i, s in enumerate(scores)])
        return Run()

    monkeypatch.setattr(metacheck_service.Runner, "run", fake_run)
    monkeypatch.setattr(metacheck_service, "load_tool_settings",
                        lambda: {"verification_scope": {"basic": {"max_claims_to_extract": 3}}})
    result = asyncio.run(metacheck_service.run_claim_extraction("text", mode="basic"))
    assert [c.text for c in result.claims] == ["c1", "c2", "c3"]


def test_default_selection_rules():
    claims = [claim("a", 0.5), claim("b", 0.9), claim("c", 0.5), claim("d", 0.7)]
    assert default_selection(claims, 2, "first") == [0, 1]
    assert default_selection(claims, 2, "priority") == [1, 3]
    assert default_selection(claims, 3, "priority") == [1, 3]  # 0.5 and below are not pre-selected
    assert default_selection(claims, 3, "first") == [0, 1, 2]


def test_summary_counts_stability():
    runs = [
        score_run(ITEM, [claim("Venus is the hottest planet."), claim("Mercury is closer to the Sun than Venus.")]),
        score_run(ITEM, [claim("Venus is the hottest planet.")]),
    ]
    s = summarize(ITEM, runs, limit=1, rule="first")
    assert s["counts"] == [2, 1]
    assert s["always"] == ["venus"] and s["sometimes"] == ["mercury"]
    assert s["never"] == ["studies", "three_hours"]
    assert s["selection_stable"] is True
