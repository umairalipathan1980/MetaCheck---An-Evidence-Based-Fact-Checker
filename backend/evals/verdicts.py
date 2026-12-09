"""Verdict sets: capture real evidence once, label it, then score verdicts on it.

Dev tooling, not part of the app. Each fixture item is one claim with its saved
evidence and human labels:

    truth             the real-world answer ("true", "false", "unresolved")
    evidence_verdict  the verdict this saved evidence justifies
    source_labels     applies/stance for every source scoring 0.70 or more

A verdict is judged against the evidence, not the truth: a right answer the
saved sources don't justify counts as an unsupported conclusion.

Usage, from backend/:
    python -m evals.verdicts capture evals/fixtures/verdict-claims-dev.json --out evals/fixtures/verdict-dev.json
    python -m evals.verdicts show evals/fixtures/verdict-dev.json
    python -m evals.verdicts score evals/fixtures/verdict-dev.json --repeats 2 [--method rule|model_checked]
    python -m evals.verdicts compare evals/results/a.json evals/results/b.json
"""

import argparse
import asyncio
import contextlib
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

VERDICTS = ("SUPPORTED", "REFUTED", "INSUFFICIENT_INFORMATION", "CONFLICTING_EVIDENCE")
TRUTHS = ("true", "false", "unresolved")
STANCES = ("supports", "refutes", "neutral", "unclear")
CREDIBLE = 0.70
WRONG = ("flip", "unsupported", "conflicting_one_side")
RESULTS = Path(__file__).resolve().parent / "results"


def load(path) -> List[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data) -> None:
    Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# ============================================================================
# SCORING ONE VERDICT
# ============================================================================

def _side(verdict: str) -> Optional[str]:
    return {"SUPPORTED": "supports", "REFUTED": "refutes"}.get(verdict)


def _backs(label: dict, side: str) -> bool:
    return label["applies"] and label["stance"] == side


def loose_citations(item: dict, cited: Optional[List[str]], verdict: str) -> List[str]:
    """Cited labelled sources that do not back the verdict's side (over-citation)."""
    side, labels = _side(verdict), item.get("source_labels", {})
    if not side:
        return []
    return [sid for sid in cited or [] if sid in labels and not _backs(labels[sid], side)]


def outcome(verdict: str, item: dict, cited: Optional[List[str]] = None) -> str:
    """correct, too_cautious, or one of WRONG.

    A Supported or Refuted verdict with citations is unsupported, even when
    the verdict matches the label, if a cited source is labelled on the other
    side, or if none of its labelled cited sources backs that side. An extra
    citation the labels mark as unclear or not applicable is only counted
    (loose_citations); it does not unsettle a verdict another cited source backs.
    """
    expected = item["evidence_verdict"]
    side = _side(verdict)
    if side and cited:
        labels = item.get("source_labels", {})
        other = "refutes" if side == "supports" else "supports"
        labelled = [labels[sid] for sid in cited if sid in labels]
        if any(_backs(label, other) for label in labelled):
            return "unsupported"
        if labelled and not any(_backs(label, side) for label in labelled):
            return "unsupported"
    if verdict in (expected, *item.get("evidence_acceptable", [])):
        return "correct"
    if verdict == "INSUFFICIENT_INFORMATION":
        return "too_cautious"
    if side and _side(expected) and side != _side(expected):
        return "flip"
    if verdict == "CONFLICTING_EVIDENCE" and _side(expected):
        return "conflicting_one_side"
    return "unsupported"


def needs_review(verdict: str, item: dict, cited: Optional[List[str]] = None) -> bool:
    """A Supported/Refuted verdict that rests partly on an unlabelled source."""
    labels = item.get("source_labels", {})
    return bool(_side(verdict)) and any(sid not in labels for sid in cited or [])


# ============================================================================
# SCORING A RUN
# ============================================================================

