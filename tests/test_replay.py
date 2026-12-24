"""Replay JSON is enough to place the queue and the couriers."""

import json
import math
from pathlib import Path

import pytest

from courier_batching import (
    CONFIGURATION_NAMES,
    REPLAY_SCHEMA,
    Assignment,
    CostWeights,
    DispatchView,
    LoadGrid,
    LoadLevel,
    Order,
    build_replay_case,
    courier_positions,
    make_scenario,
    queue_at,
    replay_document,
    select_case,
    simulate,
)
from courier_batching import runs as runs_module
from courier_batching import simulation as simulation_module
from courier_batching.runs import PILOT_CONFIGURATIONS, run_experiment, run_grid


def test_queue_and_return_boundaries_round_trip_through_json():
    """Ready time enters the queue. Departure, the stop and the return leave exact points."""

    scenario = make_scenario(
        darkstore_x_km=1.0,
        darkstore_y_km=1.0,
        orders=(
            Order(order_id=8, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),
            Order(order_id=2, x_km=4.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),
            Order(order_id=9, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),
        ),
        courier_count=2,
        speed_km_per_min=1.0,
    )

    def dispatcher(view: DispatchView):
        if view.time_min == 0.0:
            return (
                Assignment(courier_id=2, order_ids=(8,)),
                Assignment(courier_id=1, order_ids=(2,)),
            )
        return (Assignment(courier_id=2, order_ids=(9,)),)

    case = _loaded(scenario, dispatcher, level="edge", seed=1)

    assert queue_at(case, "greedy", -0.1) == ()
    assert queue_at(case, "greedy", 0.0) == (9,)
    assert queue_at(case, "greedy", 0.5) == (9,)
    assert queue_at(case, "greedy", 1.0) == ()
    assert courier_positions(case, "greedy", 0.0) == {1: (1.0, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 0.5) == {1: (1.5, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 1.0) == {1: (2.0, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 3.0) == {1: (4.0, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 4.5) == {1: (2.5, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 6.0) == {1: (1.0, 1.0), 2: (1.0, 1.0)}
    assert courier_positions(case, "greedy", 6.5) == {1: (1.0, 1.0), 2: (1.0, 1.0)}


def test_motion_between_stops_uses_visit_order_and_keeps_a_wait(monkeypatch):
    """A one-minute wait is recorded. The courier is halfway along each leg."""

    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=2, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=40.0),
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=40.0),
        ),
        courier_count=2,
        speed_km_per_min=0.5,
    )
    clock = iter((0.0, 0.125, 1.0, 1.5))

    def dispatcher(view: DispatchView):
        if view.time_min == 0.0:
            return ()
        return (Assignment(courier_id=1, order_ids=(1, 2)),)

    monkeypatch.setattr(simulation_module, "monotonic", lambda: next(clock))
    case = _loaded(scenario, dispatcher, level="triangle", seed=2)

    strategy = case["strategies"]["greedy"]
    assert strategy["decisions"] == [
        {"time_min": 0.0, "computation_sec": 0.125, "wait": True},
        {"time_min": 1.0, "computation_sec": 0.5, "wait": False},
    ]
    assert strategy["trips"][0]["stops"][0]["arrival_min"] == 7.0
    assert strategy["trips"][0]["stops"][1]["arrival_min"] == 17.0
    assert strategy["trips"][0]["return_min"] == 25.0
    assert "orders" not in strategy
    assert "darkstore_x_km" not in strategy
    assert queue_at(case, "greedy", 0.0) == (1, 2)
    assert queue_at(case, "greedy", 1.0) == ()
    assert courier_positions(case, "greedy", 0.0)[1] == (0.0, 0.0)
    assert courier_positions(case, "greedy", 1.0)[1] == (0.0, 0.0)
    assert courier_positions(case, "greedy", 4.0)[1] == (1.5, 0.0)
    assert courier_positions(case, "greedy", 7.0)[1] == (3.0, 0.0)
    assert courier_positions(case, "greedy", 12.0)[1] == (1.5, 2.0)
    assert courier_positions(case, "greedy", 17.0)[1] == (0.0, 4.0)
    assert courier_positions(case, "greedy", 21.0)[1] == (0.0, 2.0)
    assert courier_positions(case, "greedy", 25.0)[1] == (0.0, 0.0)
    assert courier_positions(case, "greedy", 12.0)[2] == (0.0, 0.0)


def test_zero_length_leg_and_fractional_arrival_stay_exact():
    """A repeated address takes no time. A diagonal arrival survives JSON unchanged."""

    same_point = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),
            Order(order_id=2, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    def both(view: DispatchView):
        del view
        return (Assignment(courier_id=1, order_ids=(1, 2)),)

    case = _loaded(same_point, both, level="same", seed=3)
    trip = case["strategies"]["hungarian"]["trips"][0]

    assert trip["stops"][0]["arrival_min"] == 3.0
    assert trip["stops"][1]["arrival_min"] == 3.0
    assert courier_positions(case, "hungarian", 0.0)[1] == (0.0, 0.0)
    assert courier_positions(case, "hungarian", 1.5)[1] == (1.5, 0.0)
    assert courier_positions(case, "hungarian", 3.0)[1] == (3.0, 0.0)
    assert courier_positions(case, "hungarian", 4.5)[1] == (1.5, 0.0)
    assert courier_positions(case, "hungarian", 6.0)[1] == (0.0, 0.0)

    diagonal = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=1, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    result = simulate(diagonal, lambda view: (Assignment(courier_id=1, order_ids=(1,)),))
    arrival = result.trips[0].stops[0].arrival_min
    loaded = _loaded(
        diagonal,
        lambda view: (Assignment(courier_id=1, order_ids=(1,)),),
        level="diagonal",
        seed=4,
    )
    stored = loaded["strategies"]["greedy"]["trips"][0]["stops"][0]["arrival_min"]
    moment = arrival / 3.0

    assert stored == arrival == math.hypot(1.0, 1.0)
    assert courier_positions(loaded, "greedy", moment)[1] == (moment / arrival, moment / arrival)
    assert courier_positions(loaded, "greedy", arrival / 2.0)[1] == (0.5, 0.5)


def test_late_ready_order_waits_at_the_store_until_its_departure_tick():
    """The order joins at its ready time. The courier is still at the store until the tick."""

    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=4, x_km=2.0, y_km=0.0, ready_min=2.5, deadline_min=20.0),),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    case = _loaded(
        scenario,
        lambda view: (Assignment(courier_id=1, order_ids=(4,)),),
        level="late",
        seed=5,
    )

    assert queue_at(case, "cp_sat_singles", 2.5) == (4,)
    assert queue_at(case, "cp_sat_singles", math.nextafter(2.5, 0.0)) == ()
    assert queue_at(case, "cp_sat_singles", 3.0) == ()
    assert courier_positions(case, "cp_sat_singles", 2.5)[1] == (0.0, 0.0)
    assert courier_positions(case, "cp_sat_singles", 3.0)[1] == (0.0, 0.0)
    assert courier_positions(case, "cp_sat_singles", 4.0)[1] == (1.0, 0.0)
    assert courier_positions(case, "cp_sat_singles", 5.0)[1] == (2.0, 0.0)
    assert courier_positions(case, "cp_sat_singles", 6.0)[1] == (1.0, 0.0)
    assert courier_positions(case, "cp_sat_singles", 7.0)[1] == (0.0, 0.0)


