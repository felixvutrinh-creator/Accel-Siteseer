"""List the model IDs available on Nebius Token Factory, to verify NEBIUS_MODEL before use.

Run from the repo root:  python scripts/list_models.py            (Nemotron models only)
                         python scripts/list_models.py --all      (every model)
Makes one request to the /models endpoint; no model is called and no tokens are used.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `import config` works

from openai import OpenAI

import config


def main() -> None:
    api_key = config.get_secret("NEBIUS_API_KEY")
    if not api_key:
        sys.exit("NEBIUS_API_KEY is not set (check .streamlit/secrets.toml or the environment).")

    client = OpenAI(base_url=config.NEBIUS_BASE_URL, api_key=api_key)
    all_ids = sorted(m.id for m in client.models.list())
    ids = all_ids if "--all" in sys.argv else [i for i in all_ids if "nemotron" in i.lower()]
    print("\n".join(ids) if ids else "No matching models found.")

    configured = config.get_secret("NEBIUS_MODEL")
    if configured:
        status = "valid" if configured in all_ids else "NOT FOUND in the model list"
        print(f"\nConfigured NEBIUS_MODEL: {configured} -> {status}")
    else:
        print("\nNEBIUS_MODEL is not set yet. Copy one of the IDs above into .streamlit/secrets.toml.")


if __name__ == "__main__":
    main()
