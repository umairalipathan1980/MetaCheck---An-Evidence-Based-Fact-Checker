"""Replay saved search results through the real workflow and model.

Dev tooling, not part of the app. The three search clients are replaced by the
fixture's saved sources, so prompt changes can be compared on identical
evidence. Everything else runs for real, including the model (paid API calls).

Usage, from backend/:
    python -m evals.replay evals/fixtures/e2e-2026-12-08.json --modes basic comprehensive --repeats 3
"""

import argparse
import asyncio
import contextvars
import json
import statistics
import time
from pathlib import Path
from typing import Dict, List

from app.core import tools, workflow
from app.core.domain import classify_web_source
from app.core.models import ClaimAssessment, Evidence, SearchStatus

_current_claim: contextvars.ContextVar[str] = contextvars.ContextVar("replay_claim", default="")
_TOOLS = {"web_search": "web_search", "wikipedia": "wikipedia", "fact_check": "google_fact_check"}


def load_fixture(path) -> List[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rescored(e: dict) -> Evidence:
    """A saved source, with a web source re-scored by the current domain list."""
    item = Evidence(**e)
    if item.source_type == "web_search":
        score = classify_web_source(item.url, item.source_name, item.snippet)["credibility_score"]
        item = item.model_copy(update={"credibility_score": score})
    return item


def _fake_search(by_claim: Dict[str, List[dict]], source_type: str):
    async def search(*_, **__):
        items = [rescored(e) for e in by_claim.get(_current_claim.get(), []) if e["source_type"] == source_type]
        status = "success" if items else "no_results"
        return items, SearchStatus(tool=_TOOLS[source_type], status=status, results_count=len(items))
    return search


async def replay(fixture: List[dict], mode: str, repeats: int) -> List[dict]:
    """Verify every fixture item `repeats` times; one row per item and repeat.

    The workflow identifies a claim by its text, so items that share a claim
    text (e.g. a weak-evidence copy) run in separate passes, each with its own
    sources. Rows carry the item's id when it has one.
    """
    passes: List[Dict[str, dict]] = []
    batch_limit = int(workflow.load_tool_settings()["verification_scope"][mode]["max_claims_to_verify_per_run"])
    for item in fixture:
        free = next((p for p in passes if item["claim"] not in p and len(p) < batch_limit), None)
        if free is None:
            free = {}
            passes.append(free)
        free[item["claim"]] = item
    by_claim: Dict[str, List[dict]] = {}  # the current pass's sources, read by the fake searches
    patched = [
        (tools.tavily_client, "search_async", "web_search"),
        (tools.wikipedia_client, "search_for_claim_async", "wikipedia"),
        (tools.google_fact_check_client, "search_fact_checks_async", "fact_check"),
    ]
    originals = [(obj, name, getattr(obj, name)) for obj, name, _ in patched]
    runner = workflow.Runner.run
    captured: Dict[str, dict] = {}

    async def run(agent, prompt, context=None, **kw):
        _current_claim.set(context.claim)
        start = time.time()
        result = None
        error = None
        try:
            result = await runner(agent, prompt, context=context, **kw)
            return result
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            output = getattr(result, "final_output", None)
            usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
            assessed = isinstance(output, ClaimAssessment)
            captured[context.claim] = {
                "seconds": round(time.time() - start, 1),
                "output_tokens": getattr(usage, "output_tokens", None) or 0,
                "model_runs": 1,
                "assessment_error": error,
                "judgments": {j.source_id: (j.applies_to_claim, j.stance) for j in output.judgments} if assessed else {},
                "record": {e.url: e.snippet for e in context.inventory},
                "proposed": output.proposed_verdict if assessed else None,
                "proposed_cited": list(output.cited_source_ids) if assessed else [],
                "assessment": output.model_dump(mode="json") if assessed else None,
            }

    rows = []
    try:
        for obj, name, source_type in patched:
            setattr(obj, name, _fake_search(by_claim, source_type))
        workflow.Runner.run = run
        for repeat in range(repeats):
            for items in passes:
                by_claim.clear()
                by_claim.update({claim: item["inventory"] for claim, item in items.items()})
                captured.clear()
                result = await workflow.verify_claims("replay", mode=mode, selected_claim_texts=list(items))
                results = {cr.claim: cr for cr in result.claim_results}
                for claim, item in items.items():
                    cr = results.get(claim)
                    row = {"claim": claim, "mode": mode, "repeat": repeat,
                           "verdict": cr.verdict if cr else None, **captured.get(claim, {})}
                    if "id" in item:
                        row["id"] = item["id"]
                    row["check"] = cr.verdict_check if cr else None
                    row["model_seconds"] = row.get("seconds")
                    row["seconds"] = getattr(cr, "verification_seconds", None) or row.get("seconds")
                    row["result"] = cr.model_dump(mode="json") if cr else None
                    # The model's citations count only when its verdict was the one used
                    row.pop("proposed_cited", None)
                    row["cited"] = list(cr.decisive_source_ids) if cr and row["check"] == "accepted" else []
                    rows.append(row)
    finally:
        workflow.Runner.run = runner
        for obj, name, original in originals:
            setattr(obj, name, original)
    return rows


def agreement(rows_a: List[dict], rows_b: List[dict]) -> float:
    """Share of (claim, source) judgments that match between two sets of runs."""
    same = total = 0
    for a in rows_a:
        for b in rows_b:
            if a is b or (a.get("id"), a["claim"]) != (b.get("id"), b["claim"]):
                continue
            ja, jb = a.get("judgments", {}), b.get("judgments", {})
            for sid in set(ja) & set(jb):
                total += 1
                same += ja[sid] == jb[sid]
    return same / total if total else 1.0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture")
    parser.add_argument("--modes", nargs="+", default=["basic", "comprehensive"])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", help="optional path for the raw rows (JSON)")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    fixture = load_fixture(args.fixture)

    async def run_all():  # one event loop: the OpenAI client's connections belong to it
        return {mode: await replay(fixture, mode, args.repeats) for mode in args.modes}

    rows = asyncio.run(run_all())
    for mode, mode_rows in rows.items():
        times = [r["seconds"] for r in mode_rows if r.get("seconds") is not None]
        tokens = [r["output_tokens"] for r in mode_rows if r.get("output_tokens")]
        print(f"{mode}: median {statistics.median(times):.1f}s per claim, median output tokens "
              f"{statistics.median(tokens) if tokens else 0}, agreement with itself {agreement(mode_rows, mode_rows):.2f}")
    if len(rows) == 2:
        a, b = rows.values()
        print(f"cross-mode agreement {agreement(a, b):.2f}")
    for claim in (item["claim"] for item in fixture):
        print(f"- {claim[:70]}: " + "; ".join(
            f"{mode} " + ",".join(r["verdict"] or "?" for r in mode_rows if r["claim"] == claim)
            for mode, mode_rows in rows.items()))
        for mode, mode_rows in rows.items():
            for r in mode_rows:
                if r["claim"] == claim:
                    marks = " ".join(f"{sid}:{'A' if a else 'x'}/{s[:3]}" for sid, (a, s) in sorted(r.get("judgments", {}).items()))
                    print(f"    {mode[:5]} r{r['repeat']}: {marks}")
    expected = {item["claim"]: item["expect"] for item in fixture if "expect" in item}
    if expected:
        misses = [
            f"{r['mode']} r{r['repeat']} {r['claim'][:50]} {sid}: got {r.get('judgments', {}).get(sid)}, expected {want}"
            for mode_rows in rows.values() for r in mode_rows
            for sid, want in expected.get(r["claim"], {}).items()
            if not (r.get("judgments", {}).get(sid)
                    and r["judgments"][sid][0] == want[0]
                    and (want[1] is None or r["judgments"][sid][1] == want[1]))
        ]
        print("EXPECTATIONS:", "all met" if not misses else f"{len(misses)} missed")
        for miss in misses:
            print("   ", miss)
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
