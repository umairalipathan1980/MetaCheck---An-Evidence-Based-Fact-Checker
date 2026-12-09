"""
MetaCheck Domain Classification

Fast domain-based credibility assessment using config.json.
"""

import os
import re
import json
from typing import Dict, List
from urllib.parse import urlparse

from agents import function_tool

from app.core.models import DomainClassification


# ============================================================================
# CONFIGURATION LOADING
# ============================================================================

_DEFAULT_CONFIG = {"default_score": 0.6, "categories": {}, "resolution_order": []}
# Parsed config per path, reused until the file's modification time changes
_cache: Dict[str, tuple] = {}


def load_domain_config() -> Dict:
    """Load domain classification config from config.json.

    The parsed file is cached and re-read only when it changes, so edits apply
    without a restart. A file that exists but cannot be parsed raises an error:
    silently scoring every source 0.60 would change verdicts unnoticed.
    """
    for path in _config_candidates():
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        cached = _cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            with open(path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Domain config {path} (config.json) could not be read: {exc}") from exc
        for problem in validate_domain_config(config):
            print(f"Warning: domain config {path}: {problem}")
        _cache[path] = (mtime, config)
        return config

    print("Warning: config.json not found, using defaults")
    return _DEFAULT_CONFIG


def _config_candidates():
    """Explicit override, then the app's config folder, then this folder, then the CWD."""
    candidates = []
    env_path = os.getenv("METACHECK_CONFIG_PATH")
    if env_path:
        candidates.append(env_path)

    # Path relative to this file
    try:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        # Config is in ../config/config.json relative to this file
        candidates.append(os.path.join(base_dir, "..", "config", "config.json"))
        # Also check same directory (for backward compatibility)
        candidates.append(os.path.join(base_dir, "config.json"))
    except Exception:
        pass

    # Fallback to working directory
    candidates.append("config.json")
    return candidates


_REQUIRED_FIELDS = ("description", "score", "justification", "limitations")
_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def validate_domain_config(config: Dict) -> List[str]:
    """Problems in a domain config, each as one readable line ([] when none).

    Checks that every category is ordered and complete, scores are 0-1, the
    general_web score equals default_score, entries are bare lowercase
    hostnames (no scheme, no "www.", no path), patterns start with ".", URL
    prefixes have a path, exclusions are paths or single labels, and no
    hostname is listed in two categories.
    """
    problems = []
    categories = config.get("categories", {})
    order = config.get("resolution_order", [])
    for key in categories:
        if key not in order:
            problems.append(f"category '{key}' is missing from resolution_order, so it never matches")
    for key in order:
        if key not in categories:
            problems.append(f"resolution_order names '{key}', which is not a category")
    general = categories.get("general_web", {}).get("score")
    if general is not None and general != config.get("default_score"):
        problems.append(f"default_score {config.get('default_score')} differs from general_web's score {general}")

    seen: Dict[str, str] = {}
    for key, category in categories.items():
        for field_name in _REQUIRED_FIELDS:
            if field_name not in category:
                problems.append(f"category '{key}' has no {field_name}")
        score = category.get("score")
        if not isinstance(score, (int, float)) or not 0 <= score <= 1:
            problems.append(f"category '{key}' has score {score!r}; it must be a number from 0 to 1")
        for host in category.get("domain_whitelist", []):
            if not _DOMAIN.match(host) or host.startswith("www."):
                problems.append(f"'{host}' in '{key}' must be a bare lowercase hostname (no scheme, www. or path)")
            if host in seen and seen[host] != key:
                problems.append(f"'{host}' is listed in both '{seen[host]}' and '{key}'")
            seen.setdefault(host, key)
        for field_name in ("tld_patterns", "subdomain_suffixes"):
            for pattern in category.get(field_name, []):
                if not pattern.startswith(".") or pattern != pattern.lower():
                    problems.append(f"'{pattern}' in {key}.{field_name} must be lowercase and start with '.'")
        for prefix in category.get("url_prefixes", []):
            host, _, path = prefix.partition("/")
            if not path or not _DOMAIN.match(host) or host.startswith("www."):
                problems.append(f"'{prefix}' in {key}.url_prefixes must be a bare hostname followed by a path")
        for prefix in category.get("exclude_path_prefixes", []):
            if not prefix.startswith("/") or prefix != prefix.lower():
                problems.append(f"'{prefix}' in {key}.exclude_path_prefixes must be a lowercase path starting with '/'")
        for label in category.get("exclude_subdomains", []):
            if not re.fullmatch(r"[a-z0-9-]+", label):
                problems.append(f"'{label}' in {key}.exclude_subdomains must be one lowercase label, without dots")
    return problems


# ============================================================================
# DOMAIN CLASSIFICATION
# ============================================================================

def is_wikipedia_url(url: str) -> bool:
    """True for any Wikipedia edition or mobile host, e.g. fi.wikipedia.org, en.m.wikipedia.org."""
    host = (urlparse(url).hostname or "").lower()
    return host == "wikipedia.org" or host.endswith(".wikipedia.org")


def _category_result(config: Dict, key: str, reasoning: str) -> Dict:
    category = config.get("categories", {}).get(key, {})
    return {
        'credibility_score': category.get('score', config.get('default_score', 0.6)),
        'category': key,
        'description': category.get('description', key),
        'reasoning': reasoning,
        'justification': category.get('justification', ''),
        'limitations': category.get('limitations', ''),
    }


def classify_web_source(url: str, title: str = "", snippet: str = "") -> Dict:
    """Credibility of a web source: its host, adjusted for the publication version.

    A preprint gets the preprint score wherever it is hosted (including PMC);
    an accepted manuscript or published version keeps its host's score. PMC
    copies reached through the older ncbi.nlm.nih.gov/pmc/ path count as PMC.
    """
    from app.core.publication import publication_version

    result = _classify_host(url)
    config = load_domain_config()
    parts = urlparse(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    if host == "ncbi.nlm.nih.gov" and parts.path.lower().startswith("/pmc/"):
        result = _category_result(config, "pmc_archive", f"'{host}{parts.path[:5]}' is a PubMed Central copy")
    if result['category'] != 'preprints' and publication_version(url, title, snippet) == "preprint":
        result = _category_result(config, "preprints",
                                  f"Domain '{host}' hosts this article as a preprint (not peer reviewed)")
    return result


def _classify_host(url: str) -> Dict:
    """
    Fast domain-based credibility assessment using config.json.

    Args:
        url: Source URL
        title: Article title (optional, for context)
        snippet: Article snippet (optional, for context)

    Returns:
        {
            'credibility_score': float (0.50-0.85),
            'category': str,
            'description': str,
            'reasoning': str,
            'justification': str,
            'limitations': str
        }
    """
    config = load_domain_config()

    # Parse URL
    try:
        # hostname drops any port and user info ("user@who.int:443" -> "who.int")
        parsed = urlparse(url)
        domain = (parsed.hostname or "").lower().removeprefix("www.")
        path = parsed.path.lower()
        if not domain:
            raise ValueError("no hostname")
    except Exception:
        # Invalid URL, return default
        return {
            'credibility_score': config.get('default_score', 0.6),
            'category': 'general_web',
            'description': 'General web source (invalid URL)',
            'reasoning': 'Could not parse URL; using default credibility',
            'justification': 'Standard web content with variable editorial oversight',
            'limitations': 'Quality and accuracy varies widely; no systematic fact-checking'
        }

    # Check categories in resolution order
    categories = config.get('categories', {})
    resolution_order = config.get('resolution_order', [])

    ordered = [(key, categories[key]) for key in resolution_order if key in categories]

    # URL prefixes ("host/section") single out one section of a site; they are the
    # most specific entries, so they win. The path must match whole segments.
    for category_key, category in ordered:
        for prefix in category.get('url_prefixes', []):
            host, _, section = prefix.lower().partition('/')
            section = '/' + section.strip('/')
            on_host = domain == host or domain.endswith('.' + host)
            if on_host and (path == section or path.startswith(section + '/')):
                return {
                    'credibility_score': category['score'],
                    'category': category_key,
                    'description': category['description'],
                    'reasoning': f"'{domain}{section}' identified as {category['description']}",
                    'justification': category.get('justification', 'Source matches a known site section'),
                    'limitations': category.get('limitations', 'Assessment based on the site section only'),
                }

    # Some categories leave out parts of a matching site (blogs and personal pages
    # on academic sites). Such a category is skipped, and the reason kept.
    skipped = []

    def covers(category: Dict) -> bool:
        part = _excluded_part(category, domain, path)
        if part:
            skipped.append(f"{part} on {category['description'].lower()} sites are scored as general web")
        return not part

    # Whitelists match the host or a parent made of whole labels
    # (data.who.int -> who.int, never notwho.int). The most specific level wins.
    labels = domain.split('.')
    for level in range(len(labels) - 1):
        candidate = '.'.join(labels[level:])
        for category_key, category in ordered:
            if candidate in category.get('domain_whitelist', []) and covers(category):
                return {
                    'credibility_score': category['score'],
                    'category': category_key,
                    'description': category['description'],
                    'reasoning': f"Domain '{domain}' identified as {category['description']}",
                    'justification': category.get('justification', 'Source matches known credible domain'),
                    'limitations': category.get('limitations', 'Assessment based on domain reputation only')
                }

    for category_key, category in ordered:
        # Check subdomain suffixes (e.g., .github.io, .wordpress.com)
        subdomain_suffixes = category.get('subdomain_suffixes', [])
        for suffix in subdomain_suffixes:
            if domain.endswith(suffix) and covers(category):
                return {
                    'credibility_score': category['score'],
                    'category': category_key,
                    'description': category['description'],
                    'reasoning': f"Domain '{domain}' matches pattern '{suffix}' for {category['description']}",
                    'justification': category.get('justification', 'Source matches known pattern'),
                    'limitations': category.get('limitations', 'Assessment based on domain pattern only')
                }

        # Check TLD patterns (e.g., .gov, .edu, .ac.uk)
        tld_patterns = category.get('tld_patterns', [])
        for tld in tld_patterns:
            if domain.endswith(tld) and covers(category):
                return {
                    'credibility_score': category['score'],
                    'category': category_key,
                    'description': category['description'],
                    'reasoning': f"Domain '{domain}' has TLD '{tld}' indicating {category['description']}",
                    'justification': category.get('justification', 'TLD indicates institutional source'),
                    'limitations': category.get('limitations', 'Assessment based on domain type only')
                }

    # No match found, use default
    default_score = config.get('default_score', 0.6)
    general_cat = categories.get('general_web', {})
    reasoning = (f"'{domain}{path}': {skipped[0]}" if skipped
                 else f"Domain '{domain}' not recognized; using default credibility assessment")

    return {
        'credibility_score': default_score,
        'category': 'general_web',
        'description': general_cat.get('description', 'General web source'),
        'reasoning': reasoning,
        'justification': general_cat.get('justification', 'Standard web content with variable editorial oversight'),
        'limitations': general_cat.get('limitations', 'Quality varies widely; no systematic fact-checking; author credentials unknown')
    }


def _path_matches(path: str, prefix: str) -> bool:
    """Whole path segments ('/blog' matches '/blog/x', not '/blogging'); a prefix
    ending in '~' matches any segment starting with it ('/~' matches '/~smith')."""
    if prefix.endswith('~'):
        return path.startswith(prefix)
    prefix = prefix.rstrip('/')
    return path == prefix or path.startswith(prefix + '/')


def _excluded_part(category: Dict, domain: str, path: str) -> str:
    """The part of the site this category leaves out, described, or '' when it covers the URL."""
    first_label = domain.split('.')[0]
    if first_label in category.get('exclude_subdomains', []) and domain.count('.') >= 2:
        return f"'{first_label}.' subdomains"
    for prefix in category.get('exclude_path_prefixes', []):
        if _path_matches(path, prefix.lower()):
            return f"'{prefix}' pages"
    return ''


# ============================================================================
# DOMAIN CLASSIFICATION TOOL (for orchestrator)
# ============================================================================

@function_tool
def domain_classification_tool(url: str) -> DomainClassification:
    """
    Classify a web domain's credibility using config.json.

    Args:
        url: The web source URL to classify

    Returns:
        DomainClassification with credibility score and reasoning
    """
    result = classify_web_source(url)
    return DomainClassification(**result)
