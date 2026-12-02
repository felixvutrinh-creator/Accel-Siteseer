"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Layout: sidebar (how it works, model, data, config status), hero with badges, query card with examples, then the
result: key numbers, map next to ranked cards, and tabs for analysis, aerial photos, location factors, all values
and the tool trace with run metrics. Theme: .streamlit/config.toml.
"""

import dataclasses
import json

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
# Fields of agent.RunResult this page reads; used to detect results stored by an older app version.
RUN_FIELDS = [f.name for f in dataclasses.fields(RunResult)]
# Dark page and map: rank 1 is the brightest blue, lower ranks fade (ranks beyond the list reuse the last one).
RANK_COLORS = ["#a8d8ff", "#7cbcff", "#559fe8", "#3c84cc", "#2f6aa6", "#285684", "#22476b"]
RANK_TEXT = "#0e131a"  # dark numbers on the light badges
REMOVED_COLOR = "#ff6b5e"
# Darkens the OpenStreetMap tiles inside the map (same data and attribution, no extra tile provider).
DARK_TILES_CSS = ("<style>.leaflet-tile-pane{filter:invert(100%) hue-rotate(180deg) brightness(92%) contrast(88%) "
                  "saturate(60%);} .leaflet-container{background:#0e131a;}</style>")


def last_call_args(trace: list[dict], tool: str) -> dict | None:
    """Arguments of the last successful call of a tool (e.g. the profile or the scoring parameters)."""
    calls = [t["arguments"] for t in trace if t["tool"] == tool and t["ok"] and isinstance(t["arguments"], dict)]
    return calls[-1] if calls else None


def last_scoring(trace: list[dict]) -> dict | None:
    """Result of the last successful score_areas call: the single source for the map and the table."""
    scored = [t["result"] for t in trace if t["tool"] == "score_areas" and t["ok"]]
    return scored[-1] if scored and scored[-1].get("top") else None


def render_map(scoring: dict, inspected: set[str]) -> None:
    """Folium (Leaflet) map of the ranked hexagons, coloured and numbered by rank."""
    fmap = folium.Map(location=BERLIN_CENTER, zoom_start=11, tiles="OpenStreetMap", control_scale=True)
    fmap.get_root().header.add_child(folium.Element(DARK_TILES_CSS))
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
        photo = "<br>Aerial photo inspected" if area["h3"] in inspected else ""
        tooltip = f"<b>#{rank} · {area['district']}</b><br>score {area['score']}<br>{values}{photo}"
        folium.Polygon(latlon, color=color, weight=2, fill=True, fill_color=color, fill_opacity=0.45,
                       tooltip=folium.Tooltip(tooltip, sticky=True)).add_to(fmap)
        center = (sum(p[0] for p in latlon[:-1]) / (len(latlon) - 1), sum(p[1] for p in latlon[:-1]) / (len(latlon) - 1))
        folium.Marker(
            center,
            tooltip=folium.Tooltip(tooltip, sticky=True),  # hexagons are tiny at city zoom: hover the number too
            z_index_offset=1000 - rank * 100,  # better ranks stay on top where markers overlap
            icon=folium.DivIcon(
                html=f'<div style="font:700 13px sans-serif;color:{RANK_TEXT};background:{color};border:2px solid #0e131a;'
                     f'border-radius:50%;width:24px;height:24px;line-height:20px;text-align:center;'
                     f'transform:translate(-12px,-12px);box-shadow:0 1px 4px rgba(0,0,0,.6)">{rank}</div>'),
        ).add_to(fmap)
    for ex in scoring.get("excluded_after_photo_check", []):  # ruled out by the model after looking at the photo
        try:
            row, ring = tools.hexagon_outline(ex["h3"])
        except (ValueError, tools.DataUnavailable):
            continue
        latlon = [(lat, lon) for lon, lat in ring]
        bounds += latlon
        tip = f"<b>Removed after photo check · {row['bezirk']}</b><br>{ex['reason']}"
        folium.Polygon(latlon, color=REMOVED_COLOR, weight=2, dash_array="6 4", fill=True, fill_color="#5a6270",
                       fill_opacity=0.35, tooltip=folium.Tooltip(tip, sticky=True)).add_to(fmap)
        center = (sum(p[0] for p in latlon[:-1]) / (len(latlon) - 1), sum(p[1] for p in latlon[:-1]) / (len(latlon) - 1))
        folium.Marker(center, tooltip=folium.Tooltip(tip, sticky=True), icon=folium.DivIcon(
            html=f'<div style="font:700 15px sans-serif;color:{RANK_TEXT};background:{REMOVED_COLOR};border:2px solid #0e131a;'
                 'border-radius:50%;width:24px;height:24px;line-height:20px;text-align:center;'
                 'transform:translate(-12px,-12px);box-shadow:0 1px 4px rgba(0,0,0,.6)">&times;</div>')).add_to(fmap)
    if bounds:
        fmap.fit_bounds(bounds, padding=(30, 30), max_zoom=14)
    st_folium(fmap, height=520, use_container_width=True, returned_objects=[])  # no reruns on map clicks


# Short labels for the UI (the model and the tools keep the column names).
FEATURE_LABELS = {
    "gewerbe_amtlich_anteil": "Commercial zoning", "kern_misch_anteil": "Mixed-use zoning",
    "wohn_anteil": "Residential land", "autobahn_km": "To Autobahn (km)", "bodenrichtwert": "Land value (€/m²)",
    "einwohner_1km": "Residents within 1 km", "anteil_unter18_600m": "Under-18 share", "anteil_18_29_600m": "18–29 share",
    "anteil_ab65_600m": "65+ share", "oepnv_abfahrten_600m_h": "Transit departures/h", "einzelhandel_600m": "Shops nearby",
    "buero_arbeitsplaetze_600m": "Offices nearby", "schulen_unis_600m": "Schools nearby", "nachtleben_600m": "Bars & clubs nearby",
    "restaurants_600m": "Restaurants nearby", "imbiss_je_10k_einwohner_1km": "Snack bars per 10k residents",
    "lagerflaeche_m2": "Warehouse floor (m²)", "lagerflaeche_600m_m2": "Warehouse floor nearby (m²)",
    "groesste_halle_600m_m2": "Largest hall nearby (m²)", "verkehr_kfz_tag": "Cars per day", "verkehr_rad_tag": "Bikes per day",
    "parkflaeche_600m_m2": "Parking area nearby (m²)", "kitas_600m": "Daycares nearby", "gesundheit_600m": "Health services nearby",
    "hochschulen_600m": "University buildings nearby",
}


def label(feature: str) -> str:
    return FEATURE_LABELS.get(feature, feature)


def fmt(feature: str, value) -> str:
    """Compact number formatting for cards (shares as %, large counts with separators)."""
    if value is None:
        return "n/a"
    if "anteil" in feature:  # shares 0-1
        return f"{value:.0%}"
    if isinstance(value, (int, float)) and abs(value) >= 1000:
        return f"{value:,.0f}"
    return f"{value:g}" if isinstance(value, float) else str(value)


def render_ranking_list(scoring: dict, inspected: set[str]) -> None:
    """Ranked areas as a quiet list: rank, district, score, two key values. Numbered and coloured like the map."""
    rows = []
    for rank, area in enumerate(scoring["top"][:5], start=1):
        color = RANK_COLORS[min(rank, len(RANK_COLORS)) - 1]
        values = " · ".join(f"{label(k)} {fmt(k, v)}" for k, v in list(area["values"].items())[:2])
        photo = " · photo checked" if area["h3"] in inspected else ""
        rows.append(
            f'<div class="rank-row"><span class="rank-dot" style="background:{color}">{rank}</span>'
            f'<div class="rank-main"><div class="rank-title">{area["district"]}</div>'
            f'<div class="rank-meta">{values}{photo}</div></div>'
            f'<div class="rank-score">{area["score"]:.0f}</div></div>'
        )
    st.markdown(f'<div class="rank-list">{"".join(rows)}</div>', unsafe_allow_html=True)
    excluded = scoring.get("excluded_after_photo_check", [])
    if excluded:
        reasons = "; ".join(ex["reason"] for ex in excluded)
        st.caption(f"Removed after the photo check (× on the map): {reasons}")


def render_ranking_table(scoring: dict) -> None:
    """Top areas with all raw values used for scoring."""
    rows = [
        {"rank": i, "district": a["district"], "score": a["score"],
         **{label(k): v for k, v in a["values"].items()}, "hexagon": a["h3"]}
        for i, a in enumerate(scoring["top"], start=1)
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.caption("Weights used: " + " · ".join(f"{label(k)} {v:.0%}" for k, v in scoring["weights_used"].items()))


def render_location_factors(scoring: dict) -> None:
    """All location factors from the domain catalog, and which of them this ranking took into account."""
    table = pd.DataFrame(coverage_table(list(scoring["weights_used"])))
    used = table["in this ranking"] != ""
    counts = table["data"].value_counts()
    st.markdown(f"**{int(used.sum())} of {len(table)} location factors** were considered in this ranking.")
    st.caption(
        f"{counts.get('covered', 0)} covered by data · {counts.get('proxy only', 0)} only through a proxy · "
        f"{counts.get('same everywhere in Berlin', 0)} the same everywhere in Berlin (cannot change a ranking) · "
        f"{counts.get('no open data', 0)} without open data (check yourself)."
    )
    st.dataframe(pd.concat([table[used], table[~used]]), hide_index=True)


def render_imagery(images: list[dict], removed: set[str] = frozenset()) -> None:
    """The aerial photos the model looked at, so the user can check its visual reading."""
    if not images:
        st.info("No aerial photos were inspected in this run.")
        return
    cols = st.columns(len(images))
    for col, im in zip(cols, images):
        mark = " · removed after photo check" if im["h3"] in removed else ""
        col.image(im["jpeg"], caption=f"{im['district']} · {im['h3']}{mark}", width="stretch")
    st.caption(
        f"Red outline = hexagon. Photo: {tools.AERIAL_SOURCE}. "
        "Findings in the analysis are the model's visual reading, not verified facts."
    )


def render_trace(trace: list[dict]) -> None:
    """Every tool call with its arguments and result, so each claim can be checked."""
    if not trace:
        st.write("No tools were called.")
    for t in trace:
        icon = ":material/check_circle:" if t["ok"] else ":material/error:"
        with st.expander(f"Step {t['step']} · {t['tool']} · {t['duration_s']} s" + ("" if t["ok"] else " · error"),
                         icon=icon):
            st.json({"arguments": t["arguments"], "result": t["result"]}, expanded=False)


def config_ready() -> tuple[bool, bool]:
    """Whether the secrets are configured (never their values)."""
    return config.get_secret("NEBIUS_API_KEY") is not None, config.get_secret("NEBIUS_MODEL") is not None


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


# --- Page layout ---

EXAMPLES = {
    "Döner shop": "I want to open my own döner shop. Lots of students and nightlife around, and not too many "
                    "other snack bars nearby.",
    "Warehouse": "We need a warehouse for our online shop, about 2000 m2, trucks come from the Autobahn, "
                   "we work at night.",
    "Bakery": "Small bakery with café seating, I want lots of people walking past in the morning.",
    "Daycare": "I want to open a private daycare (Kita) for about 40 children.",
    "Drive-thru": "We want to open a fast-food restaurant with a drive-thru, lots of car traffic and parking.",
}

CSS = """
<style>
[data-testid="stMainBlockContainer"] {max-width: 1180px; padding-top: 5rem;}
.hero-title {font-size: 2.2rem; font-weight: 600; letter-spacing: -0.03em; line-height: 1.1; margin: 0;}
.hero-sub {color: #8a95a5; font-size: 1rem; margin: .5rem 0 1.6rem 0;}
.rank-list {border-top: 1px solid #1f2834;}
.rank-row {display: flex; align-items: center; gap: .8rem; padding: .7rem 0; border-bottom: 1px solid #1f2834;}
.rank-dot {display: inline-flex; align-items: center; justify-content: center; flex: none; width: 24px; height: 24px;
           border-radius: 50%; color: #0e131a; font-weight: 700; font-size: .78rem;}
.rank-main {min-width: 0;}
.rank-title {font-weight: 500;}
.rank-meta {color: #8a95a5; font-size: .82rem; margin-top: .1rem;}
.rank-score {margin-left: auto; font-size: 1.1rem; font-weight: 600; font-variant-numeric: tabular-nums;}
.stats {display: flex; gap: 3rem; margin: 2.2rem 0 1.4rem 0;}
.stat-label {font-size: .78rem; color: #8a95a5;}
.stat-value {font-size: 1.5rem; font-weight: 600; letter-spacing: -0.01em;}
.st-key-analysis h1 {font-size: 1.25rem;} .st-key-analysis h2 {font-size: 1.1rem;}
.st-key-analysis h3 {font-size: 1rem;} .st-key-analysis h1, .st-key-analysis h2 {margin-top: 1.2rem;}
@media (max-width: 900px) {.stats {gap: 1.5rem; flex-wrap: wrap;}}
</style>
"""


def _use_example() -> None:
    """Copy the chosen example into the query box (runs before the page is redrawn)."""
    choice = st.session_state.get("example")
    if choice:
        st.session_state["query"] = EXAMPLES[choice]


def render_sidebar() -> bool:
    with st.sidebar:
        st.markdown("**How it works**")
        st.caption(
            "You describe your business. Nemotron 3.5 Super VL (open weights, Nebius Token Factory) turns it into "
            "criteria and weights, deterministic tools score 9,460 hexagons across Berlin, and the model checks "
            "2024 aerial photos of the top areas before it explains the result."
        )
        st.markdown("**Data**")
        st.caption("OpenStreetMap, VBB timetable, Zensus 2022, land values 2026, traffic counts 2023, aerial photos "
                   "2024. Open data only; sources in data/SOURCES.md.")
        st.markdown("**Limits**")
        st.caption("Scores are estimates, not rents or available plots. Every number comes from a tool result. "
                   "You make the decision.")
        key_ok, model_ok = config_ready()
        st.caption(f"API key {'set' if key_ok else 'missing'} · Model ID {'set' if model_ok else 'missing'}")
    return key_ok and model_ok


def render_hero() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="hero-title">siteseer</div>'
        '<div class="hero-sub">Where in Berlin should your business open? Describe it, get a ranked map.</div>',
        unsafe_allow_html=True,
    )


def start_run(agent_query: str, original: str) -> None:
    """Run the agent and store the result; also used by 'Run again with this profile'."""
    with st.spinner("Profiling your business, scoring Berlin, checking aerial photos…"):
        try:
            st.session_state["result"] = run_agent(agent_query)
            st.session_state["original_query"] = original
            st.session_state["run_no"] = st.session_state.get("run_no", 0) + 1
            st.session_state.pop("rerank", None)
        except Exception as exc:  # show the error instead of crashing the page
            st.session_state.pop("result", None)
            st.error(f"Model call failed: {type(exc).__name__}: {exc}")


def render_profile_editor(result: RunResult) -> None:
    """The profile the model recorded, split into what the user said and what the model assumed; editable."""
    profile = last_call_args(result.trace, "record_profile")
    st.markdown("**Your profile**")
    if not profile:
        st.caption("The model did not record a structured profile in this run; see the analysis for its profile.")
        return
    items = {i["field"]: i for i in profile.get("items", []) if isinstance(i, dict) and "field" in i}
    # A field the model did not record at all counts as assumed (empty), so the user can still fill it in.
    stated = [f for f in tools.PROFILE_FIELDS if f in items and not items[f].get("assumed")]
    assumed = [f for f in tools.PROFILE_FIELDS if f not in stated]
    run_no = st.session_state.get("run_no", 0)

    with st.form(f"profile_form_{run_no}", border=False):
        edited = {}

        st.markdown("**From your request**")
        if stated:
            st.caption("Taken from what you wrote.")
            for field in stated:
                edited[field] = st.text_input(tools.PROFILE_FIELDS[field], value=items[field]["value"],
                                              key=f"pf_{run_no}_{field}")
        else:
            st.caption("Nothing in your request matched these fields.")

        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown("**Assumed by the model**")
            st.badge("please check", color="orange")
        if assumed:
            st.caption("You did not mention these, so the model filled them in itself. They shape the ranking: "
                       "correct anything that is wrong, or clear a field to leave it open.")
            for field in assumed:
                edited[field] = st.text_input(tools.PROFILE_FIELDS[field], value=items.get(field, {}).get("value", ""),
                                              placeholder="not set", key=f"pf_{run_no}_{field}")
        else:
            st.caption("None: every field came from your request.")

        submitted = st.form_submit_button("Update the analysis with these values", type="primary")
        st.caption("After the update, everything in this form counts as stated by you.")
    if submitted:
        lines = "\n".join(f"- {tools.PROFILE_FIELDS[f]}: {v.strip()}" for f, v in edited.items() if v.strip())
        original = st.session_state.get("original_query", "")
        start_run(f"{original}\n\nProfile edited by the user (treat every value as stated):\n{lines}", original)
        st.rerun()


def render_weight_editor(result: RunResult) -> None:
    """Sliders for the weights of the current ranking; re-ranking reuses the deterministic tool, no model call."""
    args = last_call_args(result.trace, "score_areas")
    st.markdown("**Weights**")
    if not args or not args.get("criteria"):
        st.caption("No ranking to adjust in this run.")
        return
    run_no = st.session_state.get("run_no", 0)
    total = sum(float(c["weight"]) for c in args["criteria"]) or 1.0
    st.caption("Change how much each criterion counts. Re-ranking is instant and free (no model call).")
    new_weights = {}
    for c in args["criteria"]:
        arrow = "higher is better" if c["direction"] == "higher_is_better" else "lower is better"
        new_weights[c["feature"]] = st.slider(f"{label(c['feature'])} ({arrow})", 0, 100,
                                              round(100 * float(c["weight"]) / total), step=5,
                                              key=f"w_{run_no}_{c['feature']}")
    with st.container(horizontal=True):
        rerank = st.button("Re-rank with these weights", type="primary", disabled=sum(new_weights.values()) == 0)
        reset = st.button("Back to the model's weights", disabled="rerank" not in st.session_state)
    if rerank:
        new_args = {**args, "criteria": [{**c, "weight": new_weights[c["feature"]]} for c in args["criteria"]
                                         if new_weights[c["feature"]] > 0]}
        res = tools.run_tool("score_areas", json.dumps(new_args))
        if "error" in res or not res.get("top"):
            st.error(f"Re-ranking failed: {res.get('error') or res.get('note')}")
        else:
            st.session_state["rerank"] = {"run_no": run_no, "result": res}
            st.rerun()
    if reset:
        st.session_state.pop("rerank", None)
        st.rerun()


def render_query_card(ready: bool) -> None:
    query = st.text_area(
        "Describe your business",
        key="query",
        height=90,
        label_visibility="collapsed",
        placeholder="e.g. A döner shop near students and nightlife, with few competitors nearby",
    )
    with st.container(horizontal=True, vertical_alignment="center"):
        st.pills("Examples", list(EXAMPLES), key="example", on_change=_use_example, label_visibility="collapsed")
        run = st.button("Find locations", type="primary", disabled=not ready or not query.strip())
    if run:
        start_run(query.strip(), original=query.strip())
    if not ready:
        st.caption("The model is not configured: add NEBIUS_API_KEY and NEBIUS_MODEL to the app's secrets.")


def render_stats(scoring: dict) -> None:
    best = scoring["top"][0]
    stats = [("Best area", best["district"]), ("Score", f"{best['score']:.0f}"),
             ("Areas compared", f"{scoring['candidates']:,}")]
    items = "".join(f'<div><div class="stat-label">{k}</div><div class="stat-value">{v}</div></div>' for k, v in stats)
    st.markdown(f'<div class="stats">{items}</div>', unsafe_allow_html=True)


def render_results(result: RunResult) -> None:
    scoring = last_scoring(result.trace)
    rerank = st.session_state.get("rerank")
    reranked = bool(rerank and rerank.get("run_no") == st.session_state.get("run_no", 0))
    if reranked:
        scoring = rerank["result"]
    inspected = {im["h3"] for im in result.images}
    removed = {ex["h3"] for ex in (scoring or {}).get("excluded_after_photo_check", [])}

    if scoring:
        render_stats(scoring)
        if reranked:
            st.caption("Re-ranked with your weights (no model call). The analysis below refers to the model's "
                       "original weights.")
        left, right = st.columns([3, 2], gap="large")
        with left:
            render_map(scoring, inspected)
        with right:
            render_ranking_list(scoring, inspected)

    tabs = st.tabs(["Analysis", "Adjust", "Photos", "Factors", "Details"])
    with tabs[0], st.container(key="analysis"):
        st.markdown(result.answer)
    with tabs[1]:
        left, right = st.columns(2, gap="large")
        with left:
            render_profile_editor(result)
        with right:
            render_weight_editor(result)
    with tabs[2]:
        render_imagery(result.images, removed)
    with tabs[3]:
        if scoring:
            render_location_factors(scoring)
    with tabs[4]:
        if scoring:
            render_ranking_table(scoring)
        render_metrics(result)
        render_trace(result.trace)


def main() -> None:
    st.set_page_config(page_title="siteseer · Berlin location finder", page_icon=":material/map:", layout="wide",
                       initial_sidebar_state="collapsed")
    ready = render_sidebar()
    render_hero()
    render_query_card(ready)

    result: RunResult | None = st.session_state.get("result")
    # After a redeploy, Streamlit keeps open sessions alive: a stored result may come from an older app version
    # whose RunResult lacks newer fields (e.g. `images`). Drop it instead of crashing.
    # (Fields only, no isinstance: Streamlit reloads modules on code changes, so the class object changes too.)
    if result is not None and not all(hasattr(result, f) for f in RUN_FIELDS):
        st.session_state.pop("result", None)
        result = None
        st.info("The app was updated since your last run. Please run your query again.")
    if result:
        render_results(result)


if __name__ == "__main__":
    main()
