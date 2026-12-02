"""Agent loop: sends the user request plus tool definitions to Nemotron (Nebius Token Factory) and runs tool calls.

Standard tool calling: if the reply has tool_calls, run each via tools.run_tool, append the assistant message
and one role="tool" message per call (matching tool_call_id), then call the model again. Stop when no tool
calls remain or after config.MAX_ITERATIONS. Logs latency and token usage per run and computes cost.

Images: tool results may carry "_image_jpeg" (aerial photos). The loop removes the bytes from the tool message and
attaches them as an image message right after it, so a vision model (Nemotron Super VL) looks at the photo itself.
"""

import base64
import json
import re
import time
from dataclasses import dataclass, field

from openai import OpenAI

import config
import tools


@dataclass
class RunResult:
    answer: str
    model_id: str
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None  # None until the model has an entry in config.PRICES_PER_M_TOKENS
    cached_tokens: int = 0  # part of prompt_tokens served from the provider's prompt cache
    model_calls: int = 0
    stopped_early: bool = False  # True if MAX_ITERATIONS was hit before a final answer
    trace: list[dict] = field(default_factory=list)  # one entry per tool call
    images: list[dict] = field(default_factory=list)  # aerial photos the model looked at: h3, district, jpeg
    profile: dict = field(default_factory=dict)  # filled once the agent extracts a structured profile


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


def _parse_args(arguments_json: str) -> dict | str:
    """Tool arguments as a dict for the trace, or the raw string if the model sent invalid JSON."""
    try:
        return json.loads(arguments_json or "{}")
    except json.JSONDecodeError:
        return arguments_json


def run_agent(user_query: str, model_id: str | None = None, client: OpenAI | None = None,
              vision: bool | None = None) -> RunResult:
    """Run the tool-calling loop for one request and return the answer, tool trace and run metrics.

    The app always uses the defaults (Nebius client, model from NEBIUS_MODEL). `client` and `vision` exist only so
    eval/baseline_closed.py can run the identical loop against a closed-model baseline for comparison.
    """
    model_id = model_id or config.get_model_id()
    client = client or get_client()
    vision = config.supports_vision(model_id) if vision is None else vision
    allowed = tools.tool_names(vision=vision)
    schemas = tools.get_tool_schemas(vision=vision)
    messages: list[dict] = [
        {"role": "system", "content": load_system_prompt()},
        {"role": "user", "content": user_query},
    ]
    trace: list[dict] = []
    images: list[dict] = []
    prompt_tokens = completion_tokens = cached_tokens = model_calls = 0
    answer, stopped_early = "", True

    start = time.perf_counter()
    for iteration in range(config.MAX_ITERATIONS):
        last = iteration == config.MAX_ITERATIONS - 1
        if last:  # out of steps: no more tools, the model must write its answer from what it has
            messages.append({"role": "user", "content": "Step limit reached. Write the final answer now from the "
                             "tool results so far, without calling tools, and say if anything is unfinished."})
        response = client.chat.completions.create(
            model=model_id, messages=messages, tools=schemas, tool_choice="none" if last else "auto"
        )
        model_calls += 1
        if response.usage:
            prompt_tokens += response.usage.prompt_tokens
            completion_tokens += response.usage.completion_tokens
            details = getattr(response.usage, "prompt_tokens_details", None)
            cached_tokens += (getattr(details, "cached_tokens", None) or 0) if details else 0

        msg = response.choices[0].message
        if not msg.tool_calls:  # final answer
            answer, stopped_early = msg.content or "", False
            break

        # Keep the assistant turn (with its tool calls) in the history, then one tool message per call.
        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
        })
        new_images: list[dict] = []
        for tc in msg.tool_calls:
            t0 = time.perf_counter()
            if tc.function.name in tools.VISION_TOOLS and len(images) + len(new_images) >= config.MAX_IMAGES_PER_RUN:
                result = {"error": f"Photo limit reached ({config.MAX_IMAGES_PER_RUN} per request). Write the answer."}
            else:
                result = tools.run_tool(tc.function.name, tc.function.arguments, allowed)
            jpeg = result.pop("_image_jpeg", None)
            if jpeg:
                new_images.append({"h3": result["h3"], "district": result["district"], "jpeg": jpeg})
                result["photos_left"] = config.MAX_IMAGES_PER_RUN - len(images) - len(new_images)
            trace.append({
                "step": model_calls,
                "tool": tc.function.name,
                "arguments": _parse_args(tc.function.arguments),
                "result": result,
                "ok": "error" not in result,
                "duration_s": round(time.perf_counter() - t0, 3),
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result, ensure_ascii=False),
            })
        # Images can't go into tool messages, so they follow as one user message (after all tool messages).
        if new_images:
            content: list[dict] = []
            for im in new_images:
                b64 = base64.b64encode(im["jpeg"]).decode()
                content.append({"type": "text", "text": f"Aerial photo for hexagon {im['h3']} ({im['district']}):"})
                content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
            messages.append({"role": "user", "content": content})
            images.extend(new_images)

    if stopped_early:
        answer = f"Stopped after {config.MAX_ITERATIONS} model calls without a final answer. See the tool trace."

    return RunResult(
        answer=answer,
        model_id=model_id,
        latency_s=time.perf_counter() - start,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
        cost_usd=config.compute_cost(model_id, prompt_tokens, completion_tokens, cached_tokens),
        model_calls=model_calls,
        stopped_early=stopped_early,
        trace=trace,
        images=images,
    )
