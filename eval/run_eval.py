"""Evaluation runner: runs every query in eval/testset.json through the agent and appends one row per case to
eval/results.csv, then writes eval/summary.md (one line per run) for the submission.

Metrics per case:
- valid_call_share   share of tool calls whose arguments passed validation (JSON + Pydantic)
- criteria_jaccard   overlap of chosen vs. expected features: |A and B| / |A or B|, 0..1
- direction_match    share of shared features with the expected direction (higher/lower is better)
- weight_agreement   1 - half the L1 distance between normalised weight vectors, 0..1 (1 = identical)
- answered           final answer given and score_areas succeeded at least once
plus latency, model calls, tokens and cost.

Compare models by changing only the model:  python eval/run_eval.py --model <id>
Until the geo data is merged, point to a copy:  python eval/run_eval.py --data-dir <folder with */features.csv>
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `import agent` works from eval/

import agent  # noqa: E402
import config  # noqa: E402
import tools  # noqa: E402

EVAL_DIR = Path(__file__).parent
TESTSET_PATH = EVAL_DIR / "testset.json"
RESULTS_PATH = EVAL_DIR / "results.csv"
SUMMARY_PATH = EVAL_DIR / "summary.md"

INVALID_ARG_ERRORS = ("Invalid arguments", "Unknown tool")


def load_testset(path: Path = TESTSET_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def prompt_version() -> str:
    """Version tag from the first line of the system prompt (e.g. 'v0.3')."""
    first = (config.PROMPTS_DIR / "system_prompt.md").read_text(encoding="utf-8").splitlines()[0]
    match = re.search(r"version:\s*([\w.]+)", first)
    return match.group(1).rstrip(".") if match else "unknown"


def normalise(weights: dict[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    return {k: v / total for k, v in weights.items()} if total else {}


def criteria_jaccard(expected: set[str], actual: set[str]) -> float:
    union = expected | actual
    return len(expected & actual) / len(union) if union else 1.0


def direction_match(expected: dict[str, str], actual: dict[str, str]) -> float | None:
    shared = expected.keys() & actual.keys()
    return sum(expected[f] == actual[f] for f in shared) / len(shared) if shared else None


def weight_agreement(expected: dict[str, float], actual: dict[str, float]) -> float:
    e, a = normalise(expected), normalise(actual)
    l1 = sum(abs(e.get(f, 0) - a.get(f, 0)) for f in e.keys() | a.keys())
    return 1 - l1 / 2


def chosen_criteria(trace: list[dict]) -> list[dict]:
    """Criteria of the last successful score_areas call (what the ranking was actually based on)."""
    calls = [t for t in trace if t["tool"] == "score_areas" and t["ok"] and isinstance(t["arguments"], dict)]
    return calls[-1]["arguments"].get("criteria", []) if calls else []


def evaluate_case(case: dict, model_id: str, runner=None) -> dict:
    """Run one test case. `runner` defaults to agent.run_agent; baseline_closed.py passes its own."""
    row = {"case_id": case["id"], "model": model_id}
    runner = runner or agent.run_agent
    try:
        result = runner(case["query"], model_id=model_id)
    except Exception as exc:  # API error, timeout, ...: record it and keep going
        return {**row, "error": f"{type(exc).__name__}: {exc}"[:300], "answered": False}

    trace = result.trace
    invalid = [t for t in trace if str(t["result"].get("error", "")).startswith(INVALID_ARG_ERRORS)]
    n_invalid = len(invalid)
    chosen = chosen_criteria(trace)
    expected = case["expected_criteria"]

    exp_w = {c["feature"]: c["weight"] for c in expected}
    act_w = {c["feature"]: c["weight"] for c in chosen}
    exp_d = {c["feature"]: c["direction"] for c in expected}
    act_d = {c["feature"]: c["direction"] for c in chosen}

    return {
        **row,
        "answered": bool(chosen) and not result.stopped_early,
        "tool_calls": len(trace),
        "valid_call_share": round((len(trace) - n_invalid) / len(trace), 3) if trace else None,
        "criteria_jaccard": round(criteria_jaccard(set(exp_w), set(act_w)), 3) if chosen else 0.0,
        "direction_match": direction_match(exp_d, act_d),
        "weight_agreement": round(weight_agreement(exp_w, act_w), 3) if chosen else 0.0,
        "latency_s": round(result.latency_s, 2),
        "model_calls": result.model_calls,
        "photos": len(result.images),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "cached_tokens": result.cached_tokens,
        "cost_usd": round(result.cost_usd, 6) if result.cost_usd is not None else None,
        "chosen_criteria": json.dumps({f: [act_d[f], round(w, 3)] for f, w in normalise(act_w).items()}),
        "invalid_call_errors": json.dumps(
            [f"{t['tool']}: {t['result'].get('details', t['result']['error'])}" for t in invalid], ensure_ascii=False
        ),
        "error": "",
    }


def write_results(rows: list[dict], path: Path = RESULTS_PATH) -> pd.DataFrame:
    """Append this run's rows to the results file (older runs are kept for before/after comparisons)."""
    new = pd.DataFrame(rows)
    combined = pd.concat([pd.read_csv(path), new], ignore_index=True) if path.exists() else new
    combined.to_csv(path, index=False)
    return combined


