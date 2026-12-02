# Eval summary (one line per run)

| run_id | model | prompt_version | cases | hexagons | features | photos / case | answered | valid tool calls | criteria overlap | direction match | weight agreement | median latency (s) | cost / request ($) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-02 11:15 | nvidia/nemotron-3-super-120b-a12b | v0.3 | 6 | 695 | 12 | 0.0 | 100% | 89% | 0.78 | 0.94 | 0.79 | 8.2 | 0.0043 |
| 2026-12-02 11:19 | nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B | v0.3 | 6 | 695 | 12 | 0.0 | 100% | 90% | 0.64 | 0.92 | 0.68 | 68.0 | 0.0036 |
| 2026-12-02 11:56 | nvidia/Nemotron-3.5-Super-VL | v0.3 | 6 | 695 | 12 | 0.0 | 100% | 100% | 0.62 | 1.0 | 0.74 | 17.9 | 0.0057 |
| 2026-12-02 12:29 | nvidia/Nemotron-3.5-Super-VL | v0.5 | 6 | 9460 | 12 | 3.0 | 100% | 100% | 0.57 | 1.0 | 0.76 | 17.7 | 0.0124 |
| 2026-12-02 13:12 | nvidia/Nemotron-3.5-Super-VL | v0.5 | 6 | 9460 | 36 | 2.7 | 100% | 97% | 0.4 | 1.0 | 0.52 | 31.4 | 0.0165 |
| 2026-12-02 13:14 | nvidia/Nemotron-3.5-Super-VL | v0.5 | 6 | 9460 | 19 | 2.5 | 100% | 100% | 0.51 | 1.0 | 0.66 | 32.4 | 0.0148 |
| 2026-12-02 13:36 | nvidia/Nemotron-3.5-Super-VL | v0.6 | 6 | 9460 | 19 | 3.0 | 100% | 100% | 0.48 | 1.0 | 0.66 | 32.1 | 0.0137 |
| 2026-12-02 13:50 | nvidia/Nemotron-3.5-Super-VL | v0.6 | 6 | 9460 | 25 | 3.0 | 100% | 100% | 0.46 | 1.0 | 0.61 | 15.1 | 0.0142 |
| 2026-12-02 13:58 | nvidia/Nemotron-3.5-Super-VL | v0.7 | 6 | 9460 | 25 | 3.0 | 100% | 100% | 0.54 | 1.0 | 0.67 | 17.5 | 0.0156 |
| 2026-12-02 14:39 | anthropic/claude-sonnet-5-5 (closed baseline) | v0.7 | 6 | 9460 | 25 | 3.0 | 100% | 100% | 0.52 | 1.0 | 0.68 | 29.8 | nan |
| 2026-12-02 15:25 | nvidia/Nemotron-3.5-Super-VL | v0.8 | 6 | 9460 | 25 | 3.0 | 100% | 100% | 0.57 | 1.0 | 0.67 | 19.6 | 0.0173 |
