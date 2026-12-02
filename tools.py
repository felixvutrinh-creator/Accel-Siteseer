"""Deterministic tool functions the agent can call, plus their JSON schemas.

Data: one row per H3 hexagon (~0.1 km2) with features per district, read from geo/output/<district>/features.csv
(produced by geo/standorte.py on the Geo2 branch). Tools return compact summaries (counts, stats, top N),
never full tables. If the data is missing, the tool says so instead of guessing.
inspect_site_imagery fetches an open aerial photo; the agent loop attaches it so a vision model can look at it.
Arguments are validated with Pydantic; invalid input and errors are returned as tool results so the model can
correct itself.
"""

import io
import json
import math
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Literal

import pandas as pd
from PIL import Image, ImageDraw  # Pillow ships with Streamlit, no extra dependency
from pydantic import BaseModel, Field, ValidationError

import config
from src.standortfaktoren import check_catalog, factor_summary

# --- Feature catalog: the only columns the model may use. Meaning and units follow geo/standorte.py. ---
# Kept small on purpose: with ~36 near-duplicate features the model kept picking noisy per-hexagon versions
# (e.g. age share per hexagon, missing for half of Berlin) over the reliable ones. Excluded columns stay in the
# data and are listed in EXCLUDED_FEATURES with the reason.
FEATURES: dict[str, str] = {
    # Land use, access and cost level
    "gewerbe_amtlich_anteil": "Share of the hexagon in land-value zones whose official predominant use is commercial/industrial (Gutachterausschuss Berlin, 1 Jan 2026), 0-1; where businesses with noise or trucks fit",
    "kern_misch_anteil": "Share of the hexagon in core/mixed-use zones (M1 Kerngebiet, M2 Mischgebiet; Gutachterausschuss Berlin, 1 Jan 2026), 0-1; where shops, food and services typically sit next to housing",
    "wohn_anteil": "Share of the hexagon covered by residential land use (OSM), 0-1; proxy for noise conflicts",
    "autobahn_km": "Straight-line distance from hexagon centre to nearest Autobahn junction (OSM), km",
    "bodenrichtwert": "Land value, EUR/m2 (Bodenrichtwerte Berlin, as of 1 Jan 2026); proxy for the cost level of the area, NOT a rent",
    # Customers and footfall within ~600 m / ~1 km (hexagon + surrounding rings, city-wide)
    "einwohner_1km": "Residents within ~1 km (Zensus 2022, as of 15 May 2022), persons; catchment size",
    "anteil_unter18_600m": "Share of residents under 18 within ~600 m (Zensus 2022), 0-1; families with children",
    "anteil_18_29_600m": "Share of residents aged 18-29 within ~600 m (Zensus 2022), 0-1; students and young adults",
    "anteil_ab65_600m": "Share of residents aged 65+ within ~600 m (Zensus 2022), 0-1; seniors",
    "oepnv_abfahrten_600m_h": "Public transport departures per hour within ~600 m (weekday 06-22h, VBB timetable), count/h; transit access and footfall from transit",
    "einzelhandel_600m": "Shops within ~600 m (OSM), count; shopping footfall nearby",
    "buero_arbeitsplaetze_600m": "Offices within ~600 m (OSM), count; daytime workers nearby",
    "schulen_unis_600m": "Schools, universities and colleges within ~600 m (OSM), count; students and pupils nearby",
    "nachtleben_600m": "Nightclubs, bars and pubs within ~600 m (OSM), count; evening and night footfall",
    "restaurants_600m": "Restaurants and cafés within ~600 m (OSM), count; food competition or a food cluster",
    # Competition relative to demand
    "imbiss_je_10k_einwohner_1km": "Fast-food outlets per 10,000 residents within ~1 km (OSM / Zensus 2022), ratio; competition for snack/takeaway food relative to demand (few outlets in absolute terms often just means few customers). Missing where < 1,000 residents",
    # Existing warehouse/industrial buildings (OSM footprints; existing buildings, NOT available space)
    "lagerflaeche_m2": "Total footprint of warehouse/industrial buildings in the hexagon (OSM), m2",
    "lagerflaeche_600m_m2": "Total footprint of warehouse/industrial buildings within ~600 m (OSM), m2; size of the logistics/industrial cluster",
    # Car traffic, bikes, parking and social infrastructure nearby (Geo3)
    "verkehr_kfz_tag": "Cars per weekday on the busiest counted main road in the hexagon (Verkehrsmengen DTVw 2023, Senate Berlin), vehicles/day; 0 = no counted main road (side streets only). Visibility and drive-by customers",
    "verkehr_rad_tag": "Bicycles per weekday (12 h) on the busiest counted road in the hexagon (Verkehrsmengen 2023), bikes/day; 0 = no counted road",
    "parkflaeche_600m_m2": "Total area of public/customer parking lots within ~600 m (OSM), m2; parking for car-based customers",
    "kitas_600m": "Kindergartens and childcare within ~600 m (OSM), count; family-friendly area, demand for family services",
    "gesundheit_600m": "Doctors, dentists, pharmacies, clinics and hospitals within ~600 m (OSM), count; medical supply, also a health-sector cluster",
    "hochschulen_600m": "University and college buildings within ~600 m (OSM), count; research nearby, students",
    "groesste_halle_600m_m2": "Footprint of the largest warehouse/industrial building within ~600 m (OSM), m2; shows where halls of the requested size exist at all",
}

