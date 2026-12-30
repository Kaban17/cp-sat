# Matched network runs

Run `uv run --locked --python 3.12 python -m courier_batching.matched_runs --output matched-runs.json`. The accompanying compressed JSON contains the full observed run, including timing measurements, solver statuses, forecasts, errors, queues, fleet counts and mileage. Timing and time-limited solver outcomes can vary across machines. Each case's SHA-256 fingerprints the generated orders, eligible stores and zones. All ten policies receive that same immutable input.

The five policies, each with pairing disabled and enabled, are A: nearest eligible pickup and origin return; B: flexible pickup and origin return; C: flexible pickup and return nearest the last stop; D: C plus flow using backlog; E: D plus forecast. A–C have no proactive relocation. The existing controller may make recovery moves after closing to reach unserved queues; these are recorded as relocations. All committed travel, including travel after closing, contributes to mileage. Queues are assigned to the nearest eligible store; busy fleet is counted by scheduled destination. Mileage is calculated from travel time and speed and checked against the three components.

The three-store network starts with 2/1/1 couriers. The default cost weights, 15-minute horizon, five-minute buckets, flow reward 1 and move threshold 0.1 are fixed. Forecasts use independent pilot days, 30 minutes prior exposure and 0.01 fallback arrivals per minute. Forecast errors compare each predicted bucket against subsequently realized arrivals, excluding times at or after closing. The service workload for D and E uses the single-order pilot mean, with one order per trip. The day lasts 20 minutes, with a 30-minute deadline and no service dwell. These are experimental assumptions, not estimated operational parameters.

Five separate saturated uniform pilot days (seeds 100–104, 120 orders/hour) measure mean occupied courier ticks per single order under A. The resulting reference capacity is 46.82 orders/hour; 70%, 100%, and 130% give 32.77, 46.82, and 60.86 orders/hour. This is a pilot reference, not a guaranteed throughput for each pattern or policy. Separate demand pilots for each rate and pattern use the same pilot seeds. Evaluation uses seeds 1000–1009 for each load and pattern, for 90 cases and 900 runs. All parameters and the fleet are fixed before evaluation.

In the recorded run, all 900 simulations completed; 882 finished after closing. Dispatch logged 14,196 optimal solves and 7,538 skipped decisions; flow logged 7,200 optimal solves. There were no fallback or failed runs. All 90 cases had identical fingerprints across their ten configurations. Mean total kilometers per run over the mixed load and pattern grid are shown below as descriptive figures only; they do not adjust for service quality, and are not a policy ranking.

| Policy | Singles | Pairing |
| --- | ---: | ---: |
| A | 28.07 | 24.75 |
| B | 32.18 | 27.92 |
| C | 31.29 | 26.74 |
| D | 31.85 | 27.54 |
| E | 32.15 | 27.62 |

Failed simulations and non-successful solver outcomes remain in the output with their status and available diagnostic logs; their mileage is excluded from successful-run figures. No alternate run replaces them. Pilot and evaluation seeds are disjoint.
