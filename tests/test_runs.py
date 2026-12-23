"""Pilot weight selection and the machine-readable main-grid runs."""

import json
import math
from pathlib import Path

import pytest

from courier_batching import (
    CONFIGURATION_NAMES,
    Assignment,
    CostWeights,
    LoadGrid,
    LoadLevel,
    Order,
    default_load_grid,
    greedy_dispatch,
    make_scenario,
    simulate,
)
from courier_batching import runs as runs_module
from courier_batching.cp_sat import CpSatDispatcher
from courier_batching.runs import (
    CRITERION,
    PILOT_SEEDS,
    WEIGHT_CANDIDATES,
    experiment_metrics,
    mean_single_round_trip_km,
    pilot_load_grid,
    route_candidate_count,
    run_experiment,
    run_grid,
    select_weights,
)


def test_pilot_seeds_match_the_main_grid_and_stay_disjoint():
    """The pilot changes seeds only. Fifteen main cases stay on seeds 1, 2 and 3."""

    main = default_load_grid()
    pilot = pilot_load_grid()

    assert PILOT_SEEDS == (4, 5)
    assert set(pilot.seeds).isdisjoint(main.seeds)
    assert len(main.levels) * len(main.seeds) == 15
    assert pilot.levels == main.levels
    assert pilot.courier_count == main.courier_count
    assert pilot.horizon_min == main.horizon_min
    assert pilot.area_half_side_km == main.area_half_side_km
    assert pilot.speed_km_per_min == main.speed_km_per_min
    assert pilot.deadline_slack_min == main.deadline_slack_min
    assert pilot.deadline_slack_max_min == main.deadline_slack_max_min
    assert pilot.darkstore_x_km == main.darkstore_x_km
    assert pilot.darkstore_y_km == main.darkstore_y_km


def test_reference_round_trip_matches_the_documented_mean_duration():
    """Half-side 2 km at 0.5 km/min is the 6.12 minute mean quoted by the load grid."""

    distance_km = mean_single_round_trip_km(2.0)

    assert distance_km / 0.5 == pytest.approx(6.12, abs=0.01)
    assert route_candidate_count(3, allow_pairs=False) == 3
    assert route_candidate_count(3, allow_pairs=True) == 9


def test_selection_is_fair_to_singles_and_ignores_decision_time():
    """A pair-only improvement loses. A huge decision time does not change the winner."""

    balanced = CostWeights()
    pair_biased = CostWeights(distance=5, lateness=10, waiting_age=1, deadline_pressure=1)
    grouped = [
        (balanced, _pilot_runs(late=0.0, delay=10.0, km=3.0, pair_delay=8.0, pair_km=2.4)),
        (
            pair_biased,
            _pilot_runs(
                late=0.5,
                singles_late=0.4,
                delay=20.0,
                singles_delay=18.0,
                km=3.0,
                pair_delay=5.0,
                pair_km=1.5,
                decision_sec=0.0,
            ),
        ),
    ]
    grouped[0][1][0]["mean_decision_sec"] = 100.0
    grouped[0][1].append(
        {
            "configuration": "greedy",
            "late_fraction": 1.0,
            "mean_ready_to_delivery_min": 100.0,
            "km_per_delivered_order": 100.0,
            "mean_decision_sec": 0.0,
        }
    )

    winner, table = select_weights(grouped, deadline_slack_min=30.0, reference_km=3.0)
    again, _repeated = select_weights(grouped, deadline_slack_min=30.0, reference_km=3.0)

    assert winner == balanced
    assert again == balanced
    assert table[0]["score"] == pytest.approx(1.2)
    assert table[1]["score"] == pytest.approx(1.375)
    assert table[0]["chosen"] is True
    assert table[1]["chosen"] is False
    assert "mean_decision_sec is not used" in CRITERION


def test_equal_scores_break_ties_on_the_weight_tuple():
    """The smaller deadline pressure wins when service and distance scores match."""

    runs = _pilot_runs(late=0.0, delay=10.0, km=3.0, pair_delay=8.0, pair_km=2.4)
    higher = CostWeights(distance=1, lateness=10, waiting_age=1, deadline_pressure=2)
    lower = CostWeights(distance=1, lateness=10, waiting_age=1, deadline_pressure=1)

    winner, table = select_weights(
        [(higher, runs), (lower, [dict(record) for record in runs])],
        deadline_slack_min=30.0,
        reference_km=3.0,
    )

    assert winner == lower
    assert [row["chosen"] for row in table] == [False, True]


