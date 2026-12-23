"""Calibrate one shared cost-weight set, then run the default load grid.

Pilot seeds are 4 and 5. The main grid keeps seeds 1, 2 and 3. Both use the
same rates, fleet, geography, horizon and deadline rule. Pilot CP-SAT solves
have no time limit, so the chosen weights do not depend on the machine clock.
Main CP-SAT solves use the default one-second limit.

The score of a weight set is half the single-order score plus half the pair
score. Single-order averages Hungarian and single-trip CP-SAT with equal
weight. Pairs are pair CP-SAT. Each run contributes

    late fraction
    + mean ready-to-delivery minutes / deadline slack
    + kilometers per delivered order / reference round trip

The reference round trip is the mean single-order round trip on the same
512-point midpoint grid as ``single_trip_capacity_per_hour``. Decision time
is recorded and is not part of the score. Ties break on the same half-and-half
mean ready-to-delivery time, then the same mean late fraction, then the
smaller distance, lateness, waiting-age and deadline-pressure weights.

Greedy ignores weights. The frozen set is still the set passed to every main
configuration, and Hungarian and both CP-SAT solvers receive that same object.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from courier_batching.costs import CostWeights
from courier_batching.cp_sat import DEFAULT_TIME_LIMIT_SEC, CpSatDecision, CpSatDispatcher
from courier_batching.load import (
    CONFIGURATION_NAMES,
    LoadGrid,
    default_load_grid,
)
from courier_batching.scenario import Scenario
from courier_batching.simulation import DispatchView, SimulationResult, simulate

PILOT_SEEDS = (4, 5)
_REFERENCE_GRID = 512
SINGLE_CONFIGURATIONS = ("hungarian", "cp_sat_singles")
PAIR_CONFIGURATIONS = ("cp_sat_pairs",)
PILOT_CONFIGURATIONS = SINGLE_CONFIGURATIONS + PAIR_CONFIGURATIONS

# Default scale, a stronger distance term, and stronger waiting terms.
WEIGHT_CANDIDATES = (
    CostWeights(distance=1, lateness=10, waiting_age=1, deadline_pressure=1),
    CostWeights(distance=5, lateness=10, waiting_age=1, deadline_pressure=1),
    CostWeights(distance=1, lateness=10, waiting_age=5, deadline_pressure=5),
)

CRITERION = (
    "Lower is better. Score one pilot run as late_fraction "
    "+ mean_ready_to_delivery_min / deadline_slack_min "
    "+ km_per_delivered_order / reference_round_trip_km. "
    "reference_round_trip_km is the mean single-order round trip on the "
    "512-point midpoint grid used by single_trip_capacity_per_hour. "
    "Average that score within hungarian and within cp_sat_singles, then "
    "average those two means for the single-order score. Average it within "
    "cp_sat_pairs for the pair score. The weight-set score is half the "
    "single-order score plus half the pair score. mean_decision_sec is not "
    "used. Ties break by that same half-and-half mean of "
    "mean_ready_to_delivery_min, then of late_fraction, then by smaller "
    "distance, lateness, waiting_age and deadline_pressure."
)


def pilot_load_grid() -> LoadGrid:
    """Return the default load grid with seeds that the main comparison does not use."""

    main = default_load_grid()
    if set(PILOT_SEEDS) & set(main.seeds):
        raise RuntimeError("pilot seeds overlap the default load grid")
    return LoadGrid(
        levels=main.levels,
        seeds=PILOT_SEEDS,
        courier_count=main.courier_count,
        horizon_min=main.horizon_min,
        area_half_side_km=main.area_half_side_km,
        speed_km_per_min=main.speed_km_per_min,
        deadline_slack_min=main.deadline_slack_min,
        deadline_slack_max_min=main.deadline_slack_max_min,
        darkstore_x_km=main.darkstore_x_km,
        darkstore_y_km=main.darkstore_y_km,
    )


def mean_single_round_trip_km(area_half_side_km: float) -> float:
    """Mean round-trip kilometers for one uniform stop in the service square.

    The midpoint grid is the one ``single_trip_capacity_per_hour`` uses before
    it rounds travel up to a dispatch tick. One quadrant stands in for the
    square because distance depends on absolute coordinates.
    """

    if isinstance(area_half_side_km, bool) or not isinstance(area_half_side_km, (int, float)):
        raise TypeError("area_half_side_km must be a number")
    area_km = float(area_half_side_km)
    if not math.isfinite(area_km) or area_km < 0:
        raise ValueError("area_half_side_km must be a nonnegative finite number")
    if area_km == 0:
        return 0.0
    offsets = (np.arange(_REFERENCE_GRID) + 0.5) * (area_km / _REFERENCE_GRID)
    return float((2.0 * np.hypot(offsets[:, None], offsets)).mean())


def route_candidate_count(ready_count: int, *, allow_pairs: bool) -> int:
    """Count single routes, or singles plus both visit orders of every pair."""

    if type(ready_count) is not int or ready_count < 0:
        raise ValueError("ready_count must be a nonnegative integer")
    if type(allow_pairs) is not bool:
        raise TypeError("allow_pairs must be a bool")
    if allow_pairs:
        return ready_count * ready_count
    return ready_count


def select_weights(
    grouped_runs: Sequence[tuple[CostWeights, Sequence[dict]]],
    *,
    deadline_slack_min: float,
    reference_km: float,
) -> tuple[CostWeights, tuple[dict, ...]]:
    """Pick the unique minimum-score weight set. Decision time is ignored."""

    if deadline_slack_min <= 0 or not math.isfinite(deadline_slack_min):
        raise ValueError("deadline_slack_min must be positive and finite")
    if reference_km <= 0 or not math.isfinite(reference_km):
        raise ValueError("reference_km must be positive and finite")
    if not grouped_runs:
        raise ValueError("weight candidates must not be empty")

    scored: list[tuple[tuple, CostWeights, dict]] = []
    seen: set[tuple[int, int, int, int]] = set()
    for weights, runs in grouped_runs:
        if not isinstance(weights, CostWeights):
            raise TypeError("weights must be CostWeights")
        key = _weight_key(weights)
        if key in seen:
            raise ValueError("weight candidates must be unique")
        seen.add(key)
        summary = _score_runs(
            runs,
            deadline_slack_min=deadline_slack_min,
            reference_km=reference_km,
        )
        summary["weights"] = _weights_dict(weights)
        scored.append((_rank(summary, weights), weights, summary))
    scored.sort(key=lambda item: item[0])
    winner = scored[0][1]
    for _rank_key, weights, summary in scored:
        summary["chosen"] = weights is winner
    ordered = []
    by_key = {_weight_key(weights): summary for _rank_key, weights, summary in scored}
    for weights, _runs in grouped_runs:
        ordered.append(by_key[_weight_key(weights)])
    return winner, tuple(ordered)


def run_grid(
    grid: LoadGrid,
    weights: CostWeights,
    *,
    phase: str,
    configurations: Sequence[str] = CONFIGURATION_NAMES,
    time_limit_sec: float = DEFAULT_TIME_LIMIT_SEC,
) -> tuple[dict, ...]:
    """Simulate the requested configurations on every case of ``grid``.

    Each case is drawn once. All four dispatchers are bound to that scenario
    before any of them runs. ``time_limit_sec`` may be infinite on a pilot.
    """

    if not isinstance(grid, LoadGrid):
        raise TypeError("grid must be a LoadGrid")
    if not isinstance(weights, CostWeights):
        raise TypeError("weights must be CostWeights")
    if type(phase) is not str or phase == "":
        raise ValueError("phase must be a non-empty string")
    selected = _configuration_names(configurations)
    limit = _time_limit(time_limit_sec)
    records: list[dict] = []
    for case in grid.cases():
        bound = case.configurations(weights=weights, time_limit_sec=limit)
        if any(item.scenario is not case.scenario for item in bound):
            raise RuntimeError("configurations must share the case scenario")
        by_name = {item.name: item for item in bound}
        for name in selected:
            configuration = by_name[name]
            allow_pairs = _allow_pairs(name)
            observed = _ObservedDispatcher(configuration.dispatcher, allow_pairs=allow_pairs)
            result = simulate(configuration.scenario, observed)
            decisions = None
            if isinstance(configuration.dispatcher, CpSatDispatcher):
                decisions = tuple(configuration.dispatcher.decisions)
            candidate_counts = None if allow_pairs is None else observed.candidate_counts
            metrics = experiment_metrics(
                scenario=configuration.scenario,
                result=result,
                horizon_min=grid.horizon_min,
                ready_counts=observed.ready_counts,
                candidate_counts=candidate_counts,
                decisions=decisions,
            )
            records.append(
                {
                    "phase": phase,
                    "level": case.level.name,
                    "intensity_per_hour": case.level.intensity_per_hour,
                    "seed": case.seed,
                    "configuration": name,
                    "weights": _weights_dict(weights),
                    "time_limit_sec": None if math.isinf(limit) else limit,
                    **metrics,
                }
            )
    return tuple(records)


def experiment_metrics(
    *,
    scenario: Scenario,
    result: SimulationResult,
    horizon_min: float,
    ready_counts: Sequence[int],
    candidate_counts: Sequence[int] | None,
    decisions: Sequence[CpSatDecision] | None,
) -> dict:
    """Primary metrics, pair share, statuses and the horizon backlog.

    ``delivered_count`` and ``late_count`` include deliveries after the
    arrival horizon. A delivery at a time strictly greater than ``horizon_min``
    is counted in ``deliveries_after_horizon``. The queue at the horizon is
    the number of orders whose trip has not yet departed. Departure at the
    horizon minute still counts as queued when arrivals stop. Drain time is
    the minutes from the horizon until the last of those orders is delivered,
    or zero when that queue is empty.
    """

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario must be a Scenario")
    if not isinstance(result, SimulationResult):
        raise TypeError("result must be a SimulationResult")
    horizon = _finite("horizon_min", horizon_min)
    order_count = len(scenario.orders)
    delivered_count = len(result.deliveries)
    if delivered_count != order_count:
        raise RuntimeError("every generated order must be delivered")
    late_count = sum(
        delivery.delivery_min > delivery.deadline_min for delivery in result.deliveries
    )
    deliveries_after_horizon = sum(
        delivery.delivery_min > horizon for delivery in result.deliveries
    )
    paired_order_count = sum(len(trip.stops) for trip in result.trips if len(trip.stops) == 2)
    queued_deliveries = [
        stop.arrival_min
        for trip in result.trips
        for stop in trip.stops
        if trip.depart_min >= horizon
    ]
    if queued_deliveries:
        time_to_drain_min = max(queued_deliveries) - horizon
    else:
        time_to_drain_min = 0.0
    ready = [int(count) for count in ready_counts]
    if any(count < 0 for count in ready):
        raise ValueError("ready_counts must be nonnegative")
    status_counts = None
    fallback_count = None
    if decisions is not None:
        counts: dict[str, int] = {}
        fallback_count = 0
        logged_candidates = []
        for decision in decisions:
            if not isinstance(decision, CpSatDecision):
                raise TypeError("decisions must contain CpSatDecision values")
            counts[decision.status_name] = counts.get(decision.status_name, 0) + 1
            fallback_count += int(decision.fallback)
            logged_candidates.append(decision.candidate_count)
        status_counts = {name: counts[name] for name in sorted(counts)}
        if candidate_counts is not None and list(candidate_counts) != logged_candidates:
            raise RuntimeError("observed candidate counts do not match CP-SAT")
    max_candidate_count = None
    if candidate_counts is not None:
        counts_list = [int(count) for count in candidate_counts]
        if any(count < 0 for count in counts_list):
            raise ValueError("candidate_counts must be nonnegative")
        max_candidate_count = max(counts_list, default=0)
    return {
        "order_count": order_count,
        "delivered_count": delivered_count,
        "late_count": late_count,
        "late_fraction": float(result.late_delivery_rate),
        "mean_ready_to_delivery_min": float(result.mean_ready_to_delivery_min),
        "km_per_delivered_order": float(result.km_per_delivered_order),
        "mean_decision_sec": float(result.mean_computation_sec),
        "paired_order_count": paired_order_count,
        "pair_share": (paired_order_count / order_count) if order_count else 0.0,
        "deliveries_after_horizon": deliveries_after_horizon,
        "queue_at_horizon": len(queued_deliveries),
        "time_to_drain_min": time_to_drain_min,
        "last_return_min": float(result.end_min),
        "max_ready_queue": max(ready, default=0),
        "max_candidate_count": max_candidate_count,
        "cp_sat_status_counts": status_counts,
        "cp_sat_fallback_count": fallback_count,
    }


def run_experiment(
    output: Path,
    *,
    pilot_grid: LoadGrid | None = None,
    main_grid: LoadGrid | None = None,
    weight_candidates: Sequence[CostWeights] | None = None,
) -> dict:
    """Write pilot scores, per-run pilot rows and per-run main rows as JSON."""

    pilot = pilot_load_grid() if pilot_grid is None else pilot_grid
    main = default_load_grid() if main_grid is None else main_grid
    candidates = WEIGHT_CANDIDATES if weight_candidates is None else tuple(weight_candidates)
    if not isinstance(pilot, LoadGrid) or not isinstance(main, LoadGrid):
        raise TypeError("grids must be LoadGrid values")
    overlap = set(pilot.seeds) & set(main.seeds)
    if overlap:
        raise ValueError(f"pilot seeds overlap the main seeds: {sorted(overlap)}")
    reference_km = mean_single_round_trip_km(pilot.area_half_side_km)
    if reference_km <= 0:
        raise ValueError("pilot geography must have a positive reference round trip")
    grouped = []
    pilot_runs: list[dict] = []
    for weights in candidates:
        runs = run_grid(
            pilot,
            weights,
            phase="pilot",
            configurations=PILOT_CONFIGURATIONS,
            time_limit_sec=math.inf,
        )
        grouped.append((weights, runs))
        pilot_runs.extend(runs)
    chosen, table = select_weights(
        grouped,
        deadline_slack_min=pilot.deadline_slack_min,
        reference_km=reference_km,
    )
    main_runs = run_grid(
        main,
        chosen,
        phase="main",
        configurations=CONFIGURATION_NAMES,
        time_limit_sec=DEFAULT_TIME_LIMIT_SEC,
    )
    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)
    pilot_path = output_dir / "pilot.json"
    main_path = output_dir / "main.json"
    weights_path = output_dir / "chosen_weights.json"
    _write_json(
        pilot_path,
        {
            "schema": "courier-batching-pilot-v1",
            "criterion": CRITERION,
            "decision_time_in_score": False,
            "seeds": list(pilot.seeds),
            "excluded_main_seeds": list(main.seeds),
            "deadline_slack_min": pilot.deadline_slack_min,
            "reference_round_trip_km": reference_km,
            "time_limit_sec": None,
            "candidates": list(table),
            "runs": pilot_runs,
        },
    )
    _write_json(
        main_path,
        {
            "schema": "courier-batching-main-v1",
            "weights": _weights_dict(chosen),
            "time_limit_sec": DEFAULT_TIME_LIMIT_SEC,
            "seeds": list(main.seeds),
            "case_count": len(main.levels) * len(main.seeds),
            "configurations": list(CONFIGURATION_NAMES),
            "runs": list(main_runs),
        },
    )
    _write_json(weights_path, _weights_dict(chosen))
    chosen_summary = next(row for row in table if row["chosen"])
    return {
        "chosen_weights": _weights_dict(chosen),
        "score": chosen_summary["score"],
        "pilot_path": str(pilot_path),
        "main_path": str(main_path),
        "weights_path": str(weights_path),
    }


def main(argv: Sequence[str] | None = None) -> None:
    """Run the pilot and the main grid and write JSON outside the process."""

    parser = argparse.ArgumentParser(
        description="Calibrate cost weights on pilot seeds and run the default load grid."
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Directory for pilot.json, main.json and chosen_weights.json",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    written = run_experiment(args.output)
    weights = written["chosen_weights"]
    print(
        "chosen weights: "
        f"distance={weights['distance']} lateness={weights['lateness']} "
        f"waiting_age={weights['waiting_age']} "
        f"deadline_pressure={weights['deadline_pressure']}"
    )
    print(f"score: {written['score']}")
    print(f"pilot: {written['pilot_path']}")
    print(f"main: {written['main_path']}")
    print(f"weights: {written['weights_path']}")


class _ObservedDispatcher:
    """Count the ready queue, and route candidates when the solver builds them."""

    def __init__(self, dispatcher, *, allow_pairs: bool | None) -> None:
        self.dispatcher = dispatcher
        self.allow_pairs = allow_pairs
        self.ready_counts: list[int] = []
        self.candidate_counts: list[int] = []

    def __call__(self, view: DispatchView):
        ready = len(view.ready_orders)
        self.ready_counts.append(ready)
        if self.allow_pairs is not None:
            self.candidate_counts.append(
                route_candidate_count(ready, allow_pairs=self.allow_pairs)
            )
        return self.dispatcher(view)


def _score_runs(
    runs: Sequence[dict],
    *,
    deadline_slack_min: float,
    reference_km: float,
) -> dict:
    def component(record: dict) -> float:
        return (
            float(record["late_fraction"])
            + float(record["mean_ready_to_delivery_min"]) / deadline_slack_min
            + float(record["km_per_delivered_order"]) / reference_km
        )

    single = 0.5 * (
        _configuration_mean(runs, "hungarian", component)
        + _configuration_mean(runs, "cp_sat_singles", component)
    )
    pair = _configuration_mean(runs, "cp_sat_pairs", component)
    single_delay = 0.5 * (
        _configuration_mean(runs, "hungarian", _delay)
        + _configuration_mean(runs, "cp_sat_singles", _delay)
    )
    pair_delay = _configuration_mean(runs, "cp_sat_pairs", _delay)
    single_late = 0.5 * (
        _configuration_mean(runs, "hungarian", _late)
        + _configuration_mean(runs, "cp_sat_singles", _late)
    )
    pair_late = _configuration_mean(runs, "cp_sat_pairs", _late)
    return {
        "score": 0.5 * single + 0.5 * pair,
        "single_score": single,
        "pair_score": pair,
        "delay_min": 0.5 * single_delay + 0.5 * pair_delay,
        "late_fraction": 0.5 * single_late + 0.5 * pair_late,
    }


def _delay(record: dict) -> float:
    return float(record["mean_ready_to_delivery_min"])


def _late(record: dict) -> float:
    return float(record["late_fraction"])


def _configuration_mean(runs: Sequence[dict], name: str, value) -> float:
    matched = [record for record in runs if record.get("configuration") == name]
    if not matched:
        raise ValueError(f"missing pilot runs for {name}")
    return sum(value(record) for record in matched) / len(matched)


def _rank(summary: dict, weights: CostWeights) -> tuple:
    return (
        summary["score"],
        summary["delay_min"],
        summary["late_fraction"],
        weights.distance,
        weights.lateness,
        weights.waiting_age,
        weights.deadline_pressure,
    )


def _configuration_names(configurations: Sequence[str]) -> tuple[str, ...]:
    if isinstance(configurations, (str, bytes)) or not isinstance(configurations, Sequence):
        raise TypeError("configurations must be a sequence of names")
    names = tuple(configurations)
    if not names:
        raise ValueError("configurations must not be empty")
    unknown = [name for name in names if name not in CONFIGURATION_NAMES]
    if unknown:
        raise ValueError(f"unknown configuration {unknown[0]!r}")
    if len(set(names)) != len(names):
        raise ValueError("configurations must be unique")
    return tuple(name for name in CONFIGURATION_NAMES if name in names)


def _allow_pairs(name: str) -> bool | None:
    if name == "greedy":
        return None
    if name == "cp_sat_pairs":
        return True
    return False


def _time_limit(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("time_limit_sec must be a number")
    limit = float(value)
    if limit <= 0 or (not math.isfinite(limit) and not math.isinf(limit)):
        raise ValueError("time_limit_sec must be positive or infinite")
    return limit


def _finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _weight_key(weights: CostWeights) -> tuple[int, int, int, int]:
    return (
        weights.distance,
        weights.lateness,
        weights.waiting_age,
        weights.deadline_pressure,
    )


def _weights_dict(weights: CostWeights) -> dict[str, int]:
    return {
        "distance": weights.distance,
        "lateness": weights.lateness,
        "waiting_age": weights.waiting_age,
        "deadline_pressure": weights.deadline_pressure,
    }


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