# Columns in the data that the model does NOT see, and why (kept for the domain expert and the map/eval).
EXCLUDED_FEATURES: dict[str, str] = {
    "anteil_unter18": "per hexagon, missing for ~49 % of hexagons -> use anteil_unter18_600m",
    "anteil_18_29": "per hexagon, missing for ~49 % of hexagons -> use anteil_18_29_600m",
    "anteil_ab65": "per hexagon, missing for ~49 % of hexagons -> use anteil_ab65_600m",
    "konkurrenz_imbiss": "raw count in one small hexagon -> use imbiss_je_10k_einwohner_1km",
    "konkurrenz_imbiss_600m": "raw count ignores demand -> use imbiss_je_10k_einwohner_1km",
    "restaurants": "per hexagon, noisy -> use restaurants_600m",
    "einzelhandel": "per hexagon, noisy -> use einzelhandel_600m",
    "buero_arbeitsplaetze": "per hexagon, noisy -> use buero_arbeitsplaetze_600m",
    "schulen_unis": "per hexagon, noisy -> use schulen_unis_600m",
    "nachtleben": "per hexagon, noisy -> use nachtleben_600m",
    "einwohner": "per hexagon -> use einwohner_1km (catchment)",
    "vbb_haltestellen": "stop count -> use oepnv_abfahrten_600m_h (departures)",
    "vbb_haltestellen_600m": "stop count -> use oepnv_abfahrten_600m_h (departures)",
    "oepnv_abfahrten_h": "per hexagon -> use oepnv_abfahrten_600m_h",
    "oepnv_haltestellen": "OSM stop count, duplicates the VBB timetable data",
    "oepnv_haltestellen_600m": "OSM stop count, duplicates the VBB timetable data",
    "gewerbe_anteil": "OSM land use -> use gewerbe_amtlich_anteil (official)",
    "lagerhallen": "building count -> use lagerflaeche_m2 (footprint)",
    "lagerhallen_600m": "building count -> use lagerflaeche_600m_m2 / groesste_halle_600m_m2",
    "parkplaetze_600m": "count of parking lots -> use parkflaeche_600m_m2 (area)",
    "bauland_anteil": "applied automatically: score_areas drops hexagons below MIN_BAULAND_ANTEIL",
}
FeatureName = Literal[tuple(FEATURES)]  # the model can only name features from the catalog
_unknown = check_catalog(set(FEATURES) | set(EXCLUDED_FEATURES))  # src/config.py may name visible or excluded columns
assert not _unknown, f"src/config.py catalog problems: {_unknown}"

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


def load_features() -> pd.DataFrame:
    """All district feature files in config.GEO_OUTPUT_DIR combined into one table."""
    return _load_dir(Path(config.GEO_OUTPUT_DIR))


@lru_cache(maxsize=4)
def _load_dir(geo_dir: Path) -> pd.DataFrame:
    """Read and cache the feature files of one directory (the eval can point config.GEO_OUTPUT_DIR elsewhere)."""
    files = sorted(geo_dir.glob("*/features.csv"))
    if not files:
        raise DataUnavailable(f"No feature data found ({geo_dir.name}/*/features.csv).")
    # _folder remembers which district folder a row came from (needed to find its hexagon outline)
    return pd.concat([pd.read_csv(f).assign(_folder=f.parent.name) for f in files], ignore_index=True)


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
    exclude: list["Exclusion"] = Field(
        default_factory=list,
        description="Hexagons to leave out because an aerial photo showed they cannot work for this customer "
                    "(e.g. park, palace, water, cemetery, sports ground). Re-run with the same criteria and filters.",
    )


class Exclusion(BaseModel):
    h3: str = Field(description="Hexagon id from an earlier score_areas result.")
    reason: str = Field(min_length=3, max_length=400, description="Short reason based on what the photo showed.")


PROFILE_FIELDS = {
    "business_type": "Business type",
    "space_needed": "Space needed",
    "budget": "Budget or rent ceiling",
    "target_customers": "Target customers and where they are",
    "competition": "Competitors to avoid or clusters to join",
    "transport": "Supplier and transport needs",
    "must_haves": "Must-haves",
    "exclusions": "Exclusions",
}
ProfileFieldName = Literal[tuple(PROFILE_FIELDS)]