def results_to_markdown(df: pd.DataFrame) -> str:
    """One line per run: aggregate metrics, so before/after and model comparisons sit side by side."""
    g = df.groupby(["run_id", "model", "prompt_version"], sort=False)
    summary = pd.DataFrame({
        "cases": g["case_id"].count(),
        "hexagons": g["data_hexagons"].first(),
        "features": g["features_visible"].first(),
        "photos / case": g["photos"].mean().round(1),
        "answered": g["answered"].mean().map("{:.0%}".format),
        "valid tool calls": g["valid_call_share"].mean().map("{:.0%}".format),
        "criteria overlap": g["criteria_jaccard"].mean().round(2),
        "direction match": g["direction_match"].mean().round(2),
        "weight agreement": g["weight_agreement"].mean().round(2),
        "median latency (s)": g["latency_s"].median().round(1),
        "cost / request ($)": g["cost_usd"].mean().round(4),
    }).reset_index()
    return _markdown_table(summary)


def _markdown_table(df: pd.DataFrame) -> str:
    """Minimal Markdown table (avoids the extra 'tabulate' dependency of DataFrame.to_markdown)."""
    lines = ["| " + " | ".join(map(str, df.columns)) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(map(str, row)) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", help="Model ID (default: NEBIUS_MODEL)")
    parser.add_argument("--cases", nargs="*", help="Only these case IDs")
    parser.add_argument("--data-dir", type=Path, help="Folder with <district>/features.csv (default: geo/output)")
    args = parser.parse_args()

    if args.data_dir:
        config.GEO_OUTPUT_DIR = args.data_dir.resolve()
    model_id = args.model or config.get_model_id()
    cases = [c for c in load_testset() if not args.cases or c["id"] in args.cases]
    run_suite(model_id, cases)


def run_suite(model_id: str, cases: list[dict], runner=None) -> None:
    """Evaluate all cases with one model, append to results.csv and rewrite summary.md."""
    run_id = datetime.now().strftime("%Y-%m-%d %H:%M")
    version = prompt_version()
    try:
        data_hexagons = len(tools.load_features())
    except tools.DataUnavailable:
        data_hexagons = 0
    print(f"Run {run_id} · model {model_id} · prompt {version} · {len(cases)} cases · {data_hexagons} hexagons")

    rows = []
    for case in cases:
        t0 = time.perf_counter()
        row = {"run_id": run_id, "prompt_version": version, "data_hexagons": data_hexagons,
               "features_visible": len(tools.FEATURES),
               **evaluate_case(case, model_id, runner)}
        rows.append(row)
        status = "ERROR " + row["error"] if row.get("error") else (
            f"jaccard {row['criteria_jaccard']} · weights {row['weight_agreement']} · valid {row['valid_call_share']}")
        print(f"  {case['id']:<32} {time.perf_counter() - t0:5.1f}s  {status}")

    df = write_results(rows)
    SUMMARY_PATH.write_text("# Eval summary (one line per run)\n\n" + results_to_markdown(df) + "\n", encoding="utf-8")
    print("\n" + results_to_markdown(df[df["run_id"] == run_id]))
    print(f"\nWrote {RESULTS_PATH.relative_to(config.ROOT_DIR)} and {SUMMARY_PATH.relative_to(config.ROOT_DIR)}")


if __name__ == "__main__":
    main()
