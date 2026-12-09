"""Score claim extraction against a labelled test set.

Dev tooling, not part of the app. Runs the real claim extractor several times
per text (paid API calls) and checks which claims came out, how faithfully,
and how stable the default selection is.

Fixture format (JSON list), one item per text:
    {"id", "text",
     "expected":  [{"id", "keys": [...], "must": [...]}],  # must be extracted
     "forbidden": [{"id", "keys": [...]}],                 # must not be extracted
     "optional":  [{"id", "keys": [...]}]}                 # either is acceptable
A claim matches an entry when every key matches and no "not" key does; a key
may list alternatives separated by "|". "must" lists qualifiers the claim has
to keep.

Usage, from backend/:
    python -m evals.extraction evals/fixtures/extraction-dev.json --runs 5 --limit 3
"""

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Dict, List

STRENGTHENERS = ("proven", "always", "never", "definitely", "directly", "all", "every",
                 "certainly", "guaranteed", "only")
_STOP = {"that", "this", "with", "have", "from", "were", "been", "than", "they", "their", "there",
         "which", "about", "into", "also", "more", "most", "some", "such", "when", "what", "while",
         "will", "would", "does", "over", "only", "even", "though", "said", "according"}
TRACEABLE = 0.75  # share of a claim's content words that must occur in the text


def _norm(text: str) -> str:
    text = (text or "").translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                                                 "–": "-", "—": "-", " ": " "}))
    return " ".join(text.casefold().split())


def _has(text: str, group: str) -> bool:
    return any(alt and alt in text for alt in (_norm(a) for a in group.split("|")))


def _matches(text: str, entry: dict) -> bool:
    """Every key present and no "not" key (which tells a resolved reference apart from its referent)."""
    return (all(_has(text, key) for key in entry["keys"])
            and not any(_has(text, key) for key in entry.get("not", [])))


def _words(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9%]+", _norm(text)) if len(w) >= 4 and w not in _STOP]


def _traceable(claim: str, source: str) -> bool:
    words = _words(claim)
    if not words:
        return True
    present = set(re.findall(r"[a-z0-9%]+", _norm(source)))
    return sum(w in present for w in words) / len(words) >= TRACEABLE


def score_run(item: dict, claims: List[dict]) -> dict:
    """Score one extraction run of one text."""
    source = _norm(item["text"])
    source_words = set(re.findall(r"[a-z]+", source))
    expected = item.get("expected", [])
    first_claim_for: Dict[str, str] = {}
    hits: Dict[str, int] = {}
    labels, merged, forbidden, optional, untraceable, strengthened = [], [], [], [], [], []
    source_not_in_text: List[str] = []

    for c in claims:
        text = _norm(c["text"])
        ids = [e["id"] for e in expected if _matches(text, e)]
        for i in ids:
            hits[i] = hits.get(i, 0) + 1
            first_claim_for.setdefault(i, text)
        if len(ids) > 1:
            merged.append(ids)
        bad = [f["id"] for f in item.get("forbidden", []) if _matches(text, f)]
        forbidden += bad
        opt = [o["id"] for o in item.get("optional", []) if _matches(text, o)]
        optional += opt
        if not _traceable(c["text"], item["text"]):
            untraceable.append(c["text"])
        if c.get("source_sentence") and _norm(c["source_sentence"]).rstrip(".") not in source:
            source_not_in_text.append(c["source_sentence"])
        for word in STRENGTHENERS:
            if re.search(rf"\b{word}\b", text) and word not in source_words:
                strengthened.append((ids[0] if ids else c["text"], word))
        labels.append(ids[0] if ids else (bad[0] if bad else (opt[0] if opt else "other")))

    qualifier_lost = [(e["id"], m) for e in expected if e["id"] in first_claim_for
                      for m in e.get("must", []) if not _has(first_claim_for[e["id"]], m)]
    return {
        "claims": claims,
        "labels": labels,
        "matched": [e["id"] for e in expected if e["id"] in hits],
        "missing": [e["id"] for e in expected if e["id"] not in hits],
        "duplicates": [e["id"] for e in expected if hits.get(e["id"], 0) > 1],
        "merged": merged,
        "forbidden": forbidden,
        "optional": optional,
        "untraceable": untraceable,
        "source_not_in_text": source_not_in_text,
        "strengthened": strengthened,
        "qualifier_lost": qualifier_lost,
    }


