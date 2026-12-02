"""Agent loop: sends the user request plus tool definitions to Nemotron (Nebius Token Factory) and runs tool calls.

Standard tool calling: if the reply has tool_calls, run each via tools.run_tool, append the assistant message
and one role="tool" message per call (matching tool_call_id), then call the model again. Stop when no tool
calls remain or after config.MAX_ITERATIONS. Logs latency and token usage per run and computes cost.

Current state (step 3): a single model call without tools, to prove query -> Nemotron -> UI works.
"""

import re
import time
from dataclasses import dataclass, field

from openai import OpenAI

import config


@dataclass
class RunResult:
    answer: str
    model_id: str
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None  # None until the model has an entry in config.PRICES_PER_M_TOKENS
    cached_tokens: int = 0  # part of prompt_tokens served from the provider's prompt cache
    profile: dict = field(default_factory=dict)  # filled once the agent extracts a profile
    trace: list[dict] = field(default_factory=list)  # one entry per tool call, once tools exist


def get_client() -> OpenAI:
    """OpenAI-compatible client pointed at Nebius Token Factory."""
    api_key = config.get_secret("NEBIUS_API_KEY")
    if not api_key:
        raise RuntimeError("NEBIUS_API_KEY is not set. Add it to .streamlit/secrets.toml or the environment.")
    return OpenAI(base_url=config.NEBIUS_BASE_URL, api_key=api_key, timeout=config.REQUEST_TIMEOUT_S)


def load_system_prompt(version: str = "system_prompt") -> str:
    """Read prompts/<version>.md, dropping HTML comments (version notes are for humans, not the model)."""
    text = (config.PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).strip()


def run_agent(user_query: str, model_id: str | None = None) -> RunResult:
    """Send one request to the model and return the answer with latency, tokens and cost. No tools yet."""
    model_id = model_id or config.get_model_id()
    messages = [
        {"role": "system", "content": load_system_prompt()},
        {"role": "user", "content": user_query},
    ]

    start = time.perf_counter()
    response = get_client().chat.completions.create(model=model_id, messages=messages)
    latency_s = time.perf_counter() - start

    usage = response.usage
    prompt_tokens = usage.prompt_tokens if usage else 0
    completion_tokens = usage.completion_tokens if usage else 0
    details = getattr(usage, "prompt_tokens_details", None)
    cached_tokens = (getattr(details, "cached_tokens", None) or 0) if details else 0
    return RunResult(
        answer=response.choices[0].message.content or "",
        model_id=model_id,
        latency_s=latency_s,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
        cost_usd=config.compute_cost(model_id, prompt_tokens, completion_tokens, cached_tokens),
    )