class ProfileItem(BaseModel):
    field: ProfileFieldName
    value: str = Field(max_length=300, description="Short value in plain words, e.g. '400 m2' or 'students, nightlife'.")
    assumed: bool = Field(description="true if the user did not state this and you filled it in as an assumption.")


class RecordProfileArgs(BaseModel):
    """Record the customer profile you derived from the request, one item per field, before any other tool.
    Mark every value the user did not state as assumed=true. The user sees this profile and can edit it."""

    items: list[ProfileItem] = Field(min_length=1)


class InspectImageryArgs(BaseModel):
    """Attach the 2024 aerial photo of one hexagon (outlined in red, about 600 m x 600 m, north up) so you can look
    at it yourself. Use it after score_areas on the top candidates to check the ranking against reality: building
    types, loading yards, shop frontage, green space, homes nearby, roads, water. Also returns the hexagon's feature
    values so you can compare what you see with the data."""

    h3: str = Field(description="Hexagon id taken from a score_areas result.")


# --- Tool functions ---


def record_profile(args: RecordProfileArgs) -> dict:
    """Deterministic echo: the profile is stored in the trace, where the app reads it for the editable form."""
    missing = [f for f in PROFILE_FIELDS if f not in {i.field for i in args.items}]
    return {"recorded": len(args.items), "missing_fields": missing,
            "note": "Profile recorded. Continue with get_area_candidates."}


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


MIN_BAULAND_ANTEIL = 0.25  # below this a hexagon is mostly park, palace, cemetery, forest or water


def score_areas(args: ScoreAreasArgs) -> dict:
    sel = _select(load_features(), args.districts, args.filters).copy()
    excluded = [{"h3": e.h3, "reason": e.reason} for e in args.exclude if e.h3 in set(sel["h3"])]
    unknown = [e.h3 for e in args.exclude if e.h3 not in set(sel["h3"])]
    if unknown:
        raise ValueError(f"exclude contains ids that are not candidates: {unknown}. Use h3 ids from score_areas.")
    # Never recommend places where nothing can be built (e.g. a McDonald's in the Charlottenburg palace garden)
    not_building_land = int((sel["bauland_anteil"] < MIN_BAULAND_ANTEIL).sum())
    sel = sel[(sel["bauland_anteil"] >= MIN_BAULAND_ANTEIL) & ~sel["h3"].isin({e["h3"] for e in excluded})]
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
        "excluded_not_building_land": not_building_land,
        "excluded_after_photo_check": excluded,
        "location_factors": factor_summary([c.feature for c in args.criteria]),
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


# --- Aerial imagery (Geoportal Berlin WMS, open data, no key) ---

AERIAL_WMS_URL = "https://gdi.berlin.de/services/wms/truedop_2024"
AERIAL_LAYER = "truedop_2024"
AERIAL_SOURCE = "Geoportal Berlin, Digitale farbige TrueOrthophotos 2024 (DOP20RGBI), licence dl-de/zero-2-0"
AERIAL_SPAN_M = 600  # side length of the photo in metres (hexagon is ~350 m across)
AERIAL_SIZE_PX = 768


@lru_cache(maxsize=16)
def _hex_outlines(folder: Path) -> dict[str, list[list[float]]]:
    """h3 id -> outer ring [[lon, lat], ...] for one district (from hexagone.geojson, WGS84)."""
    data = json.loads((folder / "hexagone.geojson").read_text(encoding="utf-8"))
    return {f["properties"]["h3"]: f["geometry"]["coordinates"][0] for f in data["features"]}


def _fetch_aerial(lon: float, lat: float) -> tuple[Image.Image, tuple[float, float, float, float]]:
    """Square aerial photo centred on lon/lat, plus its bbox (min_lon, min_lat, max_lon, max_lat)."""
    half_lat = AERIAL_SPAN_M / 2 / 111_320  # metres per degree latitude
    half_lon = half_lat / math.cos(math.radians(lat))  # keep the photo square in metres
    bbox = (lon - half_lon, lat - half_lat, lon + half_lon, lat + half_lat)
    params = {
        "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap", "LAYERS": AERIAL_LAYER, "STYLES": "",
        "SRS": "EPSG:4326", "BBOX": ",".join(f"{v:.6f}" for v in bbox),
        "WIDTH": AERIAL_SIZE_PX, "HEIGHT": AERIAL_SIZE_PX, "FORMAT": "image/jpeg",
    }
    with urllib.request.urlopen(f"{AERIAL_WMS_URL}?{urllib.parse.urlencode(params)}", timeout=20) as resp:
        if not resp.headers.get("Content-Type", "").startswith("image/"):
            raise OSError("Aerial photo service returned no image.")
        return Image.open(io.BytesIO(resp.read())).convert("RGB"), bbox


