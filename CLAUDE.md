# Project: AI site-selection agent (working name: siteseer)

One-day hackathon build (Accel AI Innovate, Berlin, 2 Dec 2026). Team of two: an electrical-engineering student (builds) and a geography student (domain expert: criteria, data, checking results).

## What we are building
An agent that tells people and businesses which locations in Berlin suit them. Anyone who wants to open a site
describes their needs in plain language (e.g. "döner shop near students and nightlife, few competitors nearby" or
"warehouse for our online shop, 2000 m2, trucks from the Autobahn, night shifts") and gets a ranked map of
areas in Berlin with a sourced explanation for every score.

- Customer (hypothesis, not yet validated with real customers): founders and small businesses who want to become or stay
  independent and need a location (shops, food, services, workshops), plus SMEs with logistics needs (warehouses, depots).
- Problem: location decisions rely on gut feeling, slow consulting, broker listings or checklists that often compare little
  more than rent. Founders without a consulting budget have no good tool at all.
- Scope: any business type, but the city of Berlin only (no Brandenburg for now). Do not widen the geography.
  Widened from "logistics only" on 2 Dec 2026 by team decision.
- Selling point: the analysis is tailor-made. Two different customers must get different criteria, weights and rankings on the same data.
- Stack choice: one Python codebase (Streamlit) covers frontend and backend. Do not split into a separate frontend/backend unless asked.

## Hard rules (read first)
1. **The product's model is an open-weight Nemotron model served via Nebius Token Factory.** Use the OpenAI-compatible client:
   `base_url="https://api.tokenfactory.nebius.com/v1/"`, key from env `NEBIUS_API_KEY`, model ID from env `NEBIUS_MODEL`.
   Never hard-code model IDs. Verify valid IDs via the model-list endpoint before use.
2. **Never call the Anthropic or OpenAI API in the product code path.** The only exception is `eval/baseline_closed.py`, which exists solely
   to measure a closed-model baseline, reads its keys from env vars and is clearly labelled.
3. **No secrets in git.** Keys live in `.env` (gitignored) locally and in Streamlit secrets when deployed.
4. **Everything must run on a public hosted URL** (Streamlit Community Cloud). No localhost-only paths, relative paths only,
   pinned `requirements.txt`, small memory footprint. Precompute heavy results (e.g. travel-time grids) instead of computing live.
5. **Keep `main` runnable at all times.** Build in small steps, run the app after each step, commit after each working step.
6. Ask before adding a large dependency or changing the stack.
7. After each change, explain in 3-5 sentences what changed and why. The developer wants to understand the code, not just receive it.

## Architecture
- `app.py` Streamlit UI: query input, map, ranked list, explanation, tool trace, per-run latency/tokens/cost.
- `agent.py` agent loop (see below).
- `tools.py` plain, deterministic functions plus their JSON schemas.
- `data/` processed data (GeoJSON/Parquet) and `data/SOURCES.md` (source, licence, date for every dataset).
- `eval/` `testset.json`, `run_eval.py`, `results.csv`, optional `baseline_closed.py`.
- `prompts/` system prompt and any prompt variants, versioned.

### Agent loop
Standard tool calling. Send messages + tool definitions; if the reply contains `tool_calls`, run each function, append the assistant
message and one `role="tool"` message per call (with the matching `tool_call_id`), and call the model again. Stop when no tool calls
remain. Maximum 8 iterations. Validate tool arguments with Pydantic; on invalid input or a tool error, return the error as the tool
result so the model can correct itself. Log latency and token usage per run; compute cost from token counts and a price table in config.

### Tools (keep to 4-5, each with a clear description and JSON schema)
- `get_area_candidates(filters)` commercial areas from prepared Berlin data.
- `compute_reach(origin, minutes)` population/customers reachable within X driving minutes (use precomputed grid).
- `score_areas(criteria, weights)` deterministic scoring; the model only sets parameters.
- `get_rent_estimate(area)` rough estimate, always flagged as an estimate, user-adjustable.
- `challenge_top_pick(...)` optional extra: argue against the top result and show what would change the ranking (or test ranking stability under changed weights). Build only once the core runs.

### Customer profile (what makes the analysis tailor-made)
The agent turns the free-text request into a structured profile: type of business, space needed (m2), budget or rent ceiling,
target customers and where they are, competitors to avoid or clusters to join, supplier or transport needs, must-haves and
exclusions (e.g. noise limits, 24/7 operation).
Missing fields are filled with explicit assumptions that are shown to the user and can be edited. Criteria and weights are derived from
this profile and passed to the tools.

