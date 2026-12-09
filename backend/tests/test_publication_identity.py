"""Which work a source is, and which version of it: copies of one paper count once.

Identity comes only from the source's own URL and title, never from DOIs found
in its excerpt (those may be references), and never from online lookups.
"""

import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core.evidence import origin_groups  # noqa: E402
from app.core.models import Evidence, SourceJudgment  # noqa: E402
from app.core.publication import publication_version, same_work, work_keys  # noqa: E402

REVIEW = "Social Media and Adolescent Mental Health: A Comprehensive Narrative Review"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_, **__):
        raise AssertionError("publication identity must not use the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def web(url, title="Some page", snippet="Text of the page.", sid="S1"):
    return Evidence(source_id=sid, source_name=title, source_type="web_search", url=url,
                    snippet=snippet, credibility_score=0.82)


# --- identity -----------------------------------------------------------------

def test_doi_from_publisher_url_and_doi_link():
    a = web("https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2024.1234567/full")
    b = web("https://doi.org/10.3389/FPSYG.2024.1234567")
    assert "doi:10.3389/fpsyg.2024.1234567" in work_keys(a)
    assert same_work(a, b)


def test_pmc_and_pubmed_ids_from_url():
    assert "pmc:pmc12967810" in work_keys(web("https://pmc.ncbi.nlm.nih.gov/articles/PMC12967810/"))
    assert "pmc:pmc12967810" in work_keys(web("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12967810"))
    assert "pmid:18803434" in work_keys(web("https://pubmed.ncbi.nlm.nih.gov/18803434/"))


def test_pmc_and_cureus_copies_of_one_review_are_one_work():
    pmc = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC12967810", REVIEW,
              "The aim of this narrative review is to synthesize the evidence.")
    cureus = web("https://www.cureus.com/articles/453316-social-media-and-adolescent-mental-health-a-comprehensive"
                 "-narrative-review.pdf?email=", REVIEW, "Background: social media use among adolescents...")
    assert same_work(pmc, cureus)


def test_site_suffix_is_ignored_in_titles():
    a = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC1", REVIEW + " - PMC")
    b = web("https://www.semanticscholar.org/paper/x", REVIEW + " | Semantic Scholar")
    assert same_work(a, b)


def test_accepted_manuscript_and_published_version_are_one_work():
    manuscript = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC5551234", REVIEW,
                     "Author manuscript; available in PMC 2019 Jan 1. Published in final edited form as ...")
    published = web("https://www.sciencedirect.com/science/article/pii/S0001", REVIEW)
    assert same_work(manuscript, published)


def test_different_works_are_not_grouped():
    a = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC1", REVIEW)
    b = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC2", "Screen Time and Sleep in Adolescents: A Cohort Study")
    assert not same_work(a, b)


def test_short_or_non_scholarly_titles_do_not_identify_a_work():
    assert not same_work(web("https://pmc.ncbi.nlm.nih.gov/articles/PMC1", "Introduction"),
                         web("https://www.cureus.com/articles/2", "Introduction"))
    assert not same_work(web("https://blog-a.example.com/x", REVIEW), web("https://blog-b.example.com/y", REVIEW))


def test_articles_citing_the_same_doi_are_not_grouped():
    cited = "Smith J. Sleep and screens. J Adolesc. 2019. doi:10.1016/j.adolescence.2019.01.001"
    a = web("https://www.frontiersin.org/articles/10.3389/fpsyg.2023.111/full", "Review A of screens",
            "We build on earlier work. References: " + cited)
    b = web("https://www.mdpi.com/1660-4601/20/3/2222", "Cross-sectional survey B of teenagers",
            "As shown before (" + cited + "), screens matter.")
    assert not same_work(a, b)
    assert not any(k.startswith("doi:10.1016") for k in work_keys(a) | work_keys(b))


def test_excerpt_with_several_dois_gives_no_identity():
    e = web("https://example.org/reading-list", "Reading list",
            "doi:10.1000/a1 doi:10.1000/b2 https://doi.org/10.1000/c3")
    assert work_keys(e) == set()


# --- version ---------------------------------------------------------------------

@pytest.mark.parametrize("url, title, snippet, version", [
    ("https://www.medrxiv.org/content/10.1101/2024.01.01.1v1", "A study", "Text.", "preprint"),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study [Preprint]", "Text.", "preprint"),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study", "This article is a preprint and has not been peer reviewed.", "preprint"),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study", "Author manuscript; available in PMC 2020.", "accepted_manuscript"),
    ("https://www.nature.com/articles/s41586-020-1", "A study", "Text.", "published"),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study", "Text.", "unknown"),
    ("https://www.example.com/news", "News", "Text.", "unknown"),
])
def test_publication_version(url, title, snippet, version):
    assert publication_version(url, title, snippet) == version


# --- counting ----------------------------------------------------------------------

def test_origin_groups_merge_copies_of_one_work_with_the_same_stance():
    pmc = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC12967810", REVIEW, "The aim of this review.", sid="S1")
    cureus = web("https://www.cureus.com/articles/453316.pdf", REVIEW, "Background: adolescents...", sid="S2")
    other = web("https://pmc.ncbi.nlm.nih.gov/articles/PMC2", "Screen Time and Sleep in Adolescents: A Cohort Study",
                sid="S3")
    judged = {s: SourceJudgment(source_id=s, stance="supports", applies_to_claim=True) for s in ("S1", "S2", "S3")}
    assert origin_groups([pmc, cureus, other], judged) == {"S1": "S1", "S2": "S1", "S3": "S3"}
    judged["S2"] = SourceJudgment(source_id="S2", stance="refutes", applies_to_claim=True)
    assert origin_groups([pmc, cureus, other], judged)["S2"] == "S2"  # never merged across stances
