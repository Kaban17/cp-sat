"""Versioned JSON for replaying one main-grid load and seed.

Each case stores the dark store, the fleet, and every order once. The four
strategies then store only their trips and decision timings. Times stay in
fractional minutes. Computation times stay in fractional seconds, including
a decision that sends no courier.

Playback reads that JSON back. An order is in the queue when it is ready and
its trip has not departed: ``ready_min <= t < depart_min``. At the departure
instant it leaves the queue. Couriers move in a straight line at constant
speed from the store through the stops in visit order and back to the store.
At a leg's first instant the courier is still at that leg's origin. At the
leg's last instant the courier is at its end. A leg of zero duration is
already at its end. Outside a trip the courier is at the store. When one
trip returns at the same instant the next one leaves, the courier is at the
store.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from courier_batching.load import CONFIGURATION_NAMES, LoadCase
from courier_batching.scenario import (
    Scenario,
    StreamSpec,
    _as_finite,
    _as_int,
    require_single_store_scenario,
)
from courier_batching.simulation import SimulationResult

REPLAY_SCHEMA = "courier-batching-replay-v1"


def record_case(case: LoadCase, results: Mapping[str, SimulationResult]) -> dict:
    """Build one replay case from the scenario and the four results just simulated."""

    if not isinstance(case, LoadCase):
        raise TypeError("case must be a LoadCase")
    stream = case.scenario.stream
    if not isinstance(stream, StreamSpec):
        raise ValueError("replay requires a generated scenario")
    return build_replay_case(
        level=case.level.name,
        seed=case.seed,
        intensity_per_hour=stream.intensity_per_hour,
        horizon_min=stream.horizon_min,
        area_half_side_km=stream.area_half_side_km,
        deadline_slack_min=stream.deadline_slack_min,
        deadline_slack_max_min=stream.deadline_slack_max_min,
        scenario=case.scenario,
        results=results,
    )


def build_replay_case(
    *,
    level: str,
    seed: int,
    intensity_per_hour: float,
    horizon_min: float,
    area_half_side_km: float,
    deadline_slack_min: float,
    deadline_slack_max_min: float | None,
    scenario: Scenario,
    results: Mapping[str, SimulationResult],
) -> dict:
    """Record shared geography once and one trip log per strategy."""

    if type(level) is not str or level == "":
        raise ValueError("level must be a non-empty string")
    known_seed = _as_int("seed", seed)
    if known_seed < 0:
        raise ValueError("seed must be nonnegative")
    require_single_store_scenario(scenario)
    strategies = _strategies(results)
    slack_max = (
        None
        if deadline_slack_max_min is None
        else _as_finite("deadline_slack_max_min", deadline_slack_max_min)
    )
    return {
        "level": level,
        "seed": known_seed,
        "intensity_per_hour": _as_finite("intensity_per_hour", intensity_per_hour),
        "horizon_min": _as_finite("horizon_min", horizon_min),
        "area_half_side_km": _as_finite("area_half_side_km", area_half_side_km),
        "deadline_slack_min": _as_finite("deadline_slack_min", deadline_slack_min),
        "deadline_slack_max_min": slack_max,
        "speed_km_per_min": float(scenario.speed_km_per_min),
        "darkstore_x_km": float(scenario.darkstore_x_km),
        "darkstore_y_km": float(scenario.darkstore_y_km),
        "courier_ids": list(range(1, scenario.courier_count + 1)),
        "orders": [
            {
                "order_id": order.order_id,
                "x_km": float(order.x_km),
                "y_km": float(order.y_km),
                "ready_min": float(order.ready_min),
                "deadline_min": float(order.deadline_min),
            }
            for order in scenario.orders
        ],
        "strategies": {
            name: _strategy_log(strategies[name]) for name in CONFIGURATION_NAMES
        },
    }


def replay_document(cases: Sequence[Mapping]) -> dict:
    """Wrap cases in a versioned document whose selection lists every load and seed."""

    if isinstance(cases, (str, bytes)) or not isinstance(cases, Sequence):
        raise TypeError("cases must be a sequence of replay cases")
    stored = [dict(case) for case in cases]
    selection = [{"level": case["level"], "seed": case["seed"]} for case in stored]
    return {
        "schema": REPLAY_SCHEMA,
        "case_count": len(stored),
        "selection": selection,
        "cases": stored,
    }


def select_case(document: Mapping, *, level: str, seed: int) -> dict:
    """Return the one case for this load name and seed."""

    if document.get("schema") != REPLAY_SCHEMA:
        raise ValueError("unsupported replay schema")
    known_seed = _as_int("seed", seed)
    matches = [
        case
        for case in document["cases"]
        if case["level"] == level and case["seed"] == known_seed
    ]
    if len(matches) != 1:
        raise KeyError(f"replay case {level!r} seed {known_seed} not found")
    return matches[0]


def queue_at(case: Mapping, strategy: str, time_min: float) -> tuple[int, ...]:
    """Order ids that are ready and still waiting to depart, earliest first.

    Departure at ``time_min`` has already left the queue. An order becomes
    visible at its ready time, including that exact minute.
    """

    moment = _as_finite("time_min", time_min)
    log = _strategy(case, strategy)
    depart_by_order: dict[int, float] = {}
    for trip in log["trips"]:
        depart_min = float(trip["depart_min"])
        for stop in trip["stops"]:
            order_id = int(stop["order_id"])
            if order_id in depart_by_order:
                raise ValueError(f"order {order_id} departs more than once")
            depart_by_order[order_id] = depart_min
    queued = []
    for order in case["orders"]:
        order_id = int(order["order_id"])
        if order_id not in depart_by_order:
            raise ValueError(f"order {order_id} has no departure")
        if float(order["ready_min"]) <= moment < depart_by_order[order_id]:
            queued.append(order)
    queued.sort(key=lambda order: (float(order["ready_min"]), int(order["order_id"])))
    return tuple(int(order["order_id"]) for order in queued)


def courier_positions(
    case: Mapping, strategy: str, time_min: float
) -> dict[int, tuple[float, float]]:
    """Each courier's coordinates in kilometers at ``time_min``."""

    moment = _as_finite("time_min", time_min)
    log = _strategy(case, strategy)
    store = (float(case["darkstore_x_km"]), float(case["darkstore_y_km"]))
    orders_xy = {
        int(order["order_id"]): (float(order["x_km"]), float(order["y_km"]))
        for order in case["orders"]
    }
    trips_by_courier: dict[int, list[dict]] = {}
    for trip in log["trips"]:
        trips_by_courier.setdefault(int(trip["courier_id"]), []).append(trip)
    positions: dict[int, tuple[float, float]] = {}
    for courier_id in case["courier_ids"]:
        courier_id = int(courier_id)
        active = [
            trip
            for trip in trips_by_courier.get(courier_id, ())
            if float(trip["depart_min"]) <= moment <= float(trip["return_min"])
        ]
        if not active:
            positions[courier_id] = store
            continue
        trip = max(active, key=lambda item: float(item["depart_min"]))
        positions[courier_id] = _position_on_trip(trip, moment, store, orders_xy)
    return positions


