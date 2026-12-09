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


CASES += [
    # Task 4: hosts whose score was wrong or missing
    ("https://www.cureus.com/articles/453316-review", 0.82, "scientific_journals"),
    ("https://www.science.org/doi/10.1126/science.abc", 0.82, "scientific_journals"),
    ("https://www.aaas.org/news/x", 0.72, "think_tanks"),
    ("https://www.nationalgeographic.com/science/x", 0.75, "established_news"),
    *[(u, 0.60, "repositories") for u in (
        "https://www.researchgate.net/publication/1", "https://zenodo.org/records/1",
        "https://figshare.com/articles/1", "https://www.semanticscholar.org/paper/x",
        "https://pdfs.semanticscholar.org/14c9/x.pdf",
    )],
    ("https://www.webmd.com/x", 0.75, "institutional_medical"),
    ("https://www.mdpi.com/x", 0.82, "scientific_journals"),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC12967810", 0.70, "pmc_archive"),
    ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12967810", 0.70, "pmc_archive"),
    ("https://europepmc.org/article/MED/1", 0.70, "pmc_archive"),
    ("https://pubmed.ncbi.nlm.nih.gov/18803434", 0.82, "scientific_journals"),
    ("https://www.ncbi.nlm.nih.gov/books/NBK1", 0.75, "institutional_medical"),
    # missing credible sources found in captured evidence, and major ones not yet listed
    ("https://www.britannica.com/science/x", 0.80, "reference_works"),
    ("https://www.cochrane.org/evidence/CD000980", 0.82, "scientific_journals"),
    ("https://www.cochranelibrary.com/cdsr/x", 0.82, "scientific_journals"),
    ("https://www.healthfeedback.org/claimreview/x", 0.90, "fact_checkers"),
    ("https://science.feedback.org/review/x", 0.90, "fact_checkers"),
    ("https://www.copernicus.eu/en/x", 0.85, "government_public"),
    ("https://www.esa.int/x", 0.85, "government_public"),
    ("https://childmind.org/article/x", 0.75, "institutional_medical"),
    ("https://www.pnas.org/doi/10.1073/x", 0.82, "scientific_journals"),
    ("https://ourworldindata.org/x", 0.80, "academic_research"),
    ("https://home.cern/news/x", 0.80, "academic_research"),
]


@pytest.mark.parametrize("url, score, category", CASES)
def test_classify_web_source(url, score, category):
    result = classify_web_source(url)
    assert (result["credibility_score"], result["category"]) == (score, category)


@pytest.mark.parametrize("url, title, snippet, score, category", [
    # A preprint keeps the preprint score wherever it is hosted
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study [Preprint]", "Text.", 0.65, "preprints"),
    ("https://www.researchsquare.com/article/rs-1/v1", "A study", "Text.", 0.65, "preprints"),
    # An accepted manuscript is peer reviewed: PMC's score, not the preprint score
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study", "Author manuscript; available in PMC 2020.", 0.70, "pmc_archive"),
    # Version markers only count on scholarly hosts
    ("https://www.bbc.com/news/x", "Study not yet peer reviewed", "The preprint has not been peer reviewed.", 0.75, "established_news"),
])
def test_version_aware_scores(url, title, snippet, score, category):
    result = classify_web_source(url, title, snippet)
    assert (result["credibility_score"], result["category"]) == (score, category)


@pytest.mark.parametrize("url, snippet", [
    ("https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000980.pub4/full",
     "We excluded trials that had not been peer reviewed."),
    ("https://www.nature.com/articles/x", "Unlike preprints that have not been peer-reviewed, these results were."),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "Reports not yet peer reviewed were excluded from the analysis."),
])
def test_a_journal_article_mentioning_peer_review_is_not_a_preprint(url, snippet):
    result = classify_web_source(url, "A study of vitamin C", snippet)
    assert result["category"] != "preprints" and result["credibility_score"] >= 0.70