def _draw_outline(img: Image.Image, bbox: tuple, ring: list[list[float]]) -> None:
    """Draw the hexagon outline in red onto the photo (lon/lat -> pixel, linear at this scale)."""
    min_lon, min_lat, max_lon, max_lat = bbox
    w, h = img.size
    pts = [((lo - min_lon) / (max_lon - min_lon) * w, (max_lat - la) / (max_lat - min_lat) * h) for lo, la in ring]
    ImageDraw.Draw(img).line(pts + [pts[0]], fill=(255, 0, 0), width=4)


def hexagon_outline(h3_id: str) -> tuple[pd.Series, list[list[float]]]:
    """Feature row and outline ring [[lon, lat], ...] of one hexagon. Used by the photo tool and the app's map."""
    df = load_features()
    rows = df[df["h3"] == h3_id]
    if rows.empty:
        raise ValueError(f"Unknown hexagon id '{h3_id}'. Use an h3 id from a score_areas result.")
    row = rows.iloc[0]
    ring = _hex_outlines(Path(config.GEO_OUTPUT_DIR) / row["_folder"]).get(h3_id)
    if ring is None:
        raise ValueError(f"No outline found for hexagon '{h3_id}'.")
    return row, ring


def _clean(value) -> float | None:
    """Rounded float, or None for missing values (NaN is not valid JSON for the model)."""
    return None if pd.isna(value) else round(float(value), 3)


def inspect_site_imagery(args: InspectImageryArgs) -> dict:
    row, ring = hexagon_outline(args.h3)

    lon = sum(p[0] for p in ring[:-1]) / (len(ring) - 1)  # ring is closed: last point repeats the first
    lat = sum(p[1] for p in ring[:-1]) / (len(ring) - 1)
    img, bbox = _fetch_aerial(lon, lat)
    _draw_outline(img, bbox, ring)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)

    return {
        "h3": args.h3,
        "district": row["bezirk"],
        "image_attached": True,
        "photo": f"{AERIAL_SPAN_M} m x {AERIAL_SPAN_M} m, north up, hexagon outlined in red",
        "source": AERIAL_SOURCE,
        "feature_values": {f: _clean(row[f]) for f in FEATURES},
        "how_to_use": (
            "Look at the attached photo. Describe only what is visible in and right around the red outline. "
            "Compare it with feature_values and name any mismatch. Present it as your visual reading of a 2024 "
            "aerial photo, not as a verified fact. Do not guess street names, owners or rents."
        ),
        "_image_jpeg": buf.getvalue(),  # removed by the agent loop and attached as an image message
    }


# --- Registry, schemas and dispatcher ---

TOOLS = {
    "record_profile": (RecordProfileArgs, record_profile),
    "get_area_candidates": (AreaCandidatesArgs, get_area_candidates),
    "score_areas": (ScoreAreasArgs, score_areas),
    "inspect_site_imagery": (InspectImageryArgs, inspect_site_imagery),
}
VISION_TOOLS = {"inspect_site_imagery"}  # only offered to models that accept images
DATA_TOOLS = {"get_area_candidates", "score_areas"}  # their descriptions include the feature catalog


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


def _schema(name: str) -> dict:
    model = TOOLS[name][0]
    description = (model.__doc__ or "").strip() + (_feature_help() if name in DATA_TOOLS else "")
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": _inline_refs(model.model_json_schema())},
    }


def tool_names(vision: bool) -> list[str]:
    """Tools offered to the model; the imagery tool only if the model can read images."""
    return [n for n in TOOLS if vision or n not in VISION_TOOLS]


def get_tool_schemas(vision: bool) -> list[dict]:
    return [_schema(n) for n in tool_names(vision)]


def run_tool(name: str, arguments_json: str, allowed: list[str] | None = None) -> dict:
    """Validate arguments and run a tool. Never raises: errors come back as {"error": ...} for the model."""
    allowed = allowed if allowed is not None else list(TOOLS)
    if name not in allowed:
        return {"error": f"Unknown tool '{name}'. Available: {allowed}"}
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
    except OSError as exc:  # network problems (e.g. aerial photo service down)
        return {"error": f"External service not reachable: {exc}", "data_gap": True,
                "note": "Continue without this tool and tell the user it was unavailable."}
    except Exception as exc:  # unexpected bug: report it, don't crash the run
        return {"error": f"Tool failed: {type(exc).__name__}: {exc}"}


# TODO (needs data): compute_reach(origin, minutes) -- population reachable within X driving minutes.
# TODO (needs data): get_rent_estimate(area) -- rough rent range, always flagged as an estimate.
# TODO (optional, after core works): challenge_top_pick(...) -- ranking stability under changed weights.