def default_selection(claims: List[dict], limit: int, rule: str) -> List[int]:
    """Indices pre-selected for verification: the first N, or the app's rule:
    the N highest-scoring claims above the lower-priority cutoff (ties keep text order).
    Returned in text order."""
    if rule == "first":
        return list(range(min(limit, len(claims))))
    from app.core.tool_settings import load_tool_settings
    from app.services.metacheck_service import priority_selection  # the app's own rule

    cutoff = load_tool_settings()["verification_scope"]["basic"]["low_priority_max"]  # extraction runs in basic mode
    return priority_selection([c.get("worthiness_score", 0) for c in claims], limit, min_score=cutoff)


def summarize(item: dict, runs: List[dict], limit: int, rule: str) -> dict:
    """Combine several runs of one text."""
    ids = [e["id"] for e in item.get("expected", [])]
    found = [set(r["matched"]) for r in runs]
    selections = [tuple(sorted(r["labels"][i] for i in default_selection(r["claims"], limit, rule)))
                  for r in runs]
    n = len(runs)
    return {
        "id": item["id"],
        "counts": [len(r["claims"]) for r in runs],
        "recall": round(sum(len(f) for f in found) / (len(ids) * n), 2) if ids else 1.0,
        "always": [i for i in ids if all(i in f for f in found)],
        "sometimes": [i for i in ids if any(i in f for f in found) and not all(i in f for f in found)],
        "never": [i for i in ids if not any(i in f for f in found)],
        "forbidden": sum(len(r["forbidden"]) for r in runs),
        "untraceable": sum(len(r["untraceable"]) for r in runs),
        "source_not_in_text": sum(len(r.get("source_not_in_text", [])) for r in runs),
        "strengthened": sum(len(r["strengthened"]) for r in runs),
        "qualifier_lost": sum(len(r["qualifier_lost"]) for r in runs),
        "merged": sum(len(r["merged"]) for r in runs),
        "duplicates": sum(len(r["duplicates"]) for r in runs),
        "selection_stable": len(set(selections)) == 1,
        "selections": sorted(set(selections)),
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("fixtures", nargs="+")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--limit", type=int, default=3, help="verification limit for the default selection")
    parser.add_argument("--rule", choices=["first", "priority"], default="first")
    parser.add_argument("--out", help="optional path for raw claims and scores (JSON)")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    from app.services.metacheck_service import run_claim_extraction

    async def extract_all(items):
        async def one(text):
            result = await run_claim_extraction(text)
            return [c.model_dump(mode="json", exclude={"extracted_at"}) for c in result.claims]
        return await asyncio.gather(*[asyncio.gather(*[one(i["text"]) for _ in range(args.runs)])
                                      for i in items])

    fixtures = {path: json.loads(Path(path).read_text(encoding="utf-8")) for path in args.fixtures}

    async def run_all():  # one event loop: the OpenAI client's connections belong to it
        return [await extract_all(items) for items in fixtures.values()]

    report = {}
    for (path, items), outputs in zip(fixtures.items(), asyncio.run(run_all())):
        rows = []
        for item, claim_runs in zip(items, outputs):
            runs = [score_run(item, claims) for claims in claim_runs]
            rows.append({**summarize(item, runs, args.limit, args.rule), "runs": runs})
        report[path] = rows
        n_expected = sum(len(i["expected"]) for i in items)
        always = sum(len(r["always"]) for r in rows)
        print(f"\n=== {Path(path).name}: {len(items)} texts, {n_expected} expected claims, {args.runs} runs each")
        print(f"recall {sum(r['recall'] * len(i['expected']) for r, i in zip(rows, items)) / n_expected:.2f} | "
              f"always extracted {always}/{n_expected} | "
              + " | ".join(f"{k} {sum(r[k] for r in rows)}" for k in
                           ("forbidden", "untraceable", "source_not_in_text", "strengthened", "qualifier_lost", "merged", "duplicates"))
              + f" | selection stable {sum(r['selection_stable'] for r in rows)}/{len(rows)}")
        for r in rows:
            print(f"- {r['id']:14} counts {r['counts']} recall {r['recall']:.2f} never {r['never']} "
                  f"sometimes {r['sometimes']} forbidden {r['forbidden']} untraceable {r['untraceable']} source_not_in_text {r['source_not_in_text']} "
                  f"strengthened {r['strengthened']} qualifier_lost {r['qualifier_lost']} merged {r['merged']} "
                  f"selection {'stable' if r['selection_stable'] else 'VARIES'}")
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
