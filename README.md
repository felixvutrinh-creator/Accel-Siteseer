# siteseer

**Where in Berlin should your business open?** Describe your business in plain words and get a ranked map of
Berlin areas, with a sourced explanation for every score. Built in one day at Accel AI Innovate (Berlin, 2 Dec 2026).

## The problem

People who want to open a place of their own, such as a döner shop, a bakery, a daycare, a workshop or a warehouse,
decide where to open largely by gut feeling, broker listings or expensive consultants. Checklists often compare
little more than rent. Small founders have no affordable tool that answers "which part of the city suits *my*
business, and why?".

*Customer hypothesis (not yet validated with real customers):* founders and small businesses opening a location in
Berlin, plus SMEs with logistics needs (warehouses, depots).

## What siteseer does

1. **Understands the request.** The model turns free text into a profile (business type, size, customers,
   competition, transport needs, must-haves) and marks every assumption.
2. **Picks criteria and weights for this business.** A snack bar gets footfall, students and competition relative to
   demand; a warehouse gets commercial zoning, Autobahn distance and existing halls. Same data, different rankings.
3. **Scores all of Berlin with deterministic tools.** 9,460 H3 hexagons (~0.1 km² each) in 12 districts, 25 features
   from open data. The model only sets parameters; the scoring is plain code. Land that cannot be built on (parks,
   forest, water, palaces) is never recommended.
4. **Looks at the top areas.** The model fetches 2024 aerial photos of the best hexagons, checks them against the
   data (e.g. homes right next to a planned night-time warehouse) and removes places that cannot work, then re-ranks.
5. **Explains with sources.** Every number comes from a tool result. Each answer lists which location factors were
   considered, which are only proxies, which are the same everywhere in Berlin, and which have no open data.

The page shows the map, the ranked list, the analysis, the inspected photos, the location-factor coverage, and the
full tool trace with latency, tokens and cost for every run.

## Models

| Model | Where it runs | Role |
|---|---|---|
| **NVIDIA Nemotron 3.5 Super VL** (open weights) | Nebius Token Factory | The product's only model: plans, calls tools, reads aerial photos, re-ranks, writes the explanation |
| NVIDIA Nemotron 3 Super 120B, Nemotron 3 Nano 30B (open weights) | Nebius Token Factory | Comparison runs in the eval only |
| Closed baseline (OpenAI or Anthropic) | their APIs | Eval only, via `eval/baseline_closed.py`; never called by the app |

Claude Code was used as a development tool only; no closed model is part of the product.

### How Nemotron 3.5 Super VL is used

- **Tool calling:** one agent loop (max. 8 model calls) with three tools: `get_area_candidates`, `score_areas`,
  `inspect_site_imagery`. Arguments are validated with Pydantic; errors go back to the model so it can correct
  itself, and the last step always produces an answer.
- **Vision on the decision itself:** the photo tool returns the image, and the agent loop attaches it to the
  conversation so Super VL looks at it directly. Example from testing: for a drive-thru, the data rated the
  Charlottenburg Palace grounds as commercial zoning; Super VL recognised palace and gardens in the photo and
  removed the hexagon in 3 of 3 runs. (The data error has since been fixed with a building-land filter.)
- **Grounding:** the prompt (`prompts/system_prompt.md`, versioned) forbids numbers that are not in a tool result,
  and the location-factor summary lists exactly what each ranking considered.

## Evaluation (real numbers)

`eval/testset.json` holds 6 customer requests with criteria, directions and weights set by our domain expert
(geography). `python eval/run_eval.py` runs them through the real agent and scores: answered, share of valid tool
calls, overlap with the expected criteria (Jaccard), direction match, weight agreement (1 = identical), median
latency and cost per request. Proof page with method and per-case results: [eval/README.md](eval/README.md); all runs: [eval/summary.md](eval/summary.md).

**Model comparison** (prompt v0.3, same 6 cases, 2-district data, no photos):

| Model | Valid tool calls | Criteria overlap | Direction match | Weight agreement | Median latency | Cost / request |
|---|---|---|---|---|---|---|
| Nemotron 3 Super 120B | 89% | 0.78 | 0.94 | 0.79 | 8.2 s | $0.0043 |
| Nemotron 3 Nano 30B | 90% | 0.64 | 0.92 | 0.68 | 68.0 s | $0.0036 |
| **Nemotron 3.5 Super VL** | **100%** | 0.62 | **1.00** | 0.74 | 17.9 s | $0.0057 |

