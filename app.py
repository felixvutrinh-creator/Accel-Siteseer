"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Currently a placeholder page so the app can be deployed right away. No model calls yet.
"""

import streamlit as st

# TODO: def render_query_input() -> str | None
# TODO: def render_profile(profile: dict) -> None          -- assumptions shown and editable
# TODO: def render_map(scored_areas: dict) -> None          -- folium map via streamlit-folium
# TODO: def render_ranking(scored_areas: dict) -> None
# TODO: def render_trace(trace: list[dict]) -> None         -- tool, arguments, result summary
# TODO: def render_metrics(result: "RunResult") -> None     -- latency, tokens, cost


def main() -> None:
    st.set_page_config(page_title="siteseer", page_icon="🗺️", layout="wide")
    st.title("siteseer")
    st.caption("AI site selection for warehouse and logistics sites in Berlin")
    st.text_area(
        "Describe what you need",
        placeholder="Last-mile warehouse, 800 m², customers in Berlin, good access to the A10",
        disabled=True,
    )
    st.info("Placeholder: the agent is not connected yet.")


if __name__ == "__main__":
    main()
