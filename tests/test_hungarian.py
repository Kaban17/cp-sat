import itertools
import random

import pytest

from courier_batching import (CostWeights, DispatchView, Order, hungarian,
                               make_hungarian_dispatcher, make_scenario, simulate)


def test_hungarian_matches_exhaustive():
    rng = random.Random(42)
    for size in range(6):
        for _ in range(30):
            matrix = [[rng.randrange(-20, 21) for _ in range(size)] for _ in range(size)]
            result = hungarian(matrix)
            assert sorted(result) == list(range(size))
            cost = sum(matrix[i][j] for i, j in enumerate(result))
            assert cost == min((sum(matrix[i][j] for i, j in enumerate(p))
                                for p in itertools.permutations(range(size))), default=0)


def test_wait_idle_and_overdue():
    order = Order(order_id=1, x_km=2, y_km=0, ready_min=0, deadline_min=100)
    scenario = make_scenario(darkstore_x_km=0, darkstore_y_km=0, orders=[order],
                             courier_count=2, speed_km_per_min=1)
    dispatch = make_hungarian_dispatcher(scenario)
    assert dispatch(DispatchView(time_min=0, ready_orders=(order,), available_courier_ids=(1, 2))) == ()
    assert dispatch(DispatchView(time_min=0, ready_orders=(order,), available_courier_ids=())) == ()
    result = dispatch(DispatchView(time_min=101, ready_orders=(order,), available_courier_ids=(1, 2)))
    assert len(result) == 1 and result[0].order_ids == (1,)
    assert len(simulate(scenario, dispatch).deliveries) == 1
    with pytest.raises(ValueError):
        CostWeights(waiting_age=0, deadline_pressure=0)


def test_queue_and_default_limit():
    orders = [Order(order_id=i, x_km=i, y_km=0, ready_min=0, deadline_min=0)
              for i in range(1, 5)]
    scenario = make_scenario(darkstore_x_km=0, darkstore_y_km=0, orders=orders,
                             courier_count=1, speed_km_per_min=1)
    result = simulate(scenario, make_hungarian_dispatcher(scenario))
    assert {d.order_id for d in result.deliveries} == {1, 2, 3, 4}
    assert all(len(trip.stops) == 1 for trip in result.trips)


def test_waiting_cost_includes_lateness_at_next_departure():
    scenario = make_scenario(
        darkstore_x_km=0,
        darkstore_y_km=0,
        orders=(
            Order(order_id=1, x_km=2, y_km=0, ready_min=0, deadline_min=2),
        ),
        courier_count=1,
        speed_km_per_min=1,
    )

    result = simulate(scenario, make_hungarian_dispatcher(scenario))

    assert result.trips[0].depart_min == 0
    assert result.deliveries[0].delivery_min == 2
    assert result.late_delivery_rate == 0