### Behaviour of the model
- Nemotron plans and chooses tools, interprets results, relaxes criteria if nothing fits (and says so), and writes the explanation.
- Every statement in the final answer must be grounded in a tool result. No invented numbers. State data gaps openly.
- Show the tool trace (tool, arguments, result summary) in the UI.

## Data
Berlin geoportal (land use / commercial areas), population per planning area, OpenStreetMap Berlin extract, OpenRouteService isochrones
(check rate limits; precompute). Real commercial rents are not openly available: treat rent as a rough, user-adjustable estimate.
Record every source and licence in `data/SOURCES.md`.

### Data handoff (domain expert -> code -> agent)
The model never receives raw datasets. It only sees small tool results; the tools query prepared data.
1. Raw downloads go to `data/raw/` and are never edited by hand.
2. For every dataset the domain expert adds one entry to `data/CATALOG.md`: name, source URL, licence, download date, area covered,
   coordinate system (CRS), file name, and the meaning and unit of each relevant column.
3. `data/prepare.py` (written with Claude Code) reads raw files, reprojects to one CRS (WGS84 for the map, a metric CRS such as
   EPSG:25833 for distances and areas; check the actual CRS in each dataset), cleans, and writes compact files to `data/processed/`
   (GeoJSON or Parquet). Keep processed files small enough for the hosted app.
4. `tools.py` loads only processed files and returns compact summaries (top N areas, key metrics), never full tables.
5. If a criterion has no data, the tool says so and the agent reports the gap instead of guessing.

## Evaluation (needed for the "measurable model advantage" criterion)
- `eval/testset.json`: 15-20 realistic customer queries, each with the expected criteria and weights written by the domain expert.
- Metrics: share of valid tool calls, agreement with expected criteria/weights, median latency, cost per request.
- Compare by changing only `NEBIUS_MODEL`: Nemotron vs. at least one other open model on Nebius, plus a closed-model baseline via `baseline_closed.py`.
- Write results to `eval/results.csv` and generate a short markdown table for the submission. Report real numbers, including bad ones.
- Re-run after every prompt change and keep before/after numbers.

## Responsible design (cover in the pitch)
Transparent, sourced explanations; estimates clearly flagged; only open, non-personal data; the human makes the decision;
note that a ranking can disadvantage areas, so it must stay explainable.

## Demo target
Same city, same data, two very different customers (e.g. a döner shop founder vs. an online shop needing a warehouse). The app shows different
profiles, criteria, weights and top areas, each with a sourced explanation. Cache both runs for the stage demo and keep a backup video.
The test set should contain a mix of such different profiles.

## Submission and judging (what the final product must satisfy)
Submission contains: a live hosted URL; a description that leads with the problem (user, pain, frequency, current alternative, willingness to pay,
why it could become a company); which open models run on Nebius Token Factory and what each does (disclose any closed model; Claude Code is only
a development tool, no closed model in the product); the measurable model advantage against a baseline with real numbers and a proof link
(eval table or screenshots); responsible design (optional field, but cover it in the pitch); a public link to the pitch slides (5 minutes including
live demo, opened on the stage computer, must work in an incognito window); and optionally the NVIDIA Nemotron bounty text (what Nemotron does in the
agent, why it matters, how its capabilities are maximised).
Judging covers: product and user value; problem and company potential; technical execution and Token Factory use; measurable model advantage;
responsible design (more criteria may be listed on the BuilderBase page). Nemotron bounty: Nemotron central to the agent, reliable demo and
sound architecture/tool use/latency/error handling, output quality (prompting, grounding, evaluation, feedback loops), impact, originality.
Consequence for the code: make these visible in the UI (tool trace, assumptions, data gaps, latency/tokens/cost per run) and keep the eval reproducible.

## Milestones on the day
1. By ~11:00: minimal end-to-end version (input, agent with 2-3 tools, ranking, map) deployed on the public URL.
2. By ~14:00: all tools, error handling, metrics in the UI, eval run done, prompts improved. Feature freeze at ~14:00.
3. Afterwards: cache demo queries, record a backup video, write README, fill submission texts, rehearse the pitch.

## Conventions
Python 3.11, type hints, small functions, no over-engineering, English comments and UI text. Commands:
`pip install -r requirements.txt`, `streamlit run app.py`, `python eval/run_eval.py`.
