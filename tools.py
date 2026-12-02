"""Deterministic tool functions the agent can call, plus their JSON schemas.

Tools load only files from data/processed/ and return compact summaries (top N areas, key metrics),
never full tables. If a criterion has no data, the tool says so explicitly instead of guessing.
Arguments are validated with Pydantic; errors are returned as tool results so the model can correct itself.
"""

# TODO: Pydantic argument models, one per tool (e.g. AreaFilters, ReachArgs, ScoreArgs, RentArgs).

# TODO: def get_area_candidates(filters: dict) -> dict
#       Commercial areas from prepared Berlin data, filtered (min size, district, exclusions).
# TODO: def compute_reach(origin: str, minutes: int) -> dict
#       Population/customers reachable within X driving minutes, from the precomputed grid.
# TODO: def score_areas(criteria: list[str], weights: dict[str, float]) -> dict
#       Deterministic weighted scoring; the model only sets parameters. Returns top N with per-criterion scores.
# TODO: def get_rent_estimate(area: str) -> dict
#       Rough rent range, always flagged as an estimate and user-adjustable.
# TODO (optional, after core works): def challenge_top_pick(weights: dict[str, float]) -> dict
#       Test ranking stability under changed weights.

# TODO: TOOL_SCHEMAS: list[dict]  -- OpenAI-style function definitions for all tools above.
# TODO: def run_tool(name: str, arguments_json: str) -> str
#       Dispatch by name, validate args, catch errors, return a JSON string result.