def test_main_replay_reuses_one_simulation_and_skips_the_pilot(tmp_path: Path, monkeypatch):
    """Metrics and replay share each main timing. Pilot seeds are absent from the file."""

    calls = []
    real = runs_module.simulate

    def spy(scenario, dispatcher, **kwargs):
        calls.append(scenario)
        return real(scenario, dispatcher, **kwargs)

    monkeypatch.setattr(runs_module, "simulate", spy)
    pilot = _tiny_grid(seed=8)
    main = _tiny_grid(seed=9)
    candidates = (
        CostWeights(),
        CostWeights(distance=4, lateness=10, waiting_age=1, deadline_pressure=1),
    )

    written = run_experiment(
        tmp_path,
        pilot_grid=pilot,
        main_grid=main,
        weight_candidates=candidates,
    )
    document = json.loads((tmp_path / "replay.json").read_text(encoding="utf-8"))
    main_payload = json.loads((tmp_path / "main.json").read_text(encoding="utf-8"))
    case = select_case(document, level="short", seed=9)

    assert written["replay_path"] == str(tmp_path / "replay.json")
    assert {path.name for path in tmp_path.iterdir()} == {
        "pilot.json",
        "main.json",
        "chosen_weights.json",
        "replay.json",
    }
    assert len(calls) == 2 * len(PILOT_CONFIGURATIONS) + len(CONFIGURATION_NAMES)
    assert len({id(scenario) for scenario in calls[-len(CONFIGURATION_NAMES):]}) == 1
    assert document["schema"] == REPLAY_SCHEMA
    assert document["case_count"] == main_payload["case_count"] == 1
    assert document["selection"] == [{"level": "short", "seed": 9}]
    assert [item["seed"] for item in document["cases"]] == [9]
    assert list(case["strategies"]) == list(CONFIGURATION_NAMES)
    assert case["courier_ids"] == [1, 2]
    assert [order["order_id"] for order in case["orders"]] == [
        order.order_id for order in calls[-1].orders
    ]
    assert case["orders"][0]["ready_min"] == calls[-1].orders[0].ready_min
    assert case["darkstore_x_km"] == calls[-1].darkstore_x_km
    assert case["horizon_min"] == 5.0
    assert case["intensity_per_hour"] == 60.0
    for run in main_payload["runs"]:
        log = case["strategies"][run["configuration"]]
        timings = [decision["computation_sec"] for decision in log["decisions"]]
        assert sum(timings) / len(timings) == run["mean_decision_sec"]
        assert max(trip["return_min"] for trip in log["trips"]) == run["last_return_min"]
        assert "orders" not in log
    with pytest.raises(KeyError):
        select_case(document, level="short", seed=8)
    with pytest.raises(ValueError, match="all four"):
        run_grid(
            pilot,
            CostWeights(),
            phase="pilot",
            configurations=PILOT_CONFIGURATIONS,
            replay_cases=[],
        )


def _loaded(scenario, dispatcher, *, level: str, seed: int) -> dict:
    result = simulate(scenario, dispatcher)
    case = build_replay_case(
        level=level,
        seed=seed,
        intensity_per_hour=1.0,
        horizon_min=1.0,
        area_half_side_km=1.0,
        deadline_slack_min=1.0,
        deadline_slack_max_min=None,
        scenario=scenario,
        results={name: result for name in CONFIGURATION_NAMES},
    )
    document = json.loads(json.dumps(replay_document((case,))))
    return select_case(document, level=level, seed=seed)


def _tiny_grid(seed: int) -> LoadGrid:
    return LoadGrid(
        levels=(LoadLevel(name="short", intensity_per_hour=60.0),),
        seeds=(seed,),
        courier_count=2,
        horizon_min=5.0,
        area_half_side_km=1.0,
        speed_km_per_min=0.5,
        deadline_slack_min=30.0,
    )