@pytest.mark.parametrize("snippet", [
    "This article is a preprint and has not been certified by peer review.",
    "This is a preprint. It has not yet been peer reviewed by a journal.",
])
def test_preprint_banners_still_mark_a_preprint(snippet):
    result = classify_web_source("https://pmc.ncbi.nlm.nih.gov/articles/PMC9", "A study", snippet)
    assert result["category"] == "preprints"


def test_every_category_explains_its_changes():
    config = json.loads((Path(__file__).resolve().parents[1] / "app/config/config.json").read_text(encoding="utf-8"))
    for key in ("repositories", "pmc_archive", "reference_works"):
        assert config["categories"][key].get("reason"), key
    assert set(config["resolution_order"]) == set(config["categories"])


def test_fixed_scores_for_wikipedia_and_fact_checks_unchanged():
    import inspect

    from app.core import clients

    source = inspect.getsource(clients)
    assert "credibility_score=0.95" in source and "credibility_score=0.8" in source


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


# 2026-12-09: science news sites, and study-sharing sites where users upload the material
SITE_TYPE_CHANGES = [
    *[(u, 0.70, "science_news") for u in (
        "https://phys.org/news/2026-05-biodegradable-packaging-key.html",
        "https://medicalxpress.com/news/x.html", "https://techxplore.com/news/x.html",
        "https://www.sciencedaily.com/releases/x.htm", "https://www.eurekalert.org/news-releases/1",
        "https://theconversation.com/x-123",
    )],
    *[(u, 0.50, "user_generated") for u in (
        "https://www.cliffsnotes.com/study-notes/24572958", "https://www.coursehero.com/file/1/x",
        "https://www.studocu.com/en-gb/document/x", "https://www.docsity.com/en/x",
        "https://www.chegg.com/homework-help/x", "https://brainly.com/question/1",
        "https://quizlet.com/1/x-flash-cards",
        "https://grokipedia.com/page/Resin_identification_code",
    )],
    ("https://www.yalemedicine.org/news/social-media-teen-mental-health", 0.75, "institutional_medical"),
    # Only CliffsNotes' uploaded study notes; its edited guides stay general web
    ("https://www.cliffsnotes.com/literature/h/hamlet/x", 0.60, "general_web"),
    ("https://www.cliffsnotes.com/study-notesxyz", 0.60, "general_web"),
    # A plain .com host keeps the default score and says it was not recognized
    ("https://example.com/x", 0.60, "general_web"),
]


SITE_TYPE_CHANGES += [
    # Public-health authorities are government sources, like any other .gov page
    *[(u, 0.85, "government_public") for u in (
        "https://www.cdc.gov/diabetes/x", "https://www.nih.gov/news-events/x",
        "https://medlineplus.gov/x.html", "https://www.ema.europa.eu/en/x",
        "https://www.nhs.uk/conditions/x", "https://www.nice.org.uk/guidance/x",
        "https://www.ncbi.nlm.nih.gov/gene/1",
    )],
    # NIH's book pages (mostly the StatPearls textbook) stay a medical reference
    ("https://www.ncbi.nlm.nih.gov/books/NBK1", 0.75, "institutional_medical"),
    ("https://www.mayoclinic.org/x", 0.75, "institutional_medical"),
    # Blogs, blog subdomains and personal pages on academic sites are general web
    *[(u, 0.60, "general_web") for u in (
        "https://ace.edu/blog/how-remote-work-boosts-productivity",
        "https://www.stanford.edu/blogs/x", "https://www.stanford.edu/~smith/paper.html",
        "https://blogs.harvard.edu/x", "https://blog.helsinki.fi/x", "https://www.helsinki.fi/blog/x",
    )],
    # Other academic pages keep their score; "blog" must be a whole path segment
    *[(u, 0.80, "academic_research") for u in (
        "https://www.stanford.edu/research/x", "https://www.stanford.edu/blogging-center/x",
        "https://www.helsinki.fi/en/research/x", "https://www.ox.ac.uk/news/x",
    )],
    # The rule is for academic sites only: Harvard Health's edited blog stays medical
    ("https://www.health.harvard.edu/blog/x", 0.75, "institutional_medical"),
]


