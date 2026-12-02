"""CLOSED-MODEL BASELINE -- evaluation only, never part of the product.

The only file in this repository that calls a closed model (OpenAI or Anthropic), as allowed by CLAUDE.md. It runs
the exact same agent loop, tools, prompt and test set as eval/run_eval.py, only with a closed model instead of
Nemotron on Nebius, and appends the rows to eval/results.csv so both sit side by side in eval/summary.md.

Keys come from environment variables only (never from the app's secrets):
    OPENAI_API_KEY      for --provider openai
    ANTHROPIC_API_KEY   for --provider anthropic  (via Anthropic's OpenAI-compatible endpoint)

Usage (model ID and prices are given explicitly; nothing is hard-coded):
    OPENAI_API_KEY=... python eval/baseline_closed.py --provider openai --model <model-id> \
        --price-in <USD per 1M input tokens> --price-out <USD per 1M output tokens>
Without prices, cost is recorded as n/a.
"""

import argparse
import os
import sys
from pathlib import Path

from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root, for `import agent`
sys.path.insert(0, str(Path(__file__).resolve().parent))  # eval/, for `import run_eval`

import agent  # noqa: E402
import run_eval  # noqa: E402

PROVIDERS = {
    "openai": {"key_env": "OPENAI_API_KEY", "base_url": None},
    "anthropic": {"key_env": "ANTHROPIC_API_KEY", "base_url": "https://api.anthropic.com/v1/"},
}


def make_runner(provider: str, model: str, price_in: float | None, price_out: float | None):
    """A run_agent wrapper that uses the closed model and labels the rows as a closed baseline."""
    spec = PROVIDERS[provider]
    key = os.environ.get(spec["key_env"])
    if not key:
        sys.exit(f"{spec['key_env']} is not set. Export it in this shell; it is never read from the app's secrets.")
    client = OpenAI(api_key=key, base_url=spec["base_url"], timeout=90)
    label = f"{provider}/{model} (closed baseline)"

    def runner(query: str, model_id: str | None = None) -> agent.RunResult:
        result = agent.run_agent(query, model_id=model, client=client, vision=True)
        result.model_id = label
        if price_in is not None and price_out is not None:
            result.cost_usd = (result.prompt_tokens * price_in + result.completion_tokens * price_out) / 1_000_000
        else:
            result.cost_usd = None
        return result

    return runner, label


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", choices=sorted(PROVIDERS), required=True)
    parser.add_argument("--model", default=os.environ.get("BASELINE_MODEL"), help="Closed model ID")
    parser.add_argument("--price-in", type=float, help="USD per 1M input tokens (for the cost column)")
    parser.add_argument("--price-out", type=float, help="USD per 1M output tokens (for the cost column)")
    parser.add_argument("--cases", nargs="*", help="Only these case IDs")
    args = parser.parse_args()
    if not args.model:
        sys.exit("Give the closed model ID with --model (or BASELINE_MODEL).")

    runner, label = make_runner(args.provider, args.model, args.price_in, args.price_out)
    cases = [c for c in run_eval.load_testset() if not args.cases or c["id"] in args.cases]
    print("CLOSED-MODEL BASELINE (evaluation only, not used by the app)")
    run_eval.run_suite(label, cases, runner=runner)


if __name__ == "__main__":
    main()