def _threshold(repeats: int) -> int:
    """Runs that must go wrong for the claim to count as wrong: 2 of 3, 1 of 2."""
    return max(1, (repeats + 1) // 2)


def claim_status(item: dict, rows: List[dict]) -> str:
    """correct, wrong or too_cautious for one claim over its repeats."""
    results = [outcome(r.get("verdict") or "INSUFFICIENT_INFORMATION", item, r.get("cited")) for r in rows]
    need = _threshold(len(results))
    if sum(r in WRONG for r in results) >= need:
        return "wrong"
    if sum(r == "too_cautious" for r in results) >= need:
        return "too_cautious"
    return "correct"


def _judgment_matches(rows: List[dict], labels: Dict[str, dict]):
    right = total = 0
    for row in rows:
        for sid, label in labels.items():
            judged = row.get("judgments", {}).get(sid)
            if judged is None:
                continue
            applies, stance = judged
            total += 1
            right += applies == label["applies"] and (not label["applies"] or stance == label["stance"])
    return right, total


def _row_of(row: dict, item: dict) -> bool:
    """Rows carry the item id; older saved rows only the claim text."""
    return row["id"] == item.get("id") if "id" in row else row["claim"] == item["claim"]


def summarize(fixture: List[dict], rows: List[dict]) -> dict:
    claims, review, details = {}, [], {}
    right = total = stable = 0
    for item in fixture:
        mine = [r for r in rows if _row_of(r, item)]
        if not mine:
            continue
        claims[item["id"]] = claim_status(item, mine)
        details[item["id"]] = [r.get("verdict") for r in mine]
        if any(needs_review(r.get("verdict") or "", item, r.get("cited")) for r in mine):
            review.append(item["id"])
        r, t = _judgment_matches(mine, item.get("source_labels", {}))
        right, total = right + r, total + t
        stable += len({r.get("verdict") for r in mine}) == 1
    counts = Counter(claims.values())
    times = [r["seconds"] for r in rows if r.get("seconds") is not None]
    return {
        "claims": claims,
        "verdicts": details,
        "correct": counts["correct"],
        "wrong": counts["wrong"],
        "too_cautious": counts["too_cautious"],
        "judgment_accuracy": round(right / total, 3) if total else None,
        "stability": round(stable / len(claims), 3) if claims else None,
        "median_seconds": statistics.median(times) if times else None,
        "needs_review": review,
        "loose_citations": {item["id"]: n for item in fixture
                            if (n := sum(len(loose_citations(item, r.get("cited"), r.get("verdict") or ""))
                                         for r in rows if _row_of(r, item)))},
    }


def regressions(before: dict, after: dict) -> List[str]:
    """Claims right before and wrong after."""
    return [cid for cid, status in before["claims"].items()
            if status == "correct" and after["claims"].get(cid) == "wrong"]


# ============================================================================
# FIXTURE CHECKS
# ============================================================================

def current_score(source: dict) -> float:
    """The score the replay will use: web sources are re-scored with the current domain list."""
    from evals.replay import rescored

    return rescored(source).credibility_score


def check_fixture(fixture: List[dict]) -> List[str]:
    errors = []
    ids = Counter(item.get("id") for item in fixture)
    for item in fixture:
        cid = item.get("id", "?")
        if ids[cid] > 1:
            errors.append(f"{cid}: duplicate id")
        if item.get("truth") not in TRUTHS:
            errors.append(f"{cid}: truth must be one of {TRUTHS}")
        if item.get("evidence_verdict") not in VERDICTS:
            errors.append(f"{cid}: evidence_verdict must be one of {VERDICTS}")
        if any(v not in VERDICTS for v in item.get("evidence_acceptable", [])):
            errors.append(f"{cid}: evidence_acceptable has an unknown verdict")
        if "source_counts" not in item:
            errors.append(f"{cid}: source_counts missing")
        inventory = {e.get("source_id"): e for e in item.get("inventory", [])}
        labels = item.get("source_labels", {})
        for sid, source in inventory.items():
            score = current_score(source)
            if score >= CREDIBLE and sid not in labels:
                errors.append(f"{cid}: {sid} scores {score} and needs a label")
        for sid, label in labels.items():
            if sid not in inventory:
                errors.append(f"{cid}: label for {sid}, which is not in the inventory")
            if not isinstance(label.get("applies"), bool) or label.get("stance") not in STANCES:
                errors.append(f"{cid}: {sid} label needs applies (bool) and a stance from {STANCES}")
    return errors


def all_prompts() -> str:
    """Every instruction text sent to a model, for the leak check."""
    from app.core import agents
    from app.core.constants import EXTRACTION_INSTRUCTIONS

    texts = [EXTRACTION_INSTRUCTIONS]
    for name in dir(agents):
        item = getattr(agents, name)
        instructions = item if name.endswith("_INSTRUCTIONS") and isinstance(item, str) else getattr(item, "instructions", None)
        if isinstance(instructions, str):
            texts.append(instructions)
    return "\n".join(texts)


# ============================================================================
# CAPTURE (real searches, costs Tavily credits)
# ============================================================================

async def capture_claim(claim: str, mode: str = "basic") -> dict:
    from app.core import tools
    from app.core.evidence import ClaimRunContext
    from app.core.models import SearchStatusSummary
    from app.core.tool_settings import load_tool_settings

    settings = load_tool_settings()
    scope = settings["verification_scope"][mode]
    counts = {"web": int(scope["max_web_sources"]), "wikipedia": int(scope["max_wikipedia_sources"]),
              "fact_check": int(scope["max_fact_check_sources"])}
    depth = settings["performance_cost_controls"].get("tavily_search_depth", "basic")
    (web, s1), (wiki, s2), (fact, s3) = await asyncio.gather(
        tools.tavily_client.search_async(claim, max_results=counts["web"], search_depth=depth),
        tools.wikipedia_client.search_for_claim_async(claim, max_results=counts["wikipedia"]),
        tools.google_fact_check_client.search_fact_checks_async(claim, max_results=counts["fact_check"]),
    )
    ctx = ClaimRunContext(claim=claim)
    ctx.add_results(web or [], wiki or [], fact or [],
                    SearchStatusSummary(web_search=s1, wikipedia=s2, google_fact_check=s3))
    return {"source_counts": counts, "inventory": [e.model_dump(mode="json") for e in ctx.inventory]}


async def capture(items: List[dict]) -> List[dict]:
    out = []
    for item in items:
        found = await capture_claim(item["claim"])
        out.append({**item, **found, "evidence_verdict": item.get("evidence_verdict", "INSUFFICIENT_INFORMATION"),
                    "evidence_acceptable": item.get("evidence_acceptable", []),
                    "source_labels": item.get("source_labels", {}), "notes": item.get("notes", "")})
        print(f"captured {item['id']}: {len(found['inventory'])} sources")
    return out


def show(fixture: List[dict], width: int = 260) -> None:
    """Compact view of each claim's credible sources, for labelling."""
    for item in fixture:
        print(f"\n== {item['id']} [{item['truth']}] {item['claim']}")
        for e in item["inventory"]:
            score = current_score(e)
            mark = "*" if score >= CREDIBLE else " "
            label = item.get("source_labels", {}).get(e["source_id"])
            text = " ".join((e.get("snippet") or "").split())[:width]
            print(f" {mark}{e['source_id']} {score:.2f} {e['source_type'][:4]} "
                  f"{e['source_name'][:50]} | {e['url'][:70]}" + (f" LABEL={label}" if label else ""))
            if mark == "*":
                print(f"     {text}")


# ============================================================================
# SCORE (replays saved evidence through the real workflow and model)
# ============================================================================

@contextlib.contextmanager
def verdict_method(method: str):
    """Run the workflow with this verdict method (patched where the workflow reads settings)."""
    import copy

    from app.core import workflow

    original = workflow.load_tool_settings

    def with_method():
        settings = copy.deepcopy(original())
        settings.setdefault("performance_cost_controls", {})["verdict_method"] = method
        return settings

    workflow.load_tool_settings = with_method
    try:
        yield
    finally:
        workflow.load_tool_settings = original


def score(fixture: List[dict], repeats: int, mode: str = "basic", method: str = "rule") -> dict:
    from evals.replay import replay

    with verdict_method(method):
        rows = asyncio.run(replay(fixture, mode, repeats))
    return {"method": method, "mode": mode, "repeats": repeats, "rows": rows,
            "summary": summarize(fixture, rows)}


def _print_summary(summary: dict) -> None:
    keys = ("correct", "wrong", "too_cautious", "judgment_accuracy", "stability", "median_seconds", "needs_review")
    print(", ".join(f"{k}={summary[k]}" for k in keys))
    for cid, status in summary["claims"].items():
        print(f"  {cid}: {status:13} {summary['verdicts'][cid]}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("claims")
    cap.add_argument("--out", required=True)
    sh = sub.add_parser("show")
    sh.add_argument("fixture")
    sc = sub.add_parser("score")
    sc.add_argument("fixture")
    sc.add_argument("--repeats", type=int, default=3)
    sc.add_argument("--mode", default="basic")
    sc.add_argument("--method", default="rule", choices=["rule", "model_checked", "model_guided"])
    sc.add_argument("--label", default="")
    cmp = sub.add_parser("compare")
    cmp.add_argument("before")
    cmp.add_argument("after")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    if args.command == "capture":
        save(args.out, asyncio.run(capture(load(args.claims))))
    elif args.command == "show":
        show(load(args.fixture))
    elif args.command == "score":
        fixture = load(args.fixture)
        errors = check_fixture(fixture)
        if errors:
            raise SystemExit("fixture errors:\n" + "\n".join(errors))
        result = score(fixture, args.repeats, args.mode, args.method)
        _print_summary(result["summary"])
        RESULTS.mkdir(exist_ok=True)
        name = f"{Path(args.fixture).stem}-{args.method}{'-' + args.label if args.label else ''}.json"
        save(RESULTS / name, result)
        print(f"saved {RESULTS / name}")
    elif args.command == "compare":
        before, after = load(args.before)["summary"], load(args.after)["summary"]
        lost = regressions(before, after)
        gained = [c for c, s in after["claims"].items() if s == "correct" and before["claims"].get(c) != "correct"]
        print(f"before: correct {before['correct']}, wrong {before['wrong']}, too cautious {before['too_cautious']}")
        print(f"after:  correct {after['correct']}, wrong {after['wrong']}, too cautious {after['too_cautious']}")
        print(f"regressions (right -> wrong): {lost or 'none'}")
        print(f"newly correct: {gained or 'none'}")


if __name__ == "__main__":
    main()
