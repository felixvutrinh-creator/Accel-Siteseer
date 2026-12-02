"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Current state: query input, tool-calling agent, map of the ranked areas, ranked table, answer, inspected aerial
photos, tool trace and run metrics.
"""

import dataclasses

import folium
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

import config
import tools
from agent import RunResult, run_agent
from src.standortfaktoren import coverage_table

# TODO: def render_profile(profile: dict) -> None          -- assumptions shown and editable

BERLIN_CENTER = (52.515, 13.405)
# Rank 1 darkest; sequential blues so the order reads at a glance (ranks beyond the list reuse the lightest).
# Fields of agent.RunResult this page reads; used to detect results stored by an older app version.
RUN_FIELDS = [f.name for f in dataclasses.fields(RunResult)]
RANK_COLORS = ["#08306b", "#08519c", "#2171b5", "#4292c6", "#6baed6", "#9ecae1", "#c6dbef"]


def last_scoring(trace: list[dict]) -> dict | None:
    """Result of the last successful score_areas call: the single source for the map and the table."""
    scored = [t["result"] for t in trace if t["tool"] == "score_areas" and t["ok"]]
    return scored[-1] if scored and scored[-1].get("top") else None


def render_map(scoring: dict, inspected: set[str]) -> None:
    """Folium (Leaflet) map of the ranked hexagons, coloured and numbered by rank."""
    fmap = folium.Map(location=BERLIN_CENTER, zoom_start=11, tiles="OpenStreetMap", control_scale=True)
    bounds: list[tuple[float, float]] = []
    for rank, area in enumerate(scoring["top"], start=1):
        try:
            _, ring = tools.hexagon_outline(area["h3"])
        except (ValueError, tools.DataUnavailable):
            continue  # outline missing: the table below still lists the area
        latlon = [(lat, lon) for lon, lat in ring]
        bounds += latlon
        color = RANK_COLORS[min(rank, len(RANK_COLORS)) - 1]
        values = "<br>".join(f"{k}: {v}" for k, v in area["values"].items())
        photo = "<br>📷 aerial photo inspected" if area["h3"] in inspected else ""
        tooltip = f"<b>#{rank} · {area['district']}</b><br>score {area['score']}<br>{values}{photo}"
        folium.Polygon(latlon, color=color, weight=2, fill=True, fill_color=color, fill_opacity=0.55,
                       tooltip=folium.Tooltip(tooltip, sticky=True)).add_to(fmap)
        center = (sum(p[0] for p in latlon[:-1]) / (len(latlon) - 1), sum(p[1] for p in latlon[:-1]) / (len(latlon) - 1))
        folium.Marker(
            center,
            tooltip=folium.Tooltip(tooltip, sticky=True),  # hexagons are tiny at city zoom: hover the number too
            z_index_offset=1000 - rank * 100,  # better ranks stay on top where markers overlap
            icon=folium.DivIcon(
                html=f'<div style="font:600 13px sans-serif;color:#fff;background:{color};border:2px solid #fff;'
                     f'border-radius:50%;width:24px;height:24px;line-height:20px;text-align:center;'
                     f'transform:translate(-12px,-12px);box-shadow:0 1px 3px rgba(0,0,0,.4)">{rank}</div>'),
        ).add_to(fmap)
    for ex in scoring.get("excluded_after_photo_check", []):  # ruled out by the model after looking at the photo
        try:
            row, ring = tools.hexagon_outline(ex["h3"])
        except (ValueError, tools.DataUnavailable):
            continue
        latlon = [(lat, lon) for lon, lat in ring]
        bounds += latlon
        tip = f"<b>✕ Removed after photo check · {row['bezirk']}</b><br>{ex['reason']}"
        folium.Polygon(latlon, color="#b30000", weight=2, dash_array="6 4", fill=True, fill_color="#888888",
                       fill_opacity=0.35, tooltip=folium.Tooltip(tip, sticky=True)).add_to(fmap)
        center = (sum(p[0] for p in latlon[:-1]) / (len(latlon) - 1), sum(p[1] for p in latlon[:-1]) / (len(latlon) - 1))
        folium.Marker(center, tooltip=folium.Tooltip(tip, sticky=True), icon=folium.DivIcon(
            html='<div style="font:700 14px sans-serif;color:#fff;background:#b30000;border:2px solid #fff;'
                 'border-radius:50%;width:24px;height:24px;line-height:20px;text-align:center;'
                 'transform:translate(-12px,-12px);box-shadow:0 1px 3px rgba(0,0,0,.4)">✕</div>')).add_to(fmap)
    if bounds:
        fmap.fit_bounds(bounds, padding=(30, 30), max_zoom=14)
    st_folium(fmap, height=480, use_container_width=True, returned_objects=[])  # no reruns on map clicks
    st.caption("Map: © OpenStreetMap contributors. Hexagons ≈ 0.1 km². Hover for values.")


def render_ranking(scoring: dict) -> None:
    """Top areas as a table, numbered like the map."""
    rows = [
        {"rank": i, "district": a["district"], "score": a["score"], **a["values"], "hexagon": a["h3"]}
        for i, a in enumerate(scoring["top"], start=1)
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.caption("Weights used: " + ", ".join(f"{k} {v}" for k, v in scoring["weights_used"].items()))
    excluded = scoring.get("excluded_after_photo_check", [])
    if excluded:
        lines = "\n".join(f"- `{ex['h3']}`: {ex['reason']}" for ex in excluded)
        st.warning(f"**Removed after the aerial-photo check** (✕ on the map), then re-ranked:\n{lines}")


def render_location_factors(scoring: dict) -> None:
    """All location factors from the domain catalog, and which of them this ranking took into account."""
    table = pd.DataFrame(coverage_table(list(scoring["weights_used"])))
    used = table["in this ranking"] != ""
    counts = table["data"].value_counts()
    with st.expander(f"Location factors: {int(used.sum())} of {len(table)} considered in this ranking"):
        st.caption(
            f"{counts.get('covered', 0)} covered by data · {counts.get('proxy only', 0)} only through a proxy · "
            f"{counts.get('same everywhere in Berlin', 0)} the same everywhere in Berlin (cannot change a ranking) · "
            f"{counts.get('no open data', 0)} without open data (check yourself)."
        )
        st.dataframe(pd.concat([table[used], table[~used]]), hide_index=True)


def render_imagery(images: list[dict], removed: set[str] = frozenset()) -> None:
    """The aerial photos the model looked at, so the user can check its visual reading."""
    if not images:
        return
    st.subheader("Aerial photos the model inspected")
    cols = st.columns(len(images))
    for col, im in zip(cols, images):
        mark = " · ✕ removed after photo check" if im["h3"] in removed else ""
        col.image(im["jpeg"], caption=f"{im['district']} · {im['h3']}{mark}", width="stretch")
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
    # After a redeploy, Streamlit keeps open sessions alive: a stored result may come from an older app version
    # whose RunResult lacks newer fields (e.g. `images`). Drop it instead of crashing.
    if result is not None and not (isinstance(result, RunResult) and all(hasattr(result, f) for f in RUN_FIELDS)):
        st.session_state.pop("result", None)
        result = None
        st.info("The app was updated since your last run. Please run your query again.")
    if result:
        scoring = last_scoring(result.trace)
        if scoring:
            st.subheader("Top areas")
            render_map(scoring, inspected={im["h3"] for im in result.images})
            render_ranking(scoring)
            render_location_factors(scoring)
        st.subheader("Analysis")
        st.markdown(result.answer)
        removed = {ex["h3"] for ex in (scoring or {}).get("excluded_after_photo_check", [])}
        render_imagery(result.images, removed)
        render_metrics(result)
        render_trace(result.trace)


if __name__ == "__main__":
    main()
