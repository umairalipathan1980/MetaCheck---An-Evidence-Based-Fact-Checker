"""Fact-check ratings are read from explicit labels, never by substring."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.clients import interpret_rating  # noqa: E402

CASES = [
    *[(r, "", "refutes") for r in (
        "False", "FALSE.", "Not true", "Not True!", "Incorrect", "Untrue", "Mostly false", "Pants on Fire",
        "False. The video is from 2015.", "False: old photo", "Not true - see context",
    )],
    ("Four Pinocchios", "washingtonpost.com", "refutes"),
    *[(r, "", "supports") for r in ("True", "Accurate", "Mostly true", "Correct attribution")],
    *[(r, "", "unclear") for r in (
        "Half true", "Partly true", "Partly false", "Missing context", "Mixture",
        "Unproven", "Unsupported", "No evidence", "Satire", "Two Pinocchios",
        "Not false", "Not confirmed", "Rating: see article", "",
    )],
]


@pytest.mark.parametrize("rating, publisher_site, expected", CASES)
def test_interpret_rating(rating, publisher_site, expected):
    assert interpret_rating(rating, publisher_site) == expected


def test_misleading_is_partial_not_refuting():
    assert interpret_rating("Misleading") == "unclear"
