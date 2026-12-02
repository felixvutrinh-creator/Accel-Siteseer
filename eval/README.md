# Evaluation: measurable model advantage

siteseer's agent runs on **NVIDIA Nemotron 3.5 Super VL** (open weights, Nebius Token Factory). This page shows how
it compares with a closed model and with other Nemotron models, how the eval works, and how to reproduce it.
All numbers come from [results.csv](results.csv) (one row per test case and run); [summary.md](summary.md) lists
every run.

## 1. Open vs. closed, same conditions

Same prompt (v0.7), same data (9,460 hexagons, all of Berlin, 25 features), same agent loop and tools, 3 aerial
photos per request, same 6 test cases. Only the model changed.

| Model | Answered | Valid tool calls | Criteria overlap | Correct direction | Weight agreement | Median latency | Cost / request |
|---|---|---|---|---|---|---|---|
| **Nemotron 3.5 Super VL** (open, Nebius) | 100% | 100% | 0.54 | 1.00 | 0.67 | **17.5 s** | $0.016 |
| Claude Sonnet 5.5 (closed baseline) | 100% | 100% | 0.52 | 1.00 | 0.68 | 29.8 s | n/a |

**Result:** the open model matches the closed baseline on every quality metric and is faster in all 6 cases
(about 40% at the median). Per case:

| Test case | Weight agreement: Super VL | Weight agreement: Sonnet 5.5 | Latency: Super VL | Latency: Sonnet 5.5 |
|---|---|---|---|---|
| Döner shop | **0.85** | 0.75 | **14.3 s** | 30.9 s |
| Online-shop warehouse | 0.80 | **0.85** | **17.8 s** | 28.7 s |
| Café for office workers | 0.45 | **0.70** | **15.2 s** | 28.6 s |
| Hairdresser | 0.70 | **0.75** | **17.3 s** | 27.9 s |
| Bike repair workshop | **0.60** | 0.50 | **20.6 s** | 37.3 s |
| Quick-commerce depot | **0.60** | 0.55 | **31.7 s** | 33.8 s |

Quality is a draw (3 cases each); speed goes to Super VL in every case. Runs: `2026-12-02 13:58` (Super VL) and
`2026-12-02 14:39` (Sonnet 5.5) in [results.csv](results.csv). The closed model is called only by
[baseline_closed.py](baseline_closed.py), never by the app.

## 2. Choosing the Nemotron model

Prompt v0.3, same 6 queries, only the model ID changed (earlier data: 2 districts, no aerial photos).

| Model | Valid tool calls | Correct direction | Weight agreement | Median latency | Cost / request |
|---|---|---|---|---|---|
| **Nemotron 3.5 Super VL** | **100%** | **1.00** | 0.74 | 17.9 s | $0.0057 |
| Nemotron 3 Super 120B | 89% | 0.94 | 0.79 | 8.2 s | $0.0043 |
| Nemotron 3 Nano 30B | 90% | 0.92 | 0.68 | 68.0 s | $0.0036 |

Super VL was the only model with no invalid tool calls and the right direction on every criterion, and the only one
that can read aerial photos, so it runs in production. Nano was slowest, because it writes about 12,000 output
tokens per request.

## 3. Improving the product by measuring it

Same expert test set before and after each change, all with Super VL:

| Change | Criteria overlap | Weight agreement | Valid tool calls | Cost / request |
|---|---|---|---|---|
| 36 near-duplicate features visible to the model | 0.40 | 0.52 | 97% | $0.0165 |
| Cut to 19 reliable features | **0.51** | **0.66** | **100%** | **$0.0148** |
| Current: 25 features, location-factor prompt v0.7 | 0.54 | 0.67 | 100% | $0.0156 |

The aerial-photo check catches what the data misses: for a drive-thru, the data once rated the Charlottenburg Palace
grounds as commercial zoning. Super VL recognised palace and gardens in the photo and removed the site in 3 of 3
runs (the data error was then fixed with a building-land filter).

## How the eval works

- **Test set** ([testset.json](testset.json)): 6 realistic requests (döner shop, warehouse, café, hairdresser, bike
  workshop, quick-commerce depot). For each, our geography domain expert wrote the expected criteria, directions and
  weights.
- **Run:** every case goes through the real agent (same code as the app), including tool calls and aerial photos.
- **Metrics per case:**
  - *valid tool calls*: share of tool calls whose arguments passed validation;
  - *criteria overlap*: Jaccard overlap of the features the model chose and the expected ones (0 to 1);
  - *correct direction*: share of shared features with the expected direction (higher or lower is better);
  - *weight agreement*: 1 minus half the L1 distance between the normalised weight vectors (1 = identical);
  - *latency*, *tokens* and *cost* from the API's token counts and the price table in `config.py`.
- Weight agreement measures closeness to one expert's weights; several weightings can be reasonable, so it is a
  consistency check, not a ground truth.

## Reproduce

```bash
python eval/run_eval.py                                   # Nemotron (model from NEBIUS_MODEL)
python eval/run_eval.py --model nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B
ANTHROPIC_API_KEY=... python eval/baseline_closed.py --provider anthropic --model claude-sonnet-5-5
```

Each run appends its rows to `results.csv` and rewrites `summary.md`.

## Limits, stated openly

- 6 cases and one run per configuration: differences of a few hundredths are noise.
- Section 2 was scored against draft weights, before the domain expert corrected the test set; sections 1 and 3
  use the corrected weights.
- Baseline cost is n/a because its price is not in the price table yet; its token counts are stored in
  `results.csv`.
- The eval scores criteria and weights; it does not yet score the photo check itself (a photo test set is planned).
