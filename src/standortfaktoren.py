"""Which location factors a scoring run covers, which are the same all over Berlin, and which have no data.

Used by tools.score_areas so the model can tell the user, for every run, what was and was not considered,
and by the app to show the same overview as a table. Names and notes are English (see FAKTOR_EN in src/config.py).
"""

from __future__ import annotations

from src.config import FAKTOR_EN, STANDORTFAKTOREN, STATUS_EN


def _name(factor: dict) -> str:
    return FAKTOR_EN[factor["faktor"]][0]


def _note(factor: dict) -> str:
    return FAKTOR_EN[factor["faktor"]][1]


def factor_summary(features_used: list[str]) -> dict:
    """Compact overview for one scoring run, for the model (English names; notes only where they matter)."""
    used = set(features_used)
    considered = {_name(f): sorted(used & set(f["features"])) for f in STANDORTFAKTOREN if used & set(f["features"])}
    proxies = {_name(f): _note(f) for f in STANDORTFAKTOREN
               if f["status"] == "teilweise" and used & set(f["features"])}
    return {
        "considered_in_this_ranking": considered,
        "considered_only_through_a_proxy": proxies,
        "same_everywhere_in_berlin_not_scored": [_name(f) for f in STANDORTFAKTOREN if f["status"] == "berlinweit"],
        "no_open_data": [_name(f) for f in STANDORTFAKTOREN if f["status"] == "luecke"],
        "note": "Factors in 'same_everywhere_in_berlin_not_scored' cannot change a ranking inside Berlin; mention them "
                "only as context. Factors in 'no_open_data' are data gaps: name the ones that matter for this "
                "business instead of guessing. For proxies, say what the proxy misses.",
    }


def coverage_table(features_used: list[str]) -> list[dict]:
    """One row per location factor for the UI: whether and how this run took it into account."""
    used = set(features_used)
    rows = []
    for f in STANDORTFAKTOREN:
        hit = sorted(used & set(f["features"]))
        rows.append({
            "factor": _name(f),
            "type": "hard" if f["art"] == "hart" else "soft",
            "data": STATUS_EN[f["status"]],
            "in this ranking": ", ".join(hit) if hit else "",
            "note": _note(f),
        })
    return rows


def check_catalog(known_features: set[str]) -> list[str]:
    """Problems in the catalog (should be empty): unknown feature names or factors without an English name."""
    unknown = sorted({x for f in STANDORTFAKTOREN for x in f["features"]} - known_features)
    untranslated = sorted(f["faktor"] for f in STANDORTFAKTOREN if f["faktor"] not in FAKTOR_EN)
    return unknown + [f"no English name: {name}" for name in untranslated]