def _strategies(results: Mapping[str, SimulationResult]) -> dict[str, SimulationResult]:
    if not isinstance(results, Mapping):
        raise TypeError("results must map configuration names to simulation results")
    names = tuple(results)
    if set(names) != set(CONFIGURATION_NAMES) or len(names) != len(CONFIGURATION_NAMES):
        raise ValueError("replay requires all four strategies")
    chosen: dict[str, SimulationResult] = {}
    for name in CONFIGURATION_NAMES:
        result = results[name]
        if not isinstance(result, SimulationResult):
            raise TypeError("results must map configuration names to simulation results")
        chosen[name] = result
    return chosen


def _strategy_log(result: SimulationResult) -> dict:
    departures = {trip.depart_min for trip in result.trips}
    return {
        "trips": [
            {
                "courier_id": trip.courier_id,
                "depart_min": float(trip.depart_min),
                "stops": [
                    {
                        "order_id": stop.order_id,
                        "arrival_min": float(stop.arrival_min),
                    }
                    for stop in trip.stops
                ],
                "return_min": float(trip.return_min),
            }
            for trip in result.trips
        ],
        "decisions": [
            {
                "time_min": float(timing.time_min),
                "computation_sec": float(timing.computation_sec),
                "wait": timing.time_min not in departures,
            }
            for timing in result.decision_timings
        ],
    }


def _strategy(case: Mapping, strategy: str) -> dict:
    if strategy not in CONFIGURATION_NAMES:
        raise ValueError(f"unknown strategy {strategy!r}")
    try:
        return case["strategies"][strategy]
    except KeyError:
        raise ValueError(f"unknown strategy {strategy!r}") from None


def _position_on_trip(
    trip: Mapping,
    time_min: float,
    store: tuple[float, float],
    orders_xy: Mapping[int, tuple[float, float]],
) -> tuple[float, float]:
    points = [store]
    times = [float(trip["depart_min"])]
    for stop in trip["stops"]:
        points.append(orders_xy[int(stop["order_id"])])
        times.append(float(stop["arrival_min"]))
    points.append(store)
    times.append(float(trip["return_min"]))
    chosen = None
    for index in range(len(times) - 1):
        start = times[index]
        end = times[index + 1]
        if end < start:
            raise ValueError("trip times go backwards")
        if start <= time_min <= end:
            chosen = index
    if chosen is None:
        raise ValueError("time is outside the trip")
    start = times[chosen]
    end = times[chosen + 1]
    origin = points[chosen]
    destination = points[chosen + 1]
    if end == start:
        return destination
    fraction = (time_min - start) / (end - start)
    return (
        origin[0] + fraction * (destination[0] - origin[0]),
        origin[1] + fraction * (destination[1] - origin[1]),
    )
