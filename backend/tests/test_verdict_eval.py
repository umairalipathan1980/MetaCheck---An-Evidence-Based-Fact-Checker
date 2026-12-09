"""The verdict scorer: labelled claims with saved evidence, scored per claim.

No network or model calls: rows are built by hand.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from evals import verdicts  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "evals" / "fixtures"


def _item(evidence_verdict="SUPPORTED", acceptable=(), labels=None, inventory=None):
    return {
        "id": "x1", "claim": "Claim X.", "truth": "true", "truth_reason": "r",
        "evidence_verdict": evidence_verdict, "evidence_acceptable": list(acceptable),
        "source_counts": {"web": 4, "wikipedia": 2, "fact_check": 3},
        "inventory": inventory if inventory is not None else [
            {"source_id": "S1", "source_name": "A", "source_type": "web_search", "url": "https://www.nature.com/a",
             "snippet": "a", "credibility_score": 0.82},
            {"source_id": "S2", "source_name": "B", "source_type": "web_search", "url": "https://b.example.com",
             "snippet": "b", "credibility_score": 0.60},
        ],
        "source_labels": labels if labels is not None else {"S1": {"applies": True, "stance": "supports"}},
        "notes": "",
    }


# --- one verdict against the labels -----------------------------------------

def test_outcome_categories():
    sup = _item("SUPPORTED")
    assert verdicts.outcome("SUPPORTED", sup) == "correct"
    assert verdicts.outcome("REFUTED", sup) == "flip"
    assert verdicts.outcome("INSUFFICIENT_INFORMATION", sup) == "too_cautious"
    assert verdicts.outcome("CONFLICTING_EVIDENCE", sup) == "conflicting_one_side"
    insufficient = _item("INSUFFICIENT_INFORMATION")
    assert verdicts.outcome("SUPPORTED", insufficient) == "unsupported"
    assert verdicts.outcome("CONFLICTING_EVIDENCE", insufficient) == "unsupported"
    conflicting = _item("CONFLICTING_EVIDENCE")
    assert verdicts.outcome("REFUTED", conflicting) == "unsupported"
    assert verdicts.outcome("INSUFFICIENT_INFORMATION", conflicting) == "too_cautious"


def test_acceptable_alternative_is_correct():
    assert verdicts.outcome("INSUFFICIENT_INFORMATION",
                            _item("SUPPORTED", acceptable=["INSUFFICIENT_INFORMATION"])) == "correct"


def test_right_verdict_on_wrong_citations_is_unsupported():
    item = _item("SUPPORTED", labels={"S1": {"applies": False, "stance": "unclear"}})
    assert verdicts.outcome("SUPPORTED", item, cited=["S1"]) == "unsupported"
    item = _item("SUPPORTED", labels={"S1": {"applies": True, "stance": "refutes"}})
    assert verdicts.outcome("SUPPORTED", item, cited=["S1"]) == "unsupported"
    assert verdicts.outcome("SUPPORTED", _item("SUPPORTED"), cited=["S1"]) == "correct"


def test_an_extra_loose_citation_does_not_make_a_backed_verdict_unsupported():
    labels = {"S1": {"applies": True, "stance": "supports"}, "S2": {"applies": True, "stance": "unclear"}}
    item = _item("SUPPORTED", labels=labels)
    assert verdicts.outcome("SUPPORTED", item, cited=["S1", "S2"]) == "correct"
    assert verdicts.outcome("SUPPORTED", item, cited=["S2"]) == "unsupported"
    assert verdicts.loose_citations(item, ["S1", "S2"], "SUPPORTED") == ["S2"]
    opposite = _item("SUPPORTED", labels={**labels, "S2": {"applies": True, "stance": "refutes"}})
    assert verdicts.outcome("SUPPORTED", opposite, cited=["S1", "S2"]) == "unsupported"


def test_citing_an_unlabelled_source_needs_review():
    assert verdicts.needs_review("SUPPORTED", _item("SUPPORTED"), cited=["S2"])
    assert not verdicts.needs_review("SUPPORTED", _item("SUPPORTED"), cited=["S1"])
    assert not verdicts.needs_review("INSUFFICIENT_INFORMATION", _item("SUPPORTED"), cited=["S2"])


# --- per claim, over repeats ---------------------------------------------------

def _rows(verdict_list, claim="Claim X.", judgments=None, cited=None, seconds=5.0):
    return [{"claim": claim, "repeat": i, "verdict": v, "judgments": judgments or {},
             "cited": cited or [], "seconds": seconds} for i, v in enumerate(verdict_list)]


def test_claim_is_wrong_when_wrong_in_most_repeats():
    item = _item("SUPPORTED")
    assert verdicts.claim_status(item, _rows(["REFUTED", "REFUTED", "SUPPORTED"])) == "wrong"
    assert verdicts.claim_status(item, _rows(["REFUTED", "SUPPORTED", "SUPPORTED"])) == "correct"
    assert verdicts.claim_status(item, _rows(["INSUFFICIENT_INFORMATION"] * 2 + ["SUPPORTED"])) == "too_cautious"
    # with 2 repeats, one wrong run is enough
    assert verdicts.claim_status(item, _rows(["REFUTED", "SUPPORTED"])) == "wrong"


def test_summary_metrics():
    fixture = [_item("SUPPORTED"), {**_item("REFUTED", labels={"S1": {"applies": True, "stance": "refutes"}}),
                                    "id": "x2", "claim": "Claim Y."}]
    rows = (_rows(["SUPPORTED"] * 3, judgments={"S1": (True, "supports"), "S2": (True, "supports")})
            + _rows(["INSUFFICIENT_INFORMATION", "INSUFFICIENT_INFORMATION", "REFUTED"], claim="Claim Y.",
                    judgments={"S1": (True, "supports")}, seconds=9.0))
    summary = verdicts.summarize(fixture, rows)
    assert summary["claims"] == {"x1": "correct", "x2": "too_cautious"}
    assert summary["correct"] == 1 and summary["too_cautious"] == 1 and summary["wrong"] == 0
    # S1 judged right on x1 (S2 is unlabelled), wrong stance on x2: 1 of 2
    assert summary["judgment_accuracy"] == 0.5
    assert summary["stability"] == 0.5  # x1 stable, x2 not
    assert summary["median_seconds"] == 7.0


def test_regressions_are_claims_that_went_from_right_to_wrong():
    before = {"claims": {"a": "correct", "b": "too_cautious", "c": "correct"}}
    after = {"claims": {"a": "wrong", "b": "wrong", "c": "too_cautious"}}
    assert verdicts.regressions(before, after) == ["a"]


# --- fixture format ---------------------------------------------------------------

def test_fixture_check_accepts_a_valid_item():
    assert verdicts.check_fixture([_item()]) == []


def test_fixture_check_requires_labels_for_credible_sources():
    errors = verdicts.check_fixture([_item(labels={})])
    assert any("S1" in e and "label" in e for e in errors)


def test_fixture_check_rejects_bad_values():
    bad = _item()
    bad["evidence_verdict"] = "TRUE"
    bad["truth"] = "maybe"
    bad["source_labels"] = {"S1": {"applies": True, "stance": "agrees"}, "S9": {"applies": False, "stance": "unclear"}}
    errors = " | ".join(verdicts.check_fixture([bad]))
    assert "evidence_verdict" in errors and "truth" in errors and "stance" in errors and "S9" in errors


def test_saved_fixtures_are_valid_and_kept_out_of_prompts():
    prompts = verdicts.all_prompts().casefold()
    for name in ("verdict-dev.json", "verdict-check.json", "verdict-universal-claims.json"):
        path = FIXTURES / name
        assert path.exists(), name
        fixture = verdicts.load(path)
        assert verdicts.check_fixture(fixture) == [], name
        for item in fixture:
            assert item["claim"].casefold() not in prompts, item["claim"]


def test_fixture_check_uses_current_scores():
    # Saved at 0.60, but Britannica is now 0.80: it needs a label
    item = _item(inventory=[{"source_id": "S1", "source_name": "Britannica", "source_type": "web_search",
                             "url": "https://www.britannica.com/x", "snippet": "b", "credibility_score": 0.60}],
                 labels={})
    assert any("S1" in e for e in verdicts.check_fixture([item]))
