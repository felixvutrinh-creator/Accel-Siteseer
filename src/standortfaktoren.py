"""Which location factors a scoring run covers, which are the same all over Berlin, and which have no data.

Used by tools.score_areas so the model can tell the user, for every run, what was and was not considered.
"""

from __future__ import annotations

from src.config import STANDORTFAKTOREN


def factor_summary(features_used: list[str]) -> dict:
    """Compact overview for one scoring run (factor names only, to keep the tool result small)."""
    used = set(features_used)
    covered = {f["faktor"]: sorted(used & set(f["features"])) for f in STANDORTFAKTOREN if used & set(f["features"])}
    return {
        "considered_in_this_ranking": covered,
        "same_everywhere_in_berlin_not_scored": [f["faktor"] for f in STANDORTFAKTOREN if f["status"] == "berlinweit"],
        "no_open_data": [f["faktor"] for f in STANDORTFAKTOREN if f["status"] == "luecke"],
        "note": "Factors in the second list cannot change a ranking inside Berlin; mention them only as context. "
                "Factors in the third list are data gaps: say so instead of guessing.",
    }


def check_catalog(known_features: set[str]) -> list[str]:
    """Feature names in the catalog that the tools do not know (should be empty)."""
    return sorted({x for f in STANDORTFAKTOREN for x in f["features"]} - known_features)
