"""Tests for earliest-deadline-first dispatch."""

from courier_batching import Assignment, DispatchView, Order, greedy_dispatch, make_scenario, simulate


def order(order_id, ready, deadline):
    return Order(order_id=order_id, x_km=1, y_km=0, ready_min=ready, deadline_min=deadline)


def test_priority_ties_and_courier_order():
    view = DispatchView(time_min=3, ready_orders=(
        order(9, 1, 10), order(4, 0, 10), order(2, 0, 10), order(1, 0, 20),
    ), available_courier_ids=(7, 3, 5, 1, 8))
    assert greedy_dispatch(view) == (
        Assignment(courier_id=7, order_ids=(2,)),
        Assignment(courier_id=3, order_ids=(4,)),
        Assignment(courier_id=5, order_ids=(9,)),
        Assignment(courier_id=1, order_ids=(1,)),
    )
    assert greedy_dispatch(DispatchView(time_min=0, ready_orders=view.ready_orders,
                                        available_courier_ids=())) == ()
    assert greedy_dispatch(DispatchView(time_min=0, ready_orders=(),
                                        available_courier_ids=(1,))) == ()


def test_simulate_waits_for_courier_before_lowest_priority_order():
    scenario = make_scenario(darkstore_x_km=0, darkstore_y_km=0,
        orders=(order(1, 0, 30), order(2, 0, 10), order(3, 0, 20)),
        courier_count=2, speed_km_per_min=1)
    trips = simulate(scenario, greedy_dispatch).trips
    assert [(trip.courier_id, trip.stops[0].order_id, trip.depart_min) for trip in trips] == [
        (1, 2, 0), (2, 3, 0), (1, 1, 2),
    ]
