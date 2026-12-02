"""Evaluation runner: runs every query in eval/testset.json through the agent and writes eval/results.csv.

Metrics: share of valid tool calls, agreement with expected criteria/weights, median latency, cost per request.
Compare models by changing only NEBIUS_MODEL. The closed-model baseline lives in eval/baseline_closed.py (not created yet).
"""

import json
from pathlib import Path

EVAL_DIR = Path(__file__).parent
TESTSET_PATH = EVAL_DIR / "testset.json"
RESULTS_PATH = EVAL_DIR / "results.csv"

# TODO: def load_testset(path: Path = TESTSET_PATH) -> list[dict]
# TODO: def criteria_agreement(expected: list[str], actual: list[str]) -> float
# TODO: def weight_agreement(expected: dict[str, float], actual: dict[str, float]) -> float
# TODO: def evaluate_case(case: dict, model_id: str) -> dict
# TODO: def write_results(rows: list[dict], path: Path = RESULTS_PATH) -> None
# TODO: def results_to_markdown(rows: list[dict]) -> str


def main() -> None:
    cases = json.loads(TESTSET_PATH.read_text(encoding="utf-8"))
    print(f"Loaded {len(cases)} test cases. Evaluation not implemented yet.")


if __name__ == "__main__":
    main()