SITE_TYPE_CHANGES += [
    # 2026-12-09: public authorities of the Netherlands, Finland, Slovakia and Montenegro,
    # and intergovernmental science bodies
    *[(u, 0.85, "government_public") for u in (
        "https://www.rijksoverheid.nl/x", "https://www.government.nl/x", "https://www.cbs.nl/en-gb/x",
        "https://www.rivm.nl/x", "https://www.knmi.nl/x", "https://www.tweedekamer.nl/x",
        "https://www.ilmatieteenlaitos.fi/x", "https://www.syke.fi/x", "https://www.fimea.fi/x",
        "https://stm.fi/x", "https://www.finlex.fi/x",
        "https://www.vlada.gov.sk/x", "https://www.health.gov.sk/x", "https://www.nrsr.sk/x",
        "https://slovak.statistics.sk/x", "https://www.uvzsr.sk/x", "https://www.nbs.sk/x",
        "https://www.gov.me/en/x", "https://mzd.gov.me/x", "https://www.monstat.org/eng/x",
        "https://www.ijzcg.me/x",
        "https://www.ipcc.ch/report/x", "https://www.iea.org/reports/x", "https://wmo.int/x",
        "https://www.nhsinform.scot/x",
    )],
    *[(u, 0.80, "academic_research") for u in (
        "https://www.uva.nl/x", "https://www.tudelft.nl/x", "https://www.universiteitleiden.nl/x",
        "https://www.oulu.fi/x", "https://www.jyu.fi/x", "https://www.vttresearch.com/x",
        "https://uniba.sk/x", "https://www.sav.sk/x", "https://www.ucg.ac.me/x",
        "https://ethz.ch/x", "https://www.mpg.de/x", "https://www.cnrs.fr/x", "https://ki.se/x",
    )],
    *[(u, 0.82, "scientific_journals") for u in (
        "https://bmcpublichealth.biomedcentral.com/articles/x", "https://elifesciences.org/articles/1",
        "https://royalsocietypublishing.org/doi/x", "https://acp.copernicus.org/articles/x",
        "https://psycnet.apa.org/record/x", "https://www.healthaffairs.org/doi/x",
    )],
    *[(u, 0.75, "institutional_medical") for u in (
        "https://www.heart.org/x", "https://www.cancer.org/x", "https://www.msdmanuals.com/x",
        "https://www.terveyskirjasto.fi/x", "https://www.kaypahoito.fi/x", "https://www.thuisarts.nl/x",
        "https://www.erasmusmc.nl/x",
    )],
    *[(u, 0.75, "established_news") for u in (
        "https://stt.fi/x", "https://www.mtvuutiset.fi/x", "https://www.afp.com/en/x",
    )],
    *[(u, 0.70, "international_news") for u in (
        "https://nos.nl/artikel/1", "https://www.nrc.nl/x", "https://www.volkskrant.nl/x",
        "https://dennikn.sk/1", "https://www.sme.sk/x", "https://spectator.sme.sk/x", "https://www.ta3.com/x",
        "https://www.vijesti.me/x", "https://www.rtcg.me/x", "https://www.svt.se/x", "https://www.dr.dk/x",
    )],
    *[(u, 0.70, "science_news") for u in (
        "https://www.sciencenews.org/x", "https://www.newscientist.com/x",
        "https://www.scientificamerican.com/x", "https://www.quantamagazine.org/x",
        "https://www.statnews.com/x", "https://www.carbonbrief.org/x",
    )],
    *[(u, 0.50, "low_trust_infrastructure") for u in (
        "https://rebrand.ly/x", "https://cutt.ly/x", "https://rb.gy/x", "https://lnkd.in/x",
        "https://justpaste.it/x", "https://telegra.ph/x",
    )],
    # Left out on purpose: Slovakia's public broadcaster and Montenegro's Pobjeda
    ("https://www.stvr.sk/x", 0.60, "general_web"),
    ("https://www.pobjeda.me/x", 0.60, "general_web"),
]


