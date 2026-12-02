"""Streamlit UI: query input, map, ranked list, explanation, tool trace, and per-run latency/tokens/cost.

Layout: sidebar (how it works, model, data, config status), hero with badges, query card with examples, then the
result: key numbers, map next to ranked cards, and tabs for analysis, aerial photos, location factors, all values
and the tool trace with run metrics. Theme: .streamlit/config.toml.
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
# Fields of agent.RunResult this page reads; used to detect results stored by an older app version.
RUN_FIELDS = [f.name for f in dataclasses.fields(RunResult)]
# Dark page and map: rank 1 is the brightest blue, lower ranks fade (ranks beyond the list reuse the last one).
RANK_COLORS = ["#a8d8ff", "#7cbcff", "#559fe8", "#3c84cc", "#2f6aa6", "#285684", "#22476b"]
RANK_TEXT = "#0e131a"  # dark numbers on the light badges
REMOVED_COLOR = "#ff6b5e"
# Darkens the OpenStreetMap tiles inside the map (same data and attribution, no extra tile provider).
DARK_TILES_CSS = ("<style>.leaflet-tile-pane{filter:invert(100%) hue-rotate(180deg) brightness(92%) contrast(88%) "
                  "saturate(60%);} .leaflet-container{background:#0e131a;}</style>")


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
    st_folium(fmap, height=560, use_container_width=True, returned_objects=[])  # no reruns on map clicks
    st.caption("Map: © OpenStreetMap contributors. Hexagons ≈ 0.1 km². Hover for values.")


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


def render_ranking_cards(scoring: dict, inspected: set[str]) -> None:
    """Ranked areas as compact cards, numbered and coloured like the map."""
    for rank, area in enumerate(scoring["top"][:5], start=1):
        color = RANK_COLORS[min(rank, len(RANK_COLORS)) - 1]
        with st.container(border=True):
            st.markdown(
                f'<div class="area-row"><span class="rank-badge" style="background:{color}">{rank}</span>'
                f'<span class="area-title">{area["district"]}</span>'
                f'<span class="area-score">{area["score"]:.0f}</span></div>',
                unsafe_allow_html=True,
            )
            st.progress(min(max(area["score"] / 100, 0.0), 1.0))
            key_values = [f"{label(k)}: {fmt(k, v)}" for k, v in list(area["values"].items())[:3]]
            photo = ["aerial photo checked"] if area["h3"] in inspected else []
            st.caption(" · ".join(key_values + photo))
    excluded = scoring.get("excluded_after_photo_check", [])
    if excluded:
        lines = "\n".join(f"- {ex['reason']}" for ex in excluded)
        st.warning(f"**{len(excluded)} removed after the photo check** (red × on the map), then re-ranked:\n{lines}")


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
[data-testid="stMainBlockContainer"] {max-width: 1320px; padding-top: 4.2rem;}
.hero-title {font-size: 2.7rem; font-weight: 700; letter-spacing: -0.03em; line-height: 1.1; margin: 0;}
.hero-title span {color: #7cbcff;}
.hero-sub {color: #9aa5b4; font-size: 1.08rem; margin: .35rem 0 .6rem 0; max-width: 46rem;}
.area-row {display: flex; align-items: center; gap: .55rem; margin-bottom: .15rem;}
.rank-badge {display: inline-flex; align-items: center; justify-content: center; flex: none; width: 28px;
             height: 28px; border-radius: 50%; color: #0e131a; font-weight: 700; font-size: .85rem;}
.area-title {font-weight: 600; font-size: 1rem;}
.area-score {margin-left: auto; font-weight: 700; font-size: 1.15rem; color: #7cbcff;}
.muted {color: #8a95a5; font-size: .85rem; font-weight: 400;}
.kpi-row {display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .75rem; margin-bottom: 1rem;}
.kpi {background: #141b24; border: 1px solid #263140; border-radius: .75rem; padding: .7rem .9rem;}
.kpi-label {font-size: .78rem; color: #8a95a5; margin-bottom: .2rem;}
.kpi-value {font-size: 1.3rem; font-weight: 650; line-height: 1.25; overflow-wrap: anywhere;}
.st-key-analysis h1 {font-size: 1.35rem;} .st-key-analysis h2 {font-size: 1.2rem;}
.st-key-analysis h3 {font-size: 1.05rem;} .st-key-analysis h1, .st-key-analysis h2 {margin-top: 1rem;}
@media (max-width: 900px) {.kpi-row {grid-template-columns: repeat(2, minmax(0, 1fr));}}
.section-label {font-size: .78rem; font-weight: 600; letter-spacing: .08em; text-transform: uppercase;
                color: #8a95a5; margin: 1.4rem 0 .4rem 0;}
</style>
"""


def _use_example() -> None:
    """Copy the chosen example into the query box (runs before the page is redrawn)."""
    choice = st.session_state.get("example")
    if choice:
        st.session_state["query"] = EXAMPLES[choice]


