"""Central settings: API endpoint, env-based secrets, agent limits, file paths and the token price table.

Secrets (NEBIUS_API_KEY, NEBIUS_MODEL) are read from environment variables or Streamlit secrets,
never hard-coded. All paths are relative to this file so the app runs the same locally and when hosted.
"""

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

# --- Price table: USD per 1M tokens, keyed by model ID ---
# TODO: fill with real prices from the Nebius pricing page once model IDs are verified.
PRICES_PER_M_TOKENS: dict[str, dict[str, float]] = {
    # "model-id": {"input": 0.0, "output": 0.0},
}

# TODO: def get_secret(name: str) -> str | None
#       Read from os.environ first, then st.secrets; return None if missing.
# TODO: def get_model_id() -> str
# TODO: def compute_cost(model_id: str, prompt_tokens: int, completion_tokens: int) -> float | None
