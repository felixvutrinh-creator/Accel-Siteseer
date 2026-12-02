# siteseer

An AI location finder for anyone who wants to open a site in Berlin, from a döner shop to a warehouse.
You describe your business and needs in plain language and get a ranked map of Berlin areas, with a sourced
explanation for every score. The analysis is tailored: different customers get different criteria, weights and
rankings on the same data.

The agent runs on an open-weight NVIDIA Nemotron model served via Nebius Token Factory. It plans, calls
deterministic tools over prepared open data (OpenStreetMap, VBB, Zensus 2022) and explains the result.
Every number in the answer comes from a tool result; data gaps (e.g. rent) are stated openly.

## Run locally

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # then fill in your key and model ID
streamlit run app.py
```

Run the evaluation: `python eval/run_eval.py`

## Deploy (Streamlit Community Cloud)

1. Push `main` to GitHub.
2. On share.streamlit.io: New app -> pick this repo, branch `main`, main file `app.py`, Python 3.11.
3. Under Advanced settings -> Secrets, paste the contents of `secrets.toml.example` with real values.

## Data

See `data/SOURCES.md` (sources and licences) and `data/CATALOG.md` (column meanings).