def render_sidebar() -> bool:
    with st.sidebar:
        st.markdown("### How it works")
        st.markdown(
            "1. **Describe** your business in plain words.\n"
            "2. **Nemotron** turns it into a profile, picks criteria and weights.\n"
            "3. **Deterministic tools** score 9,460 hexagons across Berlin.\n"
            "4. The model **looks at aerial photos** of the top areas and drops places that cannot work.\n"
            "5. You get a ranked map with a sourced explanation."
        )
        st.markdown("### Model")
        st.markdown("NVIDIA **Nemotron 3.5 Super VL** (open weights) via Nebius Token Factory.")
        st.markdown("### Open data")
        st.caption(
            "OpenStreetMap · VBB timetable · Zensus 2022 · Bodenrichtwerte 2026 · Verkehrsmengen 2023 · "
            "Berlin aerial photos 2024. Sources and licences: data/SOURCES.md."
        )
        st.markdown("### Responsible use")
        st.caption(
            "Scores are estimates from open data, not rents or available plots. Every number comes from a tool "
            "result and every run shows its trace. You make the decision."
        )
        key_ok, model_ok = config_ready()
        st.divider()
        st.caption(f"API key: {'set' if key_ok else 'missing'} · Model ID: {'set' if model_ok else 'missing'}")
    return key_ok and model_ok


def render_hero() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="hero-title">site<span>seer</span></div>'
        '<div class="hero-sub">Find the right place in Berlin for your business, from a döner shop to a warehouse. '
        "Describe what you need and get a ranked map with a sourced explanation for every score.</div>",
        unsafe_allow_html=True,
    )
    with st.container(horizontal=True, gap="small"):
        st.badge("Berlin, 12 districts", icon=":material/location_on:", color="blue")
        st.badge("Open data only", icon=":material/public:", color="green")
        st.badge("Nemotron 3.5 Super VL", icon=":material/visibility:", color="violet")
        st.badge("Checks aerial photos", icon=":material/satellite_alt:", color="orange")


def render_query_card(ready: bool) -> None:
    with st.container(border=True):
        st.pills("Try an example", list(EXAMPLES), key="example", on_change=_use_example)
        query = st.text_area(
            "Describe your business and what the place needs",
            key="query",
            height=100,
            placeholder="e.g. I want to open a döner shop near students and nightlife, with few competitors nearby",
        )
        with st.container(horizontal=True, horizontal_alignment="right"):
            run = st.button("Find locations", type="primary", icon=":material/search:",
                            disabled=not ready or not query.strip())
    if run:
        with st.spinner("Nemotron is profiling your business, scoring Berlin and checking aerial photos…"):
            try:
                st.session_state["result"] = run_agent(query.strip())
            except Exception as exc:  # show the error instead of crashing the page
                st.session_state.pop("result", None)
                st.error(f"Model call failed: {type(exc).__name__}: {exc}")
    if not ready:
        st.caption("The model is not configured: add NEBIUS_API_KEY and NEBIUS_MODEL to the app's secrets.")


def render_empty_state() -> None:
    st.markdown('<div class="section-label">What you get</div>', unsafe_allow_html=True)
    cols = st.columns(3)
    cards = [
        (":material/map:", "A ranked map", "The best hexagons for your business across all of Berlin, "
                                            "with the values behind every score."),
        (":material/satellite_alt:", "A visual check", "The model looks at 2024 aerial photos of the top areas and "
                                                       "removes places that cannot work, such as parks or palaces."),
        (":material/fact_check:", "Honest gaps", "What the data covers, what is only a proxy and what you still "
                                                 "need to check yourself, such as rent and availability."),
    ]
    for col, (icon, title, text) in zip(cols, cards):
        with col.container(border=True):
            st.markdown(f"#### {icon} {title}")
            st.caption(text)


def render_kpis(result: RunResult, scoring: dict | None) -> None:
    best = scoring["top"][0] if scoring else None
    removed = len((scoring or {}).get("excluded_after_photo_check", []))
    values = [
        ("Best area", best["district"] if best else "n/a"),
        ("Top score", f"{best['score']:.0f} / 100" if best else "n/a"),
        ("Areas compared", f"{scoring['candidates']:,}" if scoring else "n/a"),
        ("Photos checked", f"{len(result.images)}" + (f" · {removed} removed" if removed else "")),
        ("Time · cost", f"{result.latency_s:.0f} s · " + ("n/a" if result.cost_usd is None else f"${result.cost_usd:.3f}")),
    ]
    cards = "".join(f'<div class="kpi"><div class="kpi-label">{name}</div><div class="kpi-value">{value}</div></div>'
                    for name, value in values)
    st.markdown(f'<div class="kpi-row">{cards}</div>', unsafe_allow_html=True)


def render_results(result: RunResult) -> None:
    scoring = last_scoring(result.trace)
    inspected = {im["h3"] for im in result.images}
    removed = {ex["h3"] for ex in (scoring or {}).get("excluded_after_photo_check", [])}

    st.markdown('<div class="section-label">Result</div>', unsafe_allow_html=True)
    render_kpis(result, scoring)
    if scoring:
        left, right = st.columns([3, 2], gap="medium")
        with left:
            render_map(scoring, inspected)
        with right:
            render_ranking_cards(scoring, inspected)

    tabs = st.tabs(["Analysis", f"Aerial photos ({len(result.images)})", "Location factors", "All values",
                    "How it was computed"])
    with tabs[0], st.container(key="analysis"):
        st.markdown(result.answer)
    with tabs[1]:
        render_imagery(result.images, removed)
    with tabs[2]:
        if scoring:
            render_location_factors(scoring)
    with tabs[3]:
        if scoring:
            render_ranking_table(scoring)
    with tabs[4]:
        render_metrics(result)
        st.markdown("**Tool trace**: every call the model made, with arguments and results.")
        render_trace(result.trace)


def main() -> None:
    st.set_page_config(page_title="siteseer · Berlin location finder", page_icon=":material/map:", layout="wide")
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
    else:
        render_empty_state()


if __name__ == "__main__":
    main()