**Open vs. closed, same conditions** (prompt v0.7, all of Berlin, 25 features, 3 aerial photos per request, same
6 cases, identical agent loop and tools; the closed model runs only in `eval/baseline_closed.py`):

| Model | Answered | Valid tool calls | Criteria overlap | Direction match | Weight agreement | Median latency | Cost / request |
|---|---|---|---|---|---|---|---|
| **Nemotron 3.5 Super VL** (open, Nebius) | 100% | 100% | 0.54 | 1.00 | 0.67 | **17.5 s** | $0.0156 |
| Claude Sonnet 5.5 (closed baseline) | 100% | 100% | 0.52 | 1.00 | 0.68 | 29.8 s | *pending price* |

On this test set the open model matches the closed baseline on every quality metric (differences are within the noise
of 6 cases) and answers about 40 % faster, while running on open weights.

**Fewer, better features** (Super VL, prompt v0.5, all of Berlin, domain-expert weights): cutting the model-visible
features from 36 near-duplicates to 19 reliable ones raised criteria overlap from 0.40 to 0.51, weight agreement from
0.52 to 0.66 and valid tool calls from 97% to 100%, and lowered cost from $0.0165 to $0.0148 per request.

**Current version** (Super VL, prompt v0.7, 25 features, 3 aerial photos per request): 100% answered, 100% valid
tool calls, criteria overlap 0.54, direction match 1.00, weight agreement 0.67, median 17.5 s, $0.0156 per request.

Caveats, stated openly: 6 cases and one run per configuration, so differences of a few hundredths are noise. The first
rows were scored against draft weights before the domain expert corrected the test set. The eval measures criteria
and weights, not yet whether the photo check catches problems (a photo test set is planned).

## Responsible design

- **Transparent:** every run shows its tool trace, the weights used, the values behind each score and the photos
  the model looked at. Photo findings are labelled as the model's visual reading, not verified facts.
- **Estimates stay estimates:** land value is a cost proxy, not rent; hexagons are not available plots; hall sizes
  describe existing buildings. The answer names these gaps every time.
- **Open, non-personal data only.** Social-status indices, origin and religion are deliberately not used for
  ranking (purchasing power is commercial data and therefore a stated gap). A ranking can disadvantage areas, so it
  must stay explainable.
- **The human decides.** siteseer narrows the search; brokers, site visits and permits remain the user's call.

## Data

Open data only: OpenStreetMap, VBB timetable, Zensus 2022 (population and age, 100 m grid), Berlin land values
(Bodenrichtwerte 2026), Berlin traffic counts 2023, and Berlin aerial photos 2024 (fetched live per request). Sources,
licences and dates: [data/SOURCES.md](data/SOURCES.md). The hexagon features are built by `geo/standorte.py` into
`geo/output/`; the location-factor catalog (37 factors and how the data covers them) is in `src/config.py`.

## Architecture

| File | Role |
|---|---|
| `app.py` | Streamlit page: query, map, ranked list, analysis, photos, factors, tool trace and run metrics |
| `agent.py` | Agent loop: tool calling, photo attachment, token and cost accounting |
| `tools.py` | Deterministic tools, Pydantic argument models, feature catalog, building-land filter |
| `config.py` | Endpoint, limits, price table, secrets (env first, then Streamlit secrets) |
| `prompts/system_prompt.md` | Versioned system prompt |
| `src/` | Location-factor catalog and per-run coverage summary |
| `geo/` | Data preparation (H3 hexagons, OSM, VBB, Zensus, land values, traffic) |
| `eval/` | Test set, eval runner, results, closed baseline |

## Run it

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # add NEBIUS_API_KEY and NEBIUS_MODEL
streamlit run app.py
```

Check the model ID against Nebius: `python scripts/list_models.py`

Evaluation (Nemotron on Nebius, or any other Nebius model with `--model`):

```bash
python eval/run_eval.py
```

Closed baseline (evaluation only; key from your shell, never from the app's secrets):

```bash
OPENAI_API_KEY=... python eval/baseline_closed.py --provider openai --model <model-id> --price-in <usd> --price-out <usd>
```

**Deploy (Streamlit Community Cloud):** push `main`, create an app from this repo (branch `main`, file `app.py`,
Python 3.11) and paste `NEBIUS_API_KEY` and `NEBIUS_MODEL` into the app's Secrets.

## Limits

No rents, no vacancy or plot data, straight-line Autobahn distance instead of travel times, population from
Zensus 2022, OpenStreetMap counts as proxies for footfall and competition. Berlin only.
