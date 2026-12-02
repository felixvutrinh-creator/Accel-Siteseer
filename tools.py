"""Deterministic tool functions the agent can call, plus their JSON schemas.

Data: one row per H3 hexagon (~0.1 km2) with features per district, read from geo/output/<district>/features.csv
(produced by geo/standorte.py on the Geo2 branch). Tools return compact summaries (counts, stats, top N),
never full tables. If the data is missing, the tool says so instead of guessing.
Arguments are validated with Pydantic; invalid input and errors are returned as tool results so the model can
correct itself.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, ValidationError

import config

# --- Feature catalog: the only columns the model may use. Meaning and units follow geo/standorte.py. ---
# Left out: oepnv_haltestellen (OSM stop count) duplicates the more reliable vbb_haltestellen.
FEATURES: dict[str, str] = {
    # Location and land use
    "gewerbe_anteil": "Share of the hexagon covered by industrial/commercial land use (OSM), 0-1",
    "wohn_anteil": "Share of the hexagon covered by residential land use (OSM), 0-1; proxy for noise conflicts",
    "autobahn_km": "Straight-line distance from hexagon centre to nearest Autobahn junction (OSM), km",
    "lagerhallen": "Number of existing warehouse/industrial buildings in the hexagon (OSM), count",
    # People and footfall
    "einwohner": "Residents in the hexagon (Zensus 2022), persons; proxy for local customer density",
    "vbb_haltestellen": "Distinct public transport stops in the hexagon (VBB timetable), count; footfall and staff access",
    "schulen_unis": "Schools, universities and colleges in the hexagon (OSM), count; students as customers",
    "buero_arbeitsplaetze": "Offices in the hexagon (OSM), count; proxy for daytime workers",
    "einzelhandel": "Shops in the hexagon (OSM), count; proxy for shopping footfall",
    "nachtleben": "Nightclubs, bars and pubs in the hexagon (OSM), count; evening and night footfall",
    # Competition and neighbours
    "konkurrenz_imbiss": "Fast-food outlets in the hexagon (OSM), count; direct competitors for snack/takeaway food",
    "restaurants": "Restaurants and cafés in the hexagon (OSM), count; food competition or a food cluster (bars/pubs are in nachtleben)",
    # Same counts within ~600 m of the hexagon centre (hexagon + 2 H3 rings, city-wide): use these for competition
    # and footfall, because customers and competitors next door matter as much as those in the same hexagon.
    "konkurrenz_imbiss_600m": "Fast-food outlets within ~600 m (OSM), count; direct competitors nearby",
    "imbiss_je_10k_einwohner_1km": "Fast-food outlets per 10,000 residents within ~1 km (OSM / Zensus 2022), ratio; competition RELATIVE to demand. Prefer this over raw competitor counts: few competitors often just means few customers. Missing where < 1,000 residents",
    "restaurants_600m": "Restaurants and cafés within ~600 m (OSM), count",
    "einzelhandel_600m": "Shops within ~600 m (OSM), count; shopping footfall nearby",
    "nachtleben_600m": "Nightclubs, bars and pubs within ~600 m (OSM), count",
    "buero_arbeitsplaetze_600m": "Offices within ~600 m (OSM), count; daytime workers nearby",
    "schulen_unis_600m": "Schools, universities and colleges within ~600 m (OSM), count",
    "lagerhallen_600m": "Warehouse/industrial buildings within ~600 m (OSM), count; logistics cluster",
    "vbb_haltestellen_600m": "Distinct public transport stops within ~600 m (VBB timetable), count",
    # Catchment, age and cost level
    "einwohner_1km": "Residents within ~1 km (Zensus 2022, as of 15 May 2022), persons; catchment size",
    "anteil_unter18": "Share of residents under 18 (Zensus 2022, as of 15 May 2022), 0-1; families with children",
    "anteil_18_29": "Share of residents aged 18-29 (Zensus 2022, as of 15 May 2022), 0-1; students and young adults",
    "anteil_ab65": "Share of residents aged 65+ (Zensus 2022, as of 15 May 2022), 0-1; seniors",
    "bodenrichtwert": "Land value, EUR/m2 (Bodenrichtwerte Berlin, as of 1 Jan 2026); proxy for the cost level of the area, NOT a rent",
    "gewerbe_amtlich_anteil": "Share of the hexagon in land-value zones whose official predominant use is commercial/industrial (Gutachterausschuss Berlin, 1 Jan 2026), 0-1; more reliable than gewerbe_anteil (OSM) for where businesses with noise or trucks fit",
    "kern_misch_anteil": "Share of the hexagon in core/mixed-use zones (M1 Kerngebiet, M2 Mischgebiet; Gutachterausschuss Berlin, 1 Jan 2026), 0-1; where shops, food and services typically sit next to housing",
    # Building size (OSM footprints of buildings tagged warehouse/industrial; not all halls are tagged, and these are existing buildings, NOT available space)
    "lagerflaeche_m2": "Total footprint of warehouse/industrial buildings in the hexagon (OSM), m2",
    "lagerflaeche_600m_m2": "Total footprint of warehouse/industrial buildings within ~600 m (OSM), m2; size of the logistics/industrial cluster",
    # Public transport quality (VBB timetable, weekday Wed 9 Dec 2026, 06-22h): better than counting stops
    "oepnv_abfahrten_h": "Public transport departures per hour in the hexagon (all stops, weekday 06-22h, VBB timetable), count/h",
    "oepnv_abfahrten_600m_h": "Public transport departures per hour within ~600 m (weekday 06-22h, VBB timetable), count/h; best single measure of transit access and footfall from transit",
    # Age shares over ~600 m: available for 99 % of populated hexagons and less noisy than per hexagon
    "anteil_unter18_600m": "Share of residents under 18 within ~600 m (Zensus 2022, as of 15 May 2022), 0-1",
    "anteil_18_29_600m": "Share of residents aged 18-29 within ~600 m (Zensus 2022, as of 15 May 2022), 0-1",
    "anteil_ab65_600m": "Share of residents aged 65+ within ~600 m (Zensus 2022, as of 15 May 2022), 0-1",
    "groesste_halle_600m_m2": "Footprint of the largest warehouse/industrial building within ~600 m (OSM), m2; shows where halls of the requested size exist at all",
}
FeatureName = Literal[tuple(FEATURES)]  # the model can only name features from the catalog

# What the data cannot answer yet; repeated in tool results so the model reports it.
DATA_GAPS = [
    "No rent data: rent is not part of the score.",
    "OSM counts (shops, offices, fast food, ...) can be incomplete; they are proxies, not measured footfall.",
    "No travel-time data: autobahn_km is straight-line distance, not driving time.",
    "Hexagons are not available plots; check real availability with a broker. Hall sizes describe existing buildings, not free space.",
    "Population and age data are from Zensus 2022 (as of 15 May 2022); areas built since then are underestimated.",
    "Missing values (e.g. age data suppressed for privacy, no land value on water/railway land) are filled with the candidates' median.",
]


class DataUnavailable(Exception):
    """Raised when no processed feature files exist."""


@lru_cache(maxsize=4)
def load_features(geo_dir: Path = config.GEO_OUTPUT_DIR) -> pd.DataFrame:
    """All district feature files combined into one table (cached per directory)."""
    files = sorted(geo_dir.glob("*/features.csv"))
    if not files:
        raise DataUnavailable(f"No feature data found ({geo_dir.relative_to(config.ROOT_DIR)}/*/features.csv).")
    return pd.concat([pd.read_csv(f) for f in files], ignore_index=True)


# --- Argument models (one per tool). Field descriptions end up in the JSON schema the model sees. ---


class Filter(BaseModel):
    feature: FeatureName
    op: Literal[">=", "<="]
    value: float


class AreaCandidatesArgs(BaseModel):
    """Count the hexagons that pass hard filters, per district, with feature statistics. Call this first to see
    which districts have data and how strict filters can be before scoring."""

    districts: list[str] | None = Field(None, description="District names to include; omit for all available.")
    filters: list[Filter] = Field(default_factory=list, description="Hard limits, e.g. autobahn_km <= 3.")


class Criterion(BaseModel):
    feature: FeatureName
    weight: float = Field(gt=0, description="Relative importance; weights are rescaled to sum to 1.")
    direction: Literal["higher_is_better", "lower_is_better"]


class ScoreAreasArgs(BaseModel):
    """Rank hexagons by a weighted score of the given criteria (each feature min-max normalised across all
    candidates, then weighted, 0-100). Returns the top hexagons with raw values and per-criterion contribution."""

    criteria: list[Criterion] = Field(min_length=1)
    districts: list[str] | None = Field(None, description="District names to include; omit for all available.")
    filters: list[Filter] = Field(default_factory=list, description="Hard limits applied before scoring.")
    top_n: int = Field(5, ge=1, le=10)


# --- Tool functions ---


def _select(df: pd.DataFrame, districts: list[str] | None, filters: list[Filter]) -> pd.DataFrame:
    """Rows in the requested districts that pass all filters. Raises ValueError for unknown districts."""
    if districts:
        unknown = sorted(set(districts) - set(df["bezirk"]))
        if unknown:
            raise ValueError(f"Unknown or not yet processed districts: {unknown}. Available: {sorted(df['bezirk'].unique())}")
        df = df[df["bezirk"].isin(districts)]
    for f in filters:
        df = df[df[f.feature] >= f.value] if f.op == ">=" else df[df[f.feature] <= f.value]
    return df


def get_area_candidates(args: AreaCandidatesArgs) -> dict:
    df = load_features()
    sel = _select(df, args.districts, args.filters)
    stats = {
        feat: {"min": round(float(sel[feat].min()), 3), "median": round(float(sel[feat].median()), 3),
               "max": round(float(sel[feat].max()), 3)}
        for feat in FEATURES
    } if len(sel) else {}
    return {
        "available_districts": sorted(df["bezirk"].unique()),
        "hexagons_total": int(len(df)),
        "candidates": int(len(sel)),
        "candidates_per_district": {k: int(v) for k, v in sel["bezirk"].value_counts().items()},
        "feature_stats_of_candidates": stats,
        "data_gaps": DATA_GAPS,
    }


def score_areas(args: ScoreAreasArgs) -> dict:
    sel = _select(load_features(), args.districts, args.filters).copy()
    if sel.empty:
        return {"candidates": 0, "top": [], "note": "No hexagon passes the filters. Relax a filter and retry."}

    total_weight = sum(c.weight for c in args.criteria)
    sel["score"] = 0.0
    filled: dict[str, int] = {}
    for c in args.criteria:
        col = sel[c.feature].astype(float)
        if col.isna().any():  # a NaN would make the whole score NaN and silently drop the hexagon from the ranking
            filled[c.feature] = int(col.isna().sum())
            col = col.fillna(col.median() if col.notna().any() else 0.0)
        span = col.max() - col.min()
        norm = (col - col.min()) / span if span > 0 else col * 0.0
        if c.direction == "lower_is_better":
            norm = 1 - norm
        sel[f"_part_{c.feature}"] = 100 * (c.weight / total_weight) * norm
        sel["score"] += sel[f"_part_{c.feature}"]

    top = sel.nlargest(args.top_n, "score")
    return {
        "candidates": int(len(sel)),
        "weights_used": {c.feature: round(c.weight / total_weight, 3) for c in args.criteria},
        "method": "min-max normalisation across all candidates; score = sum(weight * normalised value) * 100",
        "missing_values_filled_with_median": filled,
        "top": [
            {
                "h3": row["h3"],
                "district": row["bezirk"],
                "score": round(float(row["score"]), 1),
                "values": {c.feature: (None if pd.isna(row[c.feature]) else round(float(row[c.feature]), 3))
                           for c in args.criteria},
                "points_per_criterion": {c.feature: round(float(row[f"_part_{c.feature}"]), 1) for c in args.criteria},
            }
            for _, row in top.iterrows()
        ],
        "data_gaps": DATA_GAPS,
    }


# --- Registry, schemas and dispatcher ---

TOOLS = {
    "get_area_candidates": (AreaCandidatesArgs, get_area_candidates),
    "score_areas": (ScoreAreasArgs, score_areas),
}


def _inline_refs(schema: dict) -> dict:
    """Replace Pydantic's $ref/$defs with the inlined definitions (plainer schema for the model server)."""
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def _feature_help() -> str:
    return " Features: " + "; ".join(f"{k}: {v}" for k, v in FEATURES.items()) + "."


TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": (model.__doc__ or "").strip() + _feature_help(),
            "parameters": _inline_refs(model.model_json_schema()),
        },
    }
    for name, (model, _) in TOOLS.items()
]


def run_tool(name: str, arguments_json: str) -> dict:
    """Validate arguments and run a tool. Never raises: errors come back as {"error": ...} for the model."""
    if name not in TOOLS:
        return {"error": f"Unknown tool '{name}'. Available: {list(TOOLS)}"}
    model, func = TOOLS[name]
    try:
        args = model.model_validate_json(arguments_json or "{}")
    except ValidationError as exc:
        details = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        return {"error": "Invalid arguments", "details": details}
    try:
        return func(args)
    except DataUnavailable as exc:
        return {"error": str(exc), "data_gap": True, "note": "Tell the user no area data is loaded yet."}
    except ValueError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # unexpected bug: report it, don't crash the run
        return {"error": f"Tool failed: {type(exc).__name__}: {exc}"}


# TODO (needs data): compute_reach(origin, minutes) -- population reachable within X driving minutes.
# TODO (needs data): get_rent_estimate(area) -- rough rent range, always flagged as an estimate.
# TODO (optional, after core works): challenge_top_pick(...) -- ranking stability under changed weights.
