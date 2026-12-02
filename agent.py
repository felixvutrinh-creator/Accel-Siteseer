"""Agent loop: sends the user request plus tool definitions to Nemotron (Nebius Token Factory) and runs tool calls.

Standard tool calling: if the reply has tool_calls, run each via tools.run_tool, append the assistant message
and one role="tool" message per call (matching tool_call_id), then call the model again. Stop when no tool
calls remain or after config.MAX_ITERATIONS. Logs latency and token usage per run and computes cost.
"""

# TODO: @dataclass class RunResult
#       Fields: answer: str, profile: dict, trace: list[dict], latency_s: float,
#       prompt_tokens: int, completion_tokens: int, cost_usd: float | None.

# TODO: def get_client() -> "OpenAI"
#       OpenAI client with base_url=config.NEBIUS_BASE_URL and the NEBIUS_API_KEY secret.
# TODO: def load_system_prompt(version: str = "system_prompt") -> str
#       Read prompts/<version>.md.
# TODO: def run_agent(user_query: str, model_id: str | None = None) -> RunResult
#       The loop described above; model_id defaults to the NEBIUS_MODEL env var.