def test_summary_counts_pairs_the_horizon_queue_and_later_deliveries():
    """Counts keep the delivery after the horizon, and a delivery at the horizon is on time."""

    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=10.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
            Order(order_id=2, x_km=1.0, y_km=0.0, ready_min=9.0, deadline_min=40.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    result = simulate(scenario, greedy_dispatch)
    metrics = experiment_metrics(
        scenario=scenario,
        result=result,
        horizon_min=10.0,
        ready_counts=(1, 1),
        candidate_counts=None,
        decisions=None,
    )

    assert metrics["order_count"] == 2
    assert metrics["delivered_count"] == 2
    assert metrics["late_count"] == 0
    assert metrics["late_fraction"] == 0.0
    assert metrics["deliveries_after_horizon"] == 1
    assert metrics["queue_at_horizon"] == 1
    assert metrics["time_to_drain_min"] == pytest.approx(11.0)
    assert metrics["last_return_min"] == pytest.approx(22.0)
    assert metrics["km_per_delivered_order"] == pytest.approx(11.0)
    assert metrics["mean_ready_to_delivery_min"] == pytest.approx(11.0)
    assert metrics["pair_share"] == 0.0
    assert metrics["max_candidate_count"] is None
    assert metrics["cp_sat_status_counts"] is None
    assert metrics["cp_sat_fallback_count"] is None
    assert set(metrics) >= {
        "late_fraction",
        "mean_ready_to_delivery_min",
        "km_per_delivered_order",
        "mean_decision_sec",
        "pair_share",
        "deliveries_after_horizon",
        "queue_at_horizon",
        "time_to_drain_min",
        "max_candidate_count",
    }


def test_pair_share_counts_both_orders_on_a_two_stop_trip():
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),
            Order(order_id=2, x_km=4.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    def pair(view):
        return (Assignment(courier_id=1, order_ids=(1, 2)),)

    result = simulate(scenario, pair)
    metrics = experiment_metrics(
        scenario=scenario,
        result=result,
        horizon_min=30.0,
        ready_counts=(2,),
        candidate_counts=(4,),
        decisions=None,
    )

    assert metrics["paired_order_count"] == 2
    assert metrics["pair_share"] == 1.0
    assert metrics["km_per_delivered_order"] == pytest.approx(4.0)
    assert metrics["max_candidate_count"] == 4


def test_run_grid_shares_one_scenario_and_matches_cp_sat_candidate_counts(monkeypatch):
    """Four configurations see one drawn scenario. Pair candidates follow the ready queue."""

    seen = []
    real = runs_module.simulate

    def spy(scenario, dispatcher, **kwargs):
        seen.append(scenario)
        result = real(scenario, dispatcher, **kwargs)
        inner = dispatcher.dispatcher
        if isinstance(inner, CpSatDispatcher):
            logged = [decision.candidate_count for decision in inner.decisions]
            assert dispatcher.candidate_counts == logged
            assert logged == [
                route_candidate_count(ready, allow_pairs=inner._allow_pairs)
                for ready in dispatcher.ready_counts
            ]
        return result

    monkeypatch.setattr(runs_module, "simulate", spy)
    grid = _tiny_grid(seed=7)
    records = run_grid(grid, CostWeights(), phase="main", time_limit_sec=math.inf)
    pairs = records[3]

    assert len(seen) == 4
    assert len({id(scenario) for scenario in seen}) == 1
    assert [record["configuration"] for record in records] == list(CONFIGURATION_NAMES)
    assert len({record["order_count"] for record in records}) == 1
    assert all(record["delivered_count"] == record["order_count"] for record in records)
    assert pairs["configuration"] == "cp_sat_pairs"
    assert pairs["cp_sat_fallback_count"] == 0
    assert set(pairs["cp_sat_status_counts"]) <= {"OPTIMAL", "FEASIBLE"}
    assert pairs["max_candidate_count"] >= 1


def test_experiment_freezes_one_weight_set_and_writes_pilot_and_main_runs(tmp_path: Path):
    """A tiny disjoint pilot selects weights that every main row then reuses."""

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
    pilot_payload = json.loads((tmp_path / "pilot.json").read_text(encoding="utf-8"))
    main_payload = json.loads((tmp_path / "main.json").read_text(encoding="utf-8"))
    weights_payload = json.loads((tmp_path / "chosen_weights.json").read_text(encoding="utf-8"))

    assert written["chosen_weights"] == weights_payload
    assert (
        weights_payload["distance"],
        weights_payload["lateness"],
        weights_payload["waiting_age"],
        weights_payload["deadline_pressure"],
    ) in {
        (weights.distance, weights.lateness, weights.waiting_age, weights.deadline_pressure)
        for weights in candidates
    }
    assert pilot_payload["decision_time_in_score"] is False
    assert pilot_payload["time_limit_sec"] is None
    assert {run["seed"] for run in pilot_payload["runs"]} == {8}
    assert {run["configuration"] for run in pilot_payload["runs"]} == set(
        runs_module.PILOT_CONFIGURATIONS
    )
    assert main_payload["case_count"] == 1
    assert main_payload["time_limit_sec"] == 1.0
    assert [run["configuration"] for run in main_payload["runs"]] == list(CONFIGURATION_NAMES)
    assert {run["seed"] for run in main_payload["runs"]} == {9}
    assert all(run["weights"] == weights_payload for run in main_payload["runs"])
    assert all(run["phase"] == "main" for run in main_payload["runs"])
    assert sum(row["chosen"] for row in pilot_payload["candidates"]) == 1
    with pytest.raises(ValueError, match="overlap"):
        run_experiment(tmp_path / "overlap", pilot_grid=pilot, main_grid=pilot)


def test_default_weight_candidates_are_the_small_shared_set():
    assert WEIGHT_CANDIDATES == (
        CostWeights(distance=1, lateness=10, waiting_age=1, deadline_pressure=1),
        CostWeights(distance=5, lateness=10, waiting_age=1, deadline_pressure=1),
        CostWeights(distance=1, lateness=10, waiting_age=5, deadline_pressure=5),
    )


def _pilot_runs(
    *,
    late: float,
    delay: float,
    km: float,
    pair_delay: float,
    pair_km: float,
    singles_late: float | None = None,
    singles_delay: float | None = None,
    decision_sec: float = 50.0,
) -> list[dict]:
    single_late = late if singles_late is None else singles_late
    single_delay = delay if singles_delay is None else singles_delay
    return [
        _row("hungarian", late, delay, km, decision_sec),
        _row("cp_sat_singles", single_late, single_delay, km, decision_sec),
        _row("cp_sat_pairs", 0.0, pair_delay, pair_km, decision_sec),
    ]


def _row(name: str, late: float, delay: float, km: float, decision_sec: float) -> dict:
    return {
        "configuration": name,
        "late_fraction": late,
        "mean_ready_to_delivery_min": delay,
        "km_per_delivered_order": km,
        "mean_decision_sec": decision_sec,
    }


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


