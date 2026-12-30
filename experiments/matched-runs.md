# Matched network runs

Run `uv run --locked --python 3.12 python -m courier_batching.matched_runs --output matched-runs.json`. The accompanying compressed JSON contains the full observed run, including committed trip legs, per-order delivery timestamps, timing measurements, solver statuses, forecasts, target/deficit logs, recovery moves, queues, fleet counts and mileage. On failed runs, trip logs describe committed trips and their scheduled arrivals, not necessarily completed travel; delivery records and service metrics are emitted only for completed runs. Timing and time-limited solver outcomes can vary across machines. Each case's SHA-256 fingerprints the generated orders, eligible stores and zones. All ten policies receive that same immutable input.

The five policies, each with pairing disabled and enabled, are A: nearest eligible pickup and origin return; B: flexible pickup and origin return; C: flexible pickup and return nearest the last stop; D: C plus flow using backlog; E: D plus forecast. A–C have no proactive relocation. The existing controller may make recovery moves after closing to reach unserved queues; these are recorded as relocations. All committed travel, including travel after closing, contributes to mileage. Queues are assigned to the nearest eligible store; busy fleet is counted by scheduled destination. Mileage is calculated from travel time and speed and checked against the three components.

The three-store network starts with 2/1/1 couriers. The default cost weights, 15-minute horizon, five-minute buckets, flow reward 1 and move threshold 0.1 are fixed. Forecasts use independent pilot days, 30 minutes prior exposure and 0.01 fallback arrivals per minute. Forecast errors compare each predicted bucket against subsequently realized arrivals, excluding times at or after closing. The service workload for D and E uses the single-order pilot mean, with one order per trip. The day lasts 20 minutes, with a 30-minute deadline and no service dwell. These are experimental assumptions, not estimated operational parameters.

Five separate saturated uniform pilot days (seeds 100–104, 120 orders/hour) measure mean occupied courier ticks per single order under A. The resulting reference capacity is 46.82 orders/hour; 70%, 100%, and 130% give 32.77, 46.82, and 60.86 orders/hour. This is a pilot reference, not a guaranteed throughput for each pattern or policy. Separate demand pilots for each rate and pattern use the same pilot seeds. Evaluation uses seeds 1000–1009 for each load and pattern, for 90 cases and 900 runs. All parameters and the fleet are fixed before evaluation.

In the recorded run, all 900 simulations completed; 882 finished after closing. Dispatch logged 14,196 optimal solves and 7,538 skipped decisions; flow logged 7,200 optimal solves. There were no fallback or failed runs, and no recovery moves in this grid. All 90 cases had identical fingerprints across their ten configurations. Each completed run passed the exactly-once delivery check.

The table compares configurations on the same 90 cases, pooling their 1,554 delivered orders per configuration. Delivery time is exact order-arrival time minus readiness; lateness means arrival strictly after the deadline. The p95 uses linear interpolation at rank `0.95 * (n - 1)`. Mileage is the mean per run. Empty runs have null service metrics. These descriptive aggregates mix patterns and loads and do not establish statistical significance; the case-level records allow matched comparisons within each pattern and load.

| Policy | Pairing | Late orders | Mean delivery, min | p95 delivery, min | Mean km/run |
| --- | --- | ---: | ---: | ---: | ---: |
| A | off | 1.42% | 5.73 | 17.99 | 28.07 |
| A | on | 0.32% | 4.49 | 12.93 | 24.75 |
| B | off | 0.13% | 5.11 | 15.28 | 32.18 |
| B | on | 0.00% | 4.22 | 11.72 | 27.92 |
| C | off | 0.00% | 5.01 | 14.42 | 31.29 |
| C | on | 0.00% | 4.14 | 11.16 | 26.74 |
| D | off | 0.00% | 4.96 | 14.67 | 31.85 |
| D | on | 0.00% | 4.11 | 10.94 | 27.54 |
| E | off | 0.00% | 5.03 | 14.55 | 32.15 |
| E | on | 0.00% | 4.12 | 11.14 | 27.62 |

Failed simulations and non-successful solver outcomes remain in the output with their status and available diagnostic logs; their mileage is excluded from successful-run figures. No alternate run replaces them. Pilot and evaluation seeds are disjoint.
