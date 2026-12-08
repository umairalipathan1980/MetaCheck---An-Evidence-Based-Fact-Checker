"""Links and snippets shown to users are always the ones the searches returned.

The model refers to sources only by ID, so it cannot alter or invent a link.
These tests run the real verify_claims with a fake model; no network calls.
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
from app.core.models import ClaimAssessment, Evidence, SourceJudgment  # noqa: E402

REAL = "https://www.example.net/history/great-wall-of-china-visible-from-space-fact-check-00128450"
OTHER = "https://www.example.net/history/how-old-is-the-pyramid-of-giza"
REAL_SNIPPET = "The wall cannot be seen with the naked eye from the Moon."


def found(url, snippet=REAL_SNIPPET):
    return Evidence(source_name="Fact article", source_type="web_search", url=url, snippet=snippet)


@pytest.fixture
def verify(monkeypatch):
    def run(searched, judgments, mode="basic"):
        async def fake_run(agent, prompt, context=None, **_):
            context.add_results(searched, [], [])

            class Run:
                final_output = ClaimAssessment(judgments=judgments)

            return Run()

        monkeypatch.setattr(workflow.Runner, "run", fake_run)
        result = asyncio.run(workflow.verify_claims("text", mode=mode, selected_claim_texts=["claim"]))
        return result.claim_results[0]

    return run


def test_shown_link_and_snippet_are_the_searched_ones(verify):
    result = verify(
        [found(OTHER, "About Giza."), found(REAL)],
        [SourceJudgment(source_id="S2", stance="refutes", applies_to_claim=True)],
    )

    shown = {e.url: e.snippet for e in result.evidence_list}
    assert shown[REAL] == REAL_SNIPPET and shown[OTHER] == "About Giza."
    assert all(f"[{url}]" in " ".join(result.key_sources) for url in shown if shown[url] == REAL_SNIPPET)


def test_judgment_for_unknown_source_adds_nothing(verify):
    result = verify(
        [found(REAL)],
        [SourceJudgment(source_id="S1", stance="refutes", applies_to_claim=True),
         SourceJudgment(source_id="S7", stance="supports", applies_to_claim=True)],
    )

    assert [e.url for e in result.evidence_list] == [REAL]
    assert all(REAL in s for s in result.key_sources)


def test_comprehensive_source_details_use_the_same_links(verify):
    result = verify(
        [found(REAL), found(OTHER, "About Giza.")],
        [SourceJudgment(source_id="S1", stance="refutes", applies_to_claim=True),
         SourceJudgment(source_id="S2", stance="neutral", applies_to_claim=False, reject_reason="Different topic")],
        mode="comprehensive",
    )

    detail = result.metacognitive_detail
    assert [(s.url, s.snippet) for s in detail.sources_assessed] == [(REAL, REAL_SNIPPET)]
    assert [(s.url, s.reason) for s in detail.sources_rejected] == [(OTHER, "Different topic")]