def test_an_academic_blog_says_why_it_is_general_web():
    reasoning = classify_web_source("https://ace.edu/blog/x")["reasoning"]
    assert "blog" in reasoning and "academic" in reasoning.lower()


@pytest.mark.parametrize("url, score, category", SITE_TYPE_CHANGES)
def test_site_type_changes(url, score, category):
    result = classify_web_source(url)
    assert (result["credibility_score"], result["category"]) == (score, category)


def test_an_unlisted_host_is_reported_as_not_recognized():
    assert "not recognized" in classify_web_source("https://example.com/x")["reasoning"]


def _real_config():
    return json.loads((Path(__file__).resolve().parents[1] / "app/config/config.json").read_text(encoding="utf-8"))


def test_the_shipped_config_has_no_problems():
    from app.core.domain import validate_domain_config

    assert validate_domain_config(_real_config()) == []


@pytest.mark.parametrize("change, problem", [
    (lambda c: c["categories"]["think_tanks"]["domain_whitelist"].append("bbc.com"), "bbc.com"),
    (lambda c: c["resolution_order"].remove("think_tanks"), "think_tanks"),
    (lambda c: c["categories"]["think_tanks"].update(score=1.5), "score"),
    (lambda c: c["categories"]["think_tanks"]["domain_whitelist"].append("www.example.org"), "www.example.org"),
    (lambda c: c["categories"]["think_tanks"]["domain_whitelist"].append("https://example.org"), "https://example.org"),
    (lambda c: c["categories"]["think_tanks"]["domain_whitelist"].append("Example.org"), "Example.org"),
    (lambda c: c["categories"]["government_public"]["tld_patterns"].append("gov.xx"), "gov.xx"),
    (lambda c: c["categories"]["user_generated"]["url_prefixes"].append("example.org"), "example.org"),
    (lambda c: c["categories"]["think_tanks"].pop("justification"), "justification"),
    (lambda c: c["categories"]["academic_research"]["exclude_path_prefixes"].append("blog"), "blog"),
    (lambda c: c["categories"]["academic_research"]["exclude_subdomains"].append("blog.x"), "blog.x"),
    (lambda c: c.update(default_score=0.5), "default_score"),
])
def test_validation_finds_each_kind_of_problem(change, problem):
    from app.core.domain import validate_domain_config

    config = _real_config()
    change(config)
    problems = validate_domain_config(config)
    assert any(problem in p for p in problems), problems


def test_a_broken_config_file_fails_loudly(tmp_path, monkeypatch):
    from app.core.domain import load_domain_config

    path = tmp_path / "config.json"
    path.write_text('{"categories": {', encoding="utf-8")
    monkeypatch.setenv("METACHECK_CONFIG_PATH", str(path))
    with pytest.raises(RuntimeError, match="config.json"):
        load_domain_config()


def test_config_edits_are_picked_up_without_a_restart(tmp_path, monkeypatch):
    def config(score):
        return {"default_score": 0.6, "resolution_order": ["established_news"], "categories": {
            "established_news": {"score": score, "description": "d", "domain_whitelist": ["example-news.com"]}}}

    path = tmp_path / "config.json"
    path.write_text(json.dumps(config(0.75)), encoding="utf-8")
    monkeypatch.setenv("METACHECK_CONFIG_PATH", str(path))
    assert classify_web_source("https://example-news.com/a")["credibility_score"] == 0.75
    path.write_text(json.dumps(config(0.7)), encoding="utf-8")
    os.utime(path, (os.path.getmtime(path) + 5,) * 2)
    assert classify_web_source("https://example-news.com/a")["credibility_score"] == 0.7
