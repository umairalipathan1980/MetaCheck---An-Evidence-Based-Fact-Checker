"""
Which publication a source is, and which version of it.

Used only for counting: copies of one paper (a journal page, its PMC copy, a
repository upload) must count as one source. Identity comes from the source's
own URL and title. DOIs found in an excerpt are ignored, because excerpts can
include reference lists, and nothing is looked up online.
"""

import re
from typing import Set
from urllib.parse import unquote, urlsplit

from app.core.models import Evidence

_DOI = re.compile(r"10\.\d{4,9}/[^\s?#\"'<>]+")
_DOI_TAIL = re.compile(r"(/(full|abstract|pdf|epdf|fulltext|html|summary))+$|\.pdf$|[.,;)]+$")
_PMC = re.compile(r"/(?:pmc/)?articles/(pmc\d+)", re.I)
_PUBMED = re.compile(r"^/(\d{5,9})/?$")
_TITLE_SPLIT = re.compile(r"\s+[|–—-]\s+")
_STOP = {"a", "an", "and", "the", "of", "in", "on", "for", "to", "with", "by", "at", "or", "from", "as", "is"}
MIN_TITLE_WORDS = 6

PREPRINT_HOSTS = ("arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com", "researchsquare.com", "preprints.org")
# Only a source's own preprint label counts (medRxiv/bioRxiv and PMC banner
# wording). Text that merely mentions unreviewed work, e.g. "we excluded
# trials that had not been peer reviewed", is not a label.
_PREPRINT_TEXT = re.compile(r"\bthis (article|paper|manuscript|study|work) is a preprint\b|\bthis is a preprint\b"
                            r"|\bhas not been certified by peer review\b", re.I)
_PREPRINT_TITLE = re.compile(r"\[preprint\]|\(preprint\)|\bpreprint$", re.I)
_MANUSCRIPT = re.compile(r"\b(author|accepted) manuscript\b|\bauthor accepted manuscript\b", re.I)

# Hosts that publish or mirror scholarly papers; only these can be matched by title.
_SCHOLARLY_EXTRA = ("ncbi.nlm.nih.gov", "semanticscholar.org", "europepmc.org", "doi.org")
_SCHOLARLY_CATEGORIES = ("scientific_journals", "preprints", "repositories", "pmc_archive")


def _host(url: str) -> str:
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


def _on(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def is_scholarly_host(url: str) -> bool:
    from app.core.domain import load_domain_config

    host = _host(url)
    if _on(host, _SCHOLARLY_EXTRA):
        return True
    categories = load_domain_config().get("categories", {})
    return any(_on(host, categories.get(c, {}).get("domain_whitelist", [])) for c in _SCHOLARLY_CATEGORIES)


def _url_doi(url: str) -> str:
    """The DOI in the source's own URL (publisher path or doi.org link), if any."""
    path = unquote(urlsplit(url or "").path)
    found = _DOI.search(path)
    if not found:
        return ""
    doi = found.group(0).lower()
    previous = None
    while previous != doi:
        previous, doi = doi, _DOI_TAIL.sub("", doi)
    return doi


def title_key(title: str) -> str:
    """Normalized title, without a site name before or after it; "" if too short to identify a work."""
    parts = [p for p in _TITLE_SPLIT.split(title or "") if p.strip()]
    main = max(parts, key=len) if parts else ""
    words = re.findall(r"[a-z0-9]+", main.casefold())
    content = [w for w in words if w not in _STOP]
    return " ".join(words) if len(content) >= MIN_TITLE_WORDS else ""


def work_keys(e: Evidence) -> Set[str]:
    """Identifiers of the work a web source presents. Empty when unknown."""
    if e.source_type != "web_search" or not e.url:
        return set()
    keys = set()
    doi = _url_doi(e.url)
    if doi:
        keys.add(f"doi:{doi}")
    host, path = _host(e.url), urlsplit(e.url).path
    if _on(host, ("ncbi.nlm.nih.gov",)):
        pmc = _PMC.search(path)
        if pmc:
            keys.add(f"pmc:{pmc.group(1).lower()}")
        if host.startswith("pubmed."):
            pmid = _PUBMED.match(path)
            if pmid:
                keys.add(f"pmid:{pmid.group(1)}")
    if is_scholarly_host(e.url):
        title = title_key(e.source_name)
        if title:
            keys.add(f"title:{title}")
    return keys


def same_work(a: Evidence, b: Evidence) -> bool:
    return bool(work_keys(a) & work_keys(b))


def publication_version(url: str, title: str = "", snippet: str = "") -> str:
    """preprint, accepted_manuscript, published or unknown."""
    host = _host(url)
    if _on(host, PREPRINT_HOSTS):
        return "preprint"
    if not is_scholarly_host(url):
        return "unknown"
    if _PREPRINT_TITLE.search(title or "") or _PREPRINT_TEXT.search(snippet or ""):
        return "preprint"
    if _MANUSCRIPT.search(snippet or "") or _MANUSCRIPT.search(title or ""):
        return "accepted_manuscript"
    from app.core.domain import load_domain_config

    journals = load_domain_config().get("categories", {}).get("scientific_journals", {}).get("domain_whitelist", [])
    if _on(host, journals) and not host.startswith("pubmed."):
        return "published"
    return "unknown"
