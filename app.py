"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Current state: query input, tool-calling agent, answer, ranked table, inspected aerial photos, tool trace and run
metrics. Map comes later.
"""

import pandas as pd
import streamlit as st

import config
import tools
from agent import RunResult, run_agent

# TODO: def render_profile(profile: dict) -> None          -- assumptions shown and editable
# TODO: def render_map(scored_areas: dict) -> None          -- folium map via streamlit-folium


def render_ranking(trace: list[dict]) -> None:
    """Top areas from the last successful score_areas call (the model's text is not the source of the numbers)."""
    scored = [t["result"] for t in trace if t["tool"] == "score_areas" and t["ok"]]
    if not scored or not scored[-1].get("top"):
        return
    rows = [
        {"rank": i, "hexagon": a["h3"], "district": a["district"], "score": a["score"], **a["values"]}
        for i, a in enumerate(scored[-1]["top"], start=1)
    ]
    st.subheader("Top areas (from score_areas)")
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.caption("Weights used: " + ", ".join(f"{k} {v}" for k, v in scored[-1]["weights_used"].items()))


def render_imagery(images: list[dict]) -> None:
    """The aerial photos the model looked at, so the user can check its visual reading."""
    if not images:
        return
    st.subheader("Aerial photos the model inspected")
    cols = st.columns(len(images))
    for col, im in zip(cols, images):
        col.image(im["jpeg"], caption=f"{im['district']} · {im['h3']}", width="stretch")
    st.caption(
        f"Red outline = hexagon. Photo: {tools.AERIAL_SOURCE}. "
        "Findings in the answer are the model's visual reading, not verified facts."
    )


def render_trace(trace: list[dict]) -> None:
    """Every tool call with its arguments and result, so each claim can be checked."""
    with st.expander(f"Tool trace ({len(trace)} calls)", expanded=False):
        if not trace:
            st.write("No tools were called.")
        for t in trace:
            icon = "✅" if t["ok"] else "⚠️"
            st.markdown(f"**{icon} Step {t['step']}: `{t['tool']}`** · {t['duration_s']} s")
            st.json({"arguments": t["arguments"], "result": t["result"]}, expanded=False)


def render_config_status() -> bool:
    """Show whether the secrets are configured (yes/no only, never the values). Returns True if both are set."""
    key_ok = config.get_secret("NEBIUS_API_KEY") is not None
    model_ok = config.get_secret("NEBIUS_MODEL") is not None
    mark = {True: "✅", False: "❌"}
    st.caption(f"Config: {mark[key_ok]} NEBIUS_API_KEY · {mark[model_ok]} NEBIUS_MODEL")
    return key_ok and model_ok


def render_metrics(result: RunResult) -> None:
    """Latency, tokens and cost for one run."""
    cols = st.columns(5)
    cols[0].metric("Latency", f"{result.latency_s:.1f} s")
    cols[1].metric("Model calls", result.model_calls)
    cols[2].metric("Input tokens", f"{result.prompt_tokens:,}")
    cols[3].metric("Output tokens", f"{result.completion_tokens:,}")
    cols[4].metric("Cost", "n/a" if result.cost_usd is None else f"${result.cost_usd:.4f}")
    notes = [f"Model: `{result.model_id}`"]
    if result.stopped_early:
        notes.append("stopped at the iteration limit")
    if result.cached_tokens:
        notes.append(f"{result.cached_tokens:,} input tokens from cache")
    if result.cost_usd is None:
        notes.append("no price entry yet")
    st.caption(" · ".join(notes))


def main() -> None:
    st.set_page_config(page_title="siteseer", page_icon="🗺️", layout="wide")
    st.title("siteseer")
    st.caption("Find the right location in Berlin for your business, from a döner shop to a warehouse")

    ready = render_config_status()
    query = st.text_area(
        "Describe what you need",
        placeholder="I want to open a döner shop near students and nightlife, with few competitors nearby",
    )
    if st.button("Run", type="primary", disabled=not ready or not query.strip()):
        with st.spinner("Nemotron is planning and calling tools…"):
            try:
                st.session_state["result"] = run_agent(query.strip())
            except Exception as exc:  # show the error instead of crashing the page
                st.session_state.pop("result", None)
                st.error(f"Model call failed: {type(exc).__name__}: {exc}")

    result: RunResult | None = st.session_state.get("result")
    if result:
        st.markdown(result.answer)
        render_ranking(result.trace)
        render_imagery(result.images)
        render_metrics(result)
        render_trace(result.trace)


if __name__ == "__main__":
    main()
