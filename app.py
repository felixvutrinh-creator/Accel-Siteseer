"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Current state (step 3): query input, one model call without tools, answer and run metrics.
"""

import streamlit as st

import config
from agent import RunResult, run_agent

# TODO: def render_profile(profile: dict) -> None          -- assumptions shown and editable
# TODO: def render_map(scored_areas: dict) -> None          -- folium map via streamlit-folium
# TODO: def render_ranking(scored_areas: dict) -> None
# TODO: def render_trace(trace: list[dict]) -> None         -- tool, arguments, result summary


def render_config_status() -> bool:
    """Show whether the secrets are configured (yes/no only, never the values). Returns True if both are set."""
    key_ok = config.get_secret("NEBIUS_API_KEY") is not None
    model_ok = config.get_secret("NEBIUS_MODEL") is not None
    mark = {True: "✅", False: "❌"}
    st.caption(f"Config: {mark[key_ok]} NEBIUS_API_KEY · {mark[model_ok]} NEBIUS_MODEL")
    return key_ok and model_ok


def render_metrics(result: RunResult) -> None:
    """Latency, tokens and cost for one run."""
    cols = st.columns(4)
    cols[0].metric("Latency", f"{result.latency_s:.1f} s")
    cols[1].metric("Input tokens", f"{result.prompt_tokens:,}")
    cols[2].metric("Output tokens", f"{result.completion_tokens:,}")
    cols[3].metric("Cost", "n/a" if result.cost_usd is None else f"${result.cost_usd:.4f}")
    notes = [f"Model: `{result.model_id}`"]
    if result.cached_tokens:
        notes.append(f"{result.cached_tokens:,} input tokens from cache")
    if result.cost_usd is None:
        notes.append("no price entry yet")
    st.caption(" · ".join(notes))


def main() -> None:
    st.set_page_config(page_title="siteseer", page_icon="🗺️", layout="wide")
    st.title("siteseer")
    st.caption("AI site selection for warehouse and logistics sites in Berlin")

    ready = render_config_status()
    query = st.text_area(
        "Describe what you need",
        placeholder="Last-mile warehouse, 800 m², customers in Berlin, good access to the A10",
    )
    if st.button("Run", type="primary", disabled=not ready or not query.strip()):
        with st.spinner("Asking Nemotron…"):
            try:
                st.session_state["result"] = run_agent(query.strip())
            except Exception as exc:  # show the error instead of crashing the page
                st.session_state.pop("result", None)
                st.error(f"Model call failed: {type(exc).__name__}: {exc}")

    result: RunResult | None = st.session_state.get("result")
    if result:
        st.markdown(result.answer)
        render_metrics(result)

    st.info("Early version: no data or tools are connected yet, so there is no map or ranking.")


if __name__ == "__main__":
    main()
