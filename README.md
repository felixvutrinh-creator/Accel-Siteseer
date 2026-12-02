# siteseer

An AI site-selection agent for warehouse and logistics sites in Berlin. A company describes its needs in plain
language and gets a ranked map of Berlin areas, with a sourced explanation for every score. The analysis is
tailored: different customers get different criteria, weights and rankings on the same data.

The agent runs on an open-weight NVIDIA Nemotron model served via Nebius Token Factory.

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
