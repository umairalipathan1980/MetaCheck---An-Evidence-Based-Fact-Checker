"""Website credibility comes from the real hostname, matched by whole labels."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.domain import classify_web_source  # noqa: E402

CASES = [
    *[(u, 0.85, "government_public") for u in (
        "https://data.who.int/x", "https://ec.europa.eu/x", "https://stat.fi/x",
        "https://thl.fi/x", "https://who.int:443/x",
    )],
    ("https://yle.fi/x", 0.75, "established_news"),
    ("https://helsinki.fi/x", 0.80, "academic_research"),
    *[(u, 0.90, "fact_checkers") for u in (
        "https://www.snopes.com/x", "https://fullfact.org/x", "https://factcheck.afp.com/x",
    )],
    ("https://arxiv.org/x", 0.65, "preprints"),
    ("https://medrxiv.org/x", 0.65, "preprints"),
    ("https://ssrn.com/x", 0.65, "preprints"),
    *[(u, 0.60, "general_web") for u in (
        "https://notwho.int/x", "https://who.int.example.com/x", "https://who.int@evil.com/x",
    )],
]


@pytest.mark.parametrize("url, score, category", CASES)
def test_classify_web_source(url, score, category):
    result = classify_web_source(url)
    assert (result["credibility_score"], result["category"]) == (score, category)


def test_specific_host_beats_parent(tmp_path, monkeypatch):
    def category(score, hosts):
        return {"score": score, "description": "d", "domain_whitelist": hosts}

    config = {
        "default_score": 0.6,
        # The parent's category is checked first; the more specific host must still win.
        "resolution_order": ["established_news", "fact_checkers"],
        "categories": {
            "established_news": category(0.75, ["example-news.com"]),
            "fact_checkers": category(0.9, ["check.example-news.com"]),
        },
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    monkeypatch.setenv("METACHECK_CONFIG_PATH", str(path))

    assert classify_web_source("https://check.example-news.com/a")["category"] == "fact_checkers"
    assert classify_web_source("https://www.example-news.com/a")["category"] == "established_news"


REVIEWED_ADDITIONS = [
    ("https://www.cnbc.com/2024/03/07/x", 0.75, "established_news"),
    ("https://whyy.org/articles/x", 0.75, "established_news"),
    ("https://www.euronews.com/2025/x", 0.70, "international_news"),
    ("https://www.euractiv.com/section/x", 0.70, "international_news"),
    ("https://www.eurosurveillance.org/content/x", 0.82, "scientific_journals"),
    ("https://www.ecdc.europa.eu/en/x", 0.85, "government_public"),  # unchanged
    ("https://www.autismspeaks.org/x", 0.60, "general_web"),  # unchanged
    ("https://worldpopulationclock.net/x", 0.60, "general_web"),  # unchanged
    ("https://notcnbc.com/x", 0.60, "general_web"),
]


@pytest.mark.parametrize("url, score, category", REVIEWED_ADDITIONS)
def test_reviewed_additions(url, score, category):
    result = classify_web_source(url)
    assert (result["credibility_score"], result["category"]) == (score, category)
