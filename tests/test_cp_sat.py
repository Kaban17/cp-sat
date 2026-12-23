"""CP-SAT route selection against exhaustive search, Hungarian, and timeouts."""

import itertools
import logging
import random

import pytest
from ortools.sat.python import cp_model

from courier_batching import (
    CostWeights,
    CpSatDecision,
    DispatchView,
    Order,
    greedy_dispatch,
    make_cp_sat_dispatcher,
    make_dispatch_costs,
    make_hungarian_dispatcher,
    make_scenario,
    simulate,
)
from courier_batching import cp_sat as cp_sat_module


def test_nearby_pair_matches_hand_cost_and_beats_single_trips():
    """Two nearby orders at minute 1 cost 2400 together and 4400 apart.

    Each single round trip is 2 km or 2.4 km. Either pair visit order is 2.4 km
    and leaves nobody waiting, which is cheaper than sending both couriers.
    """

    scenario = _nearby()
    view = _view(scenario, time_min=1.0, courier_ids=(1, 2))
    dispatch = make_cp_sat_dispatcher(scenario)
    assignments = dispatch(view)
    decision = dispatch.decisions[-1]

    assert decision == CpSatDecision(
        time_min=1.0,
        status_name='OPTIMAL',
        fallback=False,
        objective=2400,
        candidate_count=4,
    )
    assert assignment_cost(_priced(scenario, view, allow_pairs=True), view, assignments) == 2400
    assert len(assignments) == 1
    assert len(assignments[0].order_ids) == 2
    assert assignments[0].courier_id == 1

    singles = make_cp_sat_dispatcher(scenario, allow_pairs=False)
    single_assignments = singles(view)
    assert singles.decisions[-1].objective == 4400
    assert [assignment.order_ids for assignment in single_assignments] == [(1,), (2,)]
    assert [assignment.courier_id for assignment in single_assignments] == [1, 2]


@pytest.mark.parametrize('allow_pairs', [True, False])
@pytest.mark.parametrize(
    'weights',
    [CostWeights(), CostWeights(distance=3, lateness=100)],
)
def test_objective_matches_exhaustive_search(allow_pairs, weights):
    cases = (
        (_nearby(), 1.0, (1, 2)),
        (_triangle(), 0.0, (1,)),
        (_triangle(), 2.0, (1, 2)),
    )
    for scenario, time_min, courier_ids in cases:
        view = _view(scenario, time_min, courier_ids)
        dispatch = make_cp_sat_dispatcher(
            scenario, weights=weights, allow_pairs=allow_pairs
        )
        assignments = dispatch(view)
        priced = _priced(scenario, view, allow_pairs=allow_pairs, weights=weights)
        expected = exhaustive_cost(priced, view)
        assert dispatch.decisions[-1].objective == expected
        assert dispatch.decisions[-1].fallback is False
        assert dispatch.decisions[-1].status_name == 'OPTIMAL'
        assert assignment_cost(priced, view, assignments) == expected


def test_single_trips_match_hungarian_cost():
    rng = random.Random(7)
    shapes = ((1, 1), (2, 1), (3, 2), (4, 2), (4, 3))
    for n_orders, n_couriers in shapes:
        orders = tuple(
            Order(
                order_id=order_id,
                x_km=rng.uniform(-3.0, 3.0),
                y_km=rng.uniform(-3.0, 3.0),
                ready_min=0.0,
                deadline_min=rng.choice((0.0, 2.0, 30.0)),
            )
            for order_id in range(1, n_orders + 1)
        )
        scenario = make_scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=orders,
            courier_count=n_couriers,
            speed_km_per_min=1.0,
        )
        cp_dispatch = make_cp_sat_dispatcher(scenario, allow_pairs=False)
        hungarian_dispatch = make_hungarian_dispatcher(scenario)
        for time_min in (0.0, 1.0, 3.0):
            view = _view(scenario, time_min, tuple(range(1, n_couriers + 1)))
            priced = _priced(scenario, view, allow_pairs=False)
            cp_assignments = cp_dispatch(view)
            hungarian_assignments = hungarian_dispatch(view)
            cp_cost = assignment_cost(priced, view, cp_assignments)
            hungarian_cost = assignment_cost(priced, view, hungarian_assignments)
            assert cp_cost == hungarian_cost
            assert cp_dispatch.decisions[-1].objective == cp_cost
            assert all(len(assignment.order_ids) == 1 for assignment in cp_assignments)


