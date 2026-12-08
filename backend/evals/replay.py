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
from app.core.models import ClaimAssessment, Evidence, SearchStatus

_current_claim: contextvars.ContextVar[str] = contextvars.ContextVar("replay_claim", default="")
_TOOLS = {"web_search": "web_search", "wikipedia": "wikipedia", "fact_check": "google_fact_check"}


def load_fixture(path) -> List[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _fake_search(by_claim: Dict[str, List[dict]], source_type: str):
    async def search(*_, **__):
        items = [Evidence(**e) for e in by_claim.get(_current_claim.get(), []) if e["source_type"] == source_type]
        status = "success" if items else "no_results"
        return items, SearchStatus(tool=_TOOLS[source_type], status=status, results_count=len(items))
    return search


async def replay(fixture: List[dict], mode: str, repeats: int) -> List[dict]:
    """Verify every fixture claim `repeats` times; one row per claim and repeat."""
    by_claim = {item["claim"]: item["inventory"] for item in fixture}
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
        result = await runner(agent, prompt, context=context, **kw)
        output = getattr(result, "final_output", None)
        usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
        captured[context.claim] = {
            "seconds": round(time.time() - start, 1),
            "output_tokens": getattr(usage, "output_tokens", None),
            "judgments": {j.source_id: (j.applies_to_claim, j.stance) for j in output.judgments}
            if isinstance(output, ClaimAssessment) else {},
            "record": {e.url: e.snippet for e in context.inventory},
        }
        return result

    rows = []
    try:
        for obj, name, source_type in patched:
            setattr(obj, name, _fake_search(by_claim, source_type))
        workflow.Runner.run = run
        for repeat in range(repeats):
            captured.clear()
            result = await workflow.verify_claims("replay", mode=mode, selected_claim_texts=list(by_claim))
            verdicts = {cr.claim: cr.verdict for cr in result.claim_results}
            for claim in by_claim:
                rows.append({"claim": claim, "mode": mode, "repeat": repeat,
                             "verdict": verdicts.get(claim), **captured.get(claim, {})})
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
            if a is b or a["claim"] != b["claim"]:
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
