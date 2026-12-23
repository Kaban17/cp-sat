"""Hand checks for pair routes and shared Hungarian costs."""

import sys

import pytest

import courier_batching.costs as costs_module
from courier_batching import (
    COST_SCALE,
    CostWeights,
    DispatchCosts,
    DispatchView,
    Order,
    make_dispatch_costs,
    make_hungarian_dispatcher,
    make_scenario,
)
from courier_batching.hungarian import CostWeights as HungarianCostWeights
from courier_batching.scenario import distance_matrix_km


def test_reversed_pair_changes_lateness():
    """Store, (3, 0), (0, 4) is a 3-4-5 triangle. Speed is 1 km per minute.

    Visiting order 1 first arrives at 3 and 8. Order 2 is then 4 minutes late.
    Visiting order 2 first arrives at 4 and 9, and neither order is late.
    """

    scenario = _triangle(speed_km_per_min=1.0)
    priced = _price(scenario, time_min=0.0)
    forward, reverse = _pair_candidates(priced, (1, 2), (2, 1))

    assert forward.arrivals_min == (3.0, 8.0)
    assert forward.lateness_min == (0, 4.0)
    assert forward.cost == 52 * COST_SCALE
    assert reverse.arrivals_min == (4.0, 9.0)
    assert reverse.lateness_min == (0, 0)
    assert reverse.cost == 12 * COST_SCALE
    assert forward.lateness_min != reverse.lateness_min


def test_both_pair_sequences_include_the_return_leg():
    """Both visit orders travel 3 + 5 + 4 km, including the trip back to the store.

    A faster courier keeps that distance and only changes the arrival times.
    """

    scenario = _triangle(speed_km_per_min=1.0)
    forward, reverse = _pair_candidates(_price(scenario, time_min=0.0), (1, 2), (2, 1))
    assert forward.distance_km == reverse.distance_km == 12.0

    faster = _triangle(speed_km_per_min=2.0)
    fast_forward, fast_reverse = _pair_candidates(_price(faster, time_min=0.0), (1, 2), (2, 1))
    assert fast_forward.distance_km == fast_reverse.distance_km == 12.0
    assert fast_forward.arrivals_min == (1.5, 4.0)
    assert fast_reverse.arrivals_min == (2.0, 4.5)


def test_hungarian_uses_shared_single_and_waiting_costs(monkeypatch):
    """At minute 1 the 3 km order costs 6 and the 4 km order costs 18, scaled.

    Waiting one more minute costs 7 and 31 in the same units. The Hungarian
    rows are those values followed by idle zeros.
    """

    scenario = _triangle(speed_km_per_min=1.0)
    view = _view(scenario, time_min=1.0, courier_ids=(1, 2))
    priced = make_dispatch_costs(scenario)(view, allow_pairs=False)
    assert [candidate.order_ids for candidate in priced.candidates] == [(1,), (2,)]
    assert [candidate.cost for candidate in priced.candidates] == [6000, 18000]
    assert priced.waiting_costs == (7000, 31000)

    seen = {}
    hungarian_module = sys.modules['courier_batching.hungarian']
    original = hungarian_module.hungarian

    def capture(matrix):
        seen['matrix'] = [row[:] for row in matrix]
        return original(matrix)

    monkeypatch.setattr(hungarian_module, 'hungarian', capture)
    make_hungarian_dispatcher(scenario)(view)

    assert seen['matrix'] == [
        [6000, 18000, 0, 0],
        [6000, 18000, 0, 0],
        [7000, 31000, 0, 0],
        [7000, 31000, 0, 0],
    ]


def test_pairs_can_be_disabled_and_cover_every_ready_sequence():
    orders = (
        Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
        Order(order_id=2, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
        Order(order_id=3, x_km=0.0, y_km=3.0, ready_min=0.0, deadline_min=10.0),
    )
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=orders,
        courier_count=1,
        speed_km_per_min=1.0,
    )
    view = DispatchView(time_min=0.0, ready_orders=scenario.orders, available_courier_ids=(1,))
    price = make_dispatch_costs(scenario)

    assert [candidate.order_ids for candidate in price(view).candidates] == [
        (1,),
        (2,),
        (3,),
        (1, 2),
        (2, 1),
        (1, 3),
        (3, 1),
        (2, 3),
        (3, 2),
    ]
    assert [candidate.order_ids for candidate in price(view, allow_pairs=False).candidates] == [
        (1,),
        (2,),
        (3,),
    ]