def test_repeated_calls_keep_the_same_assignment():
    scenario = _nearby()
    view = _view(scenario, time_min=1.0, courier_ids=(1, 2))
    first = make_cp_sat_dispatcher(scenario)(view)
    second = make_cp_sat_dispatcher(scenario)(view)
    assert first == second


def test_simulation_delivers_every_order_and_can_batch():
    scenario = _nearby()
    dispatch = make_cp_sat_dispatcher(scenario)
    result = simulate(scenario, dispatch)

    assert {delivery.order_id for delivery in result.deliveries} == {1, 2}
    assert any(len(trip.stops) == 2 for trip in result.trips)
    assert dispatch.decisions
    assert all(decision.status_name == 'OPTIMAL' for decision in dispatch.decisions)
    assert all(not decision.fallback for decision in dispatch.decisions)

    singles = make_cp_sat_dispatcher(scenario, allow_pairs=False)
    single_result = simulate(scenario, singles)
    assert {delivery.order_id for delivery in single_result.deliveries} == {1, 2}
    assert all(len(trip.stops) == 1 for trip in single_result.trips)


def test_feasible_incumbent_is_kept(monkeypatch):
    # Keep a real solution but simulate a stop before the optimality proof.
    solve = cp_model.CpSolver.solve

    def stop_after_solution(self, model):
        assert solve(self, model) == cp_model.OPTIMAL
        return cp_model.FEASIBLE

    monkeypatch.setattr(cp_model.CpSolver, "solve", stop_after_solution)
    scenario = _nearby()
    dispatch = make_cp_sat_dispatcher(scenario)
    assignments = dispatch(_view(scenario, time_min=1.0, courier_ids=(1, 2)))

    assert len(assignments) == 1
    assert set(assignments[0].order_ids) == {1, 2}
    decision = dispatch.decisions[-1]
    assert decision.status_name == "FEASIBLE"
    assert decision.objective == 2400
    assert not decision.fallback


def test_time_limit_without_a_solution_uses_greedy(caplog):
    scenario = _nearby(courier_count=1)
    view = _view(scenario, time_min=1.0, courier_ids=(1,))
    dispatch = make_cp_sat_dispatcher(scenario, time_limit_sec=1e-6)

    with caplog.at_level(logging.WARNING, logger='courier_batching.cp_sat'):
        assignments = dispatch(view)

    decision = dispatch.decisions[-1]
    assert decision.status_name == 'UNKNOWN'
    assert decision.fallback is True
    assert decision.objective is None
    assert decision.candidate_count == 4
    assert assignments == greedy_dispatch(view)
    assert 'greedy dispatch' in caplog.text

    integrated = make_cp_sat_dispatcher(scenario, time_limit_sec=1e-6)
    result = simulate(scenario, integrated)
    greedy_result = simulate(scenario, greedy_dispatch)
    assert all(decision.fallback for decision in integrated.decisions)
    assert all(decision.status_name == 'UNKNOWN' for decision in integrated.decisions)
    assert [trip.stops for trip in result.trips] == [trip.stops for trip in greedy_result.trips]
    assert [trip.courier_id for trip in result.trips] == [
        trip.courier_id for trip in greedy_result.trips
    ]


def test_infeasible_status_is_not_replaced_by_greedy(monkeypatch):
    def infeasible(self, model, solution_callback=None):
        return cp_model.INFEASIBLE

    monkeypatch.setattr(cp_sat_module.cp_model.CpSolver, 'solve', infeasible)
    scenario = _nearby()
    dispatch = make_cp_sat_dispatcher(scenario)
    view = _view(scenario, time_min=1.0, courier_ids=(1, 2))

    with pytest.raises(RuntimeError, match='CP-SAT status INFEASIBLE'):
        dispatch(view)

    assert dispatch.decisions[-1].status_name == 'INFEASIBLE'
    assert dispatch.decisions[-1].fallback is False
    assert dispatch.decisions[-1].objective is None


