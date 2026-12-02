"""Central settings: API endpoint, env-based secrets, agent limits, file paths and the token price table.

Secrets (NEBIUS_API_KEY, NEBIUS_MODEL) are read from environment variables or Streamlit secrets,
never hard-coded. All paths are relative to this file so the app runs the same locally and when hosted.
"""

import os
from pathlib import Path

# --- Paths (relative to repo root, works on Streamlit Cloud) ---
ROOT_DIR = Path(__file__).parent
DATA_DIR = ROOT_DIR / "data" / "processed"
PROMPTS_DIR = ROOT_DIR / "prompts"
EVAL_DIR = ROOT_DIR / "eval"

# --- Model endpoint (Nebius Token Factory, OpenAI-compatible) ---
NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"

# --- Agent loop limits ---
MAX_ITERATIONS = 8
REQUEST_TIMEOUT_S = 90  # per model call

# --- Price table: USD per 1M tokens, keyed by model ID ---
# TODO: fill with real prices from https://tokenfactory.nebius.com/organization/prices (needs login).
#       Until a model has an entry, cost is shown as "n/a" rather than guessed.
PRICES_PER_M_TOKENS: dict[str, dict[str, float]] = {
    # "model-id": {"input": 0.0, "output": 0.0},
}

# Values from secrets.toml.example; treated as "not configured".
_PLACEHOLDERS = {"your-nebius-api-key", "model-id-from-the-nebius-model-list"}


def get_secret(name: str) -> str | None:
    """Return a secret from env vars first, then Streamlit secrets. None if missing or still a placeholder."""
    value = os.environ.get(name)
    if not value:
        try:
            import streamlit as st

            value = st.secrets.get(name)
        except Exception:  # no secrets.toml, or not running under Streamlit
            value = None
    if not value or value in _PLACEHOLDERS:
        return None
    return str(value).strip()


def get_model_id() -> str:
    """The model ID to use, from NEBIUS_MODEL. Raises if not configured (never falls back to a hard-coded ID)."""
    model_id = get_secret("NEBIUS_MODEL")
    if not model_id:
        raise RuntimeError("NEBIUS_MODEL is not set. Add it to .streamlit/secrets.toml or the environment.")
    return model_id


def compute_cost(model_id: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """Cost in USD from the price table, or None if the model has no price entry yet."""
    prices = PRICES_PER_M_TOKENS.get(model_id)
    if prices is None:
        return None
    return (prompt_tokens * prices["input"] + completion_tokens * prices["output"]) / 1_000_000
