"""Forecasts drawn from a stated fact, or stated without exception, are extracted;
sentences no claim came from are listed, decided in code, so the user sees what was not checked.

The model is faked; no network calls or API keys are needed.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.models import Claim, ClaimList  # noqa: E402
from app.services.metacheck_service import unchecked_sentences  # noqa: E402


def test_prompt_extracts_two_kinds_of_forecast_and_does_not_ask_for_skips():
    from app.core.constants import EXTRACTION_INSTRUCTIONS as text

    flat = " ".join(text.split())
    assert "a forecast presented as following from a fact or source given in the text" in flat
    assert "a forecast stated without exception" in flat
    assert "unless it is one of the two kinds of forecast listed above" in flat
    assert '"Interest rates will rise next year." (forecast with no source)' in flat  # plain forecasts stay out
    assert "Report what you skip" not in flat  # asking for a skip report made the model skip more
    assert "general_possibility" not in flat
    assert "skipped" not in ClaimList.model_fields  # nor does the output schema ask for one


def test_prompt_resolves_these_like_this():
    from app.core.constants import EXTRACTION_INSTRUCTIONS as text

    flat = " ".join(text.split())
    assert '("it", "they", "this", "these")' in flat
    assert 'any phrase starting with "the", "this" or "these"' in flat


def claim(text, source=""):
    return Claim(text=text, source_sentence=source)


TEXT = ("Remote work cut commuting by 20% in 2022. Firms that go remote will win. "
        "The film is great, and it earned $5 million in its first week.")


def test_sentences_without_a_claim_are_listed_in_text_order():
    claims = [claim("Remote work cut commuting by 20% in 2022.", "Remote work cut commuting by 20% in 2022.")]
    assert unchecked_sentences(TEXT, claims) == [
        "Firms that go remote will win.",
        "The film is great, and it earned $5 million in its first week.",
    ]


def test_a_sentence_with_any_claim_is_covered_even_if_part_was_skipped():
    claims = [claim("Remote work cut commuting by 20% in 2022."),  # no source_sentence: its text counts
              claim("The film earned $5 million in its first week.",
                    "The film is great, and it earned $5 million in its first week.")]
    assert unchecked_sentences(TEXT, claims) == ["Firms that go remote will win."]


def test_small_copying_differences_and_abbreviations_do_not_list_an_extracted_sentence():
    text = "The U.S. agency reported a 3% rise in 2021. Prices will fall."
    claims = [claim("The U.S. agency reported a 3% rise in 2021.", "The US agency reported a 3 % rise in 2021")]
    assert unchecked_sentences(text, claims) == ["Prices will fall."]


def test_title_line_is_neither_listed_nor_joined_to_the_first_sentence():
    text = "Nuclear energy and climate change\nPlants use fission. Reactors will be cheap."
    claims = [claim("Plants use fission.", "Plants use fission.")]
    assert unchecked_sentences(text, claims) == ["Reactors will be cheap."]


def test_lines_without_a_sentence_end_are_separate_sentences():
    text = "Intro paragraph without a full stop\nSecond paragraph ends here."
    assert unchecked_sentences(text, []) == ["Second paragraph ends here."]  # the first line is a title
    assert unchecked_sentences("One line\nTwo line\nThree.", []) == ["Two line", "Three."]


def test_a_parallel_sentence_about_another_name_is_listed():
    text = "Finland joined the EU in 1995. Norway joined the EU in 1995."
    claims = [claim("Finland joined the EU in 1995.", "Finland joined the EU in 1995.")]
    assert unchecked_sentences(text, claims) == ["Norway joined the EU in 1995."]


def test_a_parallel_sentence_with_another_number_is_listed():
    text = "Exports from the region rose by 5% in 2020. Exports from the region rose by 7% in 2021."
    claims = [claim("Exports from the region rose by 5% in 2020.", "Exports from the region rose by 5% in 2020.")]
    assert unchecked_sentences(text, claims) == ["Exports from the region rose by 7% in 2021."]


def test_a_negated_sentence_is_listed():
    text = ("The new policy did reduce emissions in the city last year. "
            "The new policy did not reduce emissions in the city last year.")
    claims = [claim("The new policy reduced emissions in the city last year.",
                    "The new policy did reduce emissions in the city last year.")]
    assert unchecked_sentences(text, claims) == ["The new policy did not reduce emissions in the city last year."]
    contracted = "The new policy did reduce emissions in the city. The new policy didn't reduce emissions in the city."
    claims = [claim("The new policy reduced emissions in the city.", "The new policy did reduce emissions in the city.")]
    assert unchecked_sentences(contracted, claims) == ["The new policy didn't reduce emissions in the city."]


def test_an_affirmative_sentence_is_listed_when_only_its_negation_was_extracted():
    text = "Finland did not join the EU in 1995. Finland did join the EU in 1995."
    source = "Finland did not join the EU in 1995."
    assert unchecked_sentences(text, [claim(source, source)]) == ["Finland did join the EU in 1995."]
    # Without a source sentence, the claim text decides the polarity
    assert unchecked_sentences(text, [claim(source)]) == ["Finland did join the EU in 1995."]


def test_a_reworded_negation_still_covers_its_sentence():
    text = "The comet never returned to the inner solar system after 1910."
    claims = [claim("The comet did not return to the inner solar system after 1910.", text)]
    assert unchecked_sentences(text, claims) == []


def test_no_claims_lists_every_sentence():
    assert unchecked_sentences("Prices will fall. The park is lovely.", []) == ["Prices will fall.", "The park is lovely."]


def test_extract_returns_the_unchecked_sentences(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.api import routes
    from main import app

    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))

    async def extract(text, mode="basic"):
        return ClaimList(claims=[claim("Remote work cut commuting by 20% in 2022.",
                                       "Remote work cut commuting by 20% in 2022.")])

    monkeypatch.setattr(routes, "run_claim_extraction", extract)
    app.dependency_overrides[routes.require_admin] = lambda: None
    try:
        body = TestClient(app).post("/api/extract", json={"text": TEXT, "mode": "basic"}).json()
    finally:
        app.dependency_overrides.clear()
    assert body["skipped"] == [{"text": "Firms that go remote will win."},
                               {"text": "The film is great, and it earned $5 million in its first week."}]
    assert body["total_extracted"] == 1