def test_empty_view_skips_the_solver(monkeypatch):
    def explode(self, model, solution_callback=None):
        raise AssertionError('solver should not run')

    monkeypatch.setattr(cp_sat_module.cp_model.CpSolver, 'solve', explode)
    scenario = _nearby()
    dispatch = make_cp_sat_dispatcher(scenario)
    empty_orders = DispatchView(
        time_min=0.0, ready_orders=(), available_courier_ids=(1,)
    )
    empty_couriers = DispatchView(
        time_min=2.0, ready_orders=scenario.orders, available_courier_ids=()
    )

    assert dispatch(empty_orders) == ()
    assert dispatch(empty_couriers) == ()
    assert [decision.status_name for decision in dispatch.decisions] == ['SKIPPED', 'SKIPPED']
    assert all(decision.objective is None and not decision.fallback for decision in dispatch.decisions)


def test_factory_rejects_bad_arguments():
    scenario = _nearby()
    with pytest.raises(TypeError, match='scenario'):
        make_cp_sat_dispatcher(object())
    with pytest.raises(TypeError, match='CostWeights'):
        make_cp_sat_dispatcher(scenario, weights=object())
    with pytest.raises(TypeError, match='allow_pairs'):
        make_cp_sat_dispatcher(scenario, allow_pairs=1)
    with pytest.raises(TypeError, match='time_limit_sec'):
        make_cp_sat_dispatcher(scenario, time_limit_sec=True)
    with pytest.raises(ValueError, match='time_limit_sec'):
        make_cp_sat_dispatcher(scenario, time_limit_sec=0)
    with pytest.raises(ValueError, match='time_limit_sec'):
        make_cp_sat_dispatcher(scenario, time_limit_sec=float('nan'))

    stranger = Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=99.0)
    dispatch = make_cp_sat_dispatcher(scenario)
    view = DispatchView(time_min=0.0, ready_orders=(stranger,), available_courier_ids=(1,))
    with pytest.raises(ValueError, match='ready order does not belong to scenario'):
        dispatch(view)


def assignment_cost(priced, view, assignments) -> int:
    by_ids = {candidate.order_ids: candidate.cost for candidate in priced.candidates}
    covered = set()
    total = 0
    for assignment in assignments:
        total += by_ids[assignment.order_ids]
        covered.update(assignment.order_ids)
    for order, wait in zip(view.ready_orders, priced.waiting_costs, strict=True):
        if order.order_id not in covered:
            total += wait
    return total


def exhaustive_cost(priced, view) -> int:
    candidates = priced.candidates
    best = None
    limit = len(view.available_courier_ids)
    for size in range(limit + 1):
        for combo in itertools.combinations(range(len(candidates)), size):
            covered: list[int] = []
            cost = 0
            feasible = True
            for index in combo:
                order_ids = candidates[index].order_ids
                if any(order_id in covered for order_id in order_ids):
                    feasible = False
                    break
                covered.extend(order_ids)
                cost += candidates[index].cost
            if not feasible:
                continue
            covered_ids = set(covered)
            for order, wait in zip(view.ready_orders, priced.waiting_costs, strict=True):
                if order.order_id not in covered_ids:
                    cost += wait
            if best is None or cost < best:
                best = cost
    if best is None:
        raise AssertionError('exhaustive search produced no candidate')
    return best


def _nearby(courier_count=2):
    return make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=100.0),
            Order(order_id=2, x_km=1.2, y_km=0.0, ready_min=0.0, deadline_min=100.0),
        ),
        courier_count=courier_count,
        speed_km_per_min=1.0,
    )


def _triangle():
    return make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
            Order(order_id=2, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=4.0),
        ),
        courier_count=2,
        speed_km_per_min=1.0,
    )


def _view(scenario, time_min, courier_ids):
    return DispatchView(
        time_min=time_min,
        ready_orders=scenario.orders,
        available_courier_ids=courier_ids,
    )


def _priced(scenario, view, *, allow_pairs, weights=CostWeights()):
    return make_dispatch_costs(scenario, weights=weights)(view, allow_pairs=allow_pairs)
