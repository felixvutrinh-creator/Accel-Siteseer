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
# Hexagon features per district, produced by geo/standorte.py (Geo2 branch): geo/output/<district>/features.csv
GEO_OUTPUT_DIR = ROOT_DIR / "geo" / "output"
if os.environ.get("SITESEER_GEO_DIR"):  # local testing only: point the app at a data copy (e.g. before a merge)
    GEO_OUTPUT_DIR = Path(os.environ["SITESEER_GEO_DIR"])

# --- Model endpoint (Nebius Token Factory, OpenAI-compatible) ---
NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"

# --- Agent loop limits ---
MAX_ITERATIONS = 8
REQUEST_TIMEOUT_S = 90  # per model call
MAX_IMAGES_PER_RUN = 3  # aerial photos the agent may inspect per request

# Models that accept image input (capability list, not a model choice: the model ID still comes from NEBIUS_MODEL).
VISION_MODELS = {"nvidia/Nemotron-3.5-Super-VL"}


def supports_vision(model_id: str) -> bool:
    return model_id in VISION_MODELS

# --- Price table: USD per 1M tokens, keyed by model ID ---
# Source: https://tokenfactory.nebius.com/organization/prices (needs login), read 2026-12-02.
# Models without an entry show cost "n/a" rather than a guess. Add other models before comparing them in the eval.
PRICES_PER_M_TOKENS: dict[str, dict[str, float]] = {
    "nvidia/nemotron-3-super-120b-a12b": {"input": 0.30, "cached": 0.06, "output": 0.90},
    "nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B": {"input": 0.06, "cached": 0.012, "output": 0.24},
    "nvidia/Nemotron-3.5-Super-VL": {"input": 0.30, "cached": 0.06, "output": 0.90},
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


def compute_cost(model_id: str, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float | None:
    """Cost in USD from the price table, or None if the model has no price entry yet.

    cached_tokens is the part of prompt_tokens served from the provider's prompt cache (billed at the cached rate).
    """
    prices = PRICES_PER_M_TOKENS.get(model_id)
    if prices is None:
        return None
    uncached = prompt_tokens - cached_tokens
    cached_rate = prices.get("cached", prices["input"])
    return (uncached * prices["input"] + cached_tokens * cached_rate + completion_tokens * prices["output"]) / 1_000_000