def test_waiting_cost_increases_with_age_and_deadline_proximity():
    """A 2 km order has a 4 km round trip. Far deadline 100, near deadline 2."""

    far = Order(order_id=1, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=100.0)
    near = Order(order_id=2, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=2.0)
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(far, near),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    price = make_dispatch_costs(scenario)

    def waits(time_min):
        view = DispatchView(
            time_min=time_min,
            ready_orders=scenario.orders,
            available_courier_ids=(1,),
        )
        return price(view, allow_pairs=False).waiting_costs

    assert waits(0.0) == (0, 11000)
    assert waits(0.25) == (1250, 15000)
    assert waits(1.0) == (5000, 27000)
    assert waits(2.0) == (6000, 39000)


def test_distance_matrix_is_built_once_per_scenario(monkeypatch):
    scenario = _triangle(speed_km_per_min=1.0)
    calls = {'count': 0}
    original = distance_matrix_km

    def wrapped(bound):
        calls['count'] += 1
        return original(bound)

    monkeypatch.setattr(costs_module, 'distance_matrix_km', wrapped)
    price = make_dispatch_costs(scenario)
    price(_view(scenario, time_min=0.0))
    price(_view(scenario, time_min=3.0), allow_pairs=False)
    assert calls['count'] == 1


def test_cost_weights_api_and_ready_order_checks():
    assert HungarianCostWeights is CostWeights
    with pytest.raises(ValueError):
        CostWeights(waiting_age=0, deadline_pressure=0)

    scenario = _triangle(speed_km_per_min=1.0)
    stranger = Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=99.0)
    view = DispatchView(time_min=0.0, ready_orders=(stranger,), available_courier_ids=(1,))
    with pytest.raises(ValueError, match='ready order does not belong to scenario'):
        make_dispatch_costs(scenario)(view)
    with pytest.raises(ValueError, match='ready order does not belong to scenario'):
        make_hungarian_dispatcher(scenario)(view)

    empty = DispatchView(time_min=0.0, ready_orders=(), available_courier_ids=(1,))
    assert make_dispatch_costs(scenario)(empty) == DispatchCosts(candidates=(), waiting_costs=())


def test_candidates_follow_the_ready_queue_not_scenario_order():
    far = Order(order_id=1, x_km=10.0, y_km=0.0, ready_min=0.0, deadline_min=100.0)
    near = Order(order_id=2, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=100.0)
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(far, near),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    by_id = {order.order_id: order for order in scenario.orders}
    view = DispatchView(
        time_min=0.0,
        ready_orders=(by_id[2], by_id[1]),
        available_courier_ids=(1,),
    )
    priced = make_dispatch_costs(scenario)(view, allow_pairs=False)
    assert [candidate.order_ids for candidate in priced.candidates] == [(2,), (1,)]
    assert [candidate.distance_km for candidate in priced.candidates] == [2.0, 20.0]
    assert all(type(candidate.cost) is int for candidate in priced.candidates)


def _triangle(speed_km_per_min: float):
    return make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
            Order(order_id=2, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=4.0),
        ),
        courier_count=2,
        speed_km_per_min=speed_km_per_min,
    )


def _view(scenario, time_min, courier_ids=(1,)):
    return DispatchView(
        time_min=time_min,
        ready_orders=scenario.orders,
        available_courier_ids=courier_ids,
    )


def _price(scenario, time_min):
    return make_dispatch_costs(scenario)(_view(scenario, time_min))


def _pair_candidates(priced, first_ids, second_ids):
    by_ids = {candidate.order_ids: candidate for candidate in priced.candidates}
    return by_ids[first_ids], by_ids[second_ids]
