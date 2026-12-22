"""Check the minute loop, trip times and assignment rules."""

import math

import pytest

from courier_batching import (
    Assignment,
    DispatchView,
    Order,
    SimulationError,
    Stop,
    Trip,
    make_scenario,
    simulate,
    travel_time_matrix_min,
)


def test_one_and_two_stop_trips_use_matrix_times_and_stop_order():
    """A 3-4-5 km triangle at 0.5 km/min takes 6, 8 and 10 minutes per leg."""
    scenario = _triangle()
    matrix = travel_time_matrix_min(scenario)

    forward = simulate(scenario, lambda view: _pair(view, (1, 2)))
    reverse = simulate(scenario, lambda view: _pair(view, (2, 1)))

    assert matrix[0, 1] == 6.0
    assert matrix[0, 2] == 8.0
    assert matrix[1, 2] == 10.0
    assert forward.trips == (
        _trip(courier_id=1, depart_min=0.0, arrivals=((1, 6.0), (2, 16.0)), return_min=24.0),
    )
    assert reverse.trips == (
        _trip(courier_id=1, depart_min=0.0, arrivals=((2, 8.0), (1, 18.0)), return_min=24.0),
    )


def test_unsorted_ids_use_location_rows_not_id_order():
    """Travel follows scenario order when a later row has the smaller id."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=50, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),
            Order(order_id=-4, x_km=10.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    def dispatcher(view: DispatchView):
        order_id = view.ready_orders[0].order_id
        return (Assignment(courier_id=1, order_ids=(order_id,)),)

    result = simulate(scenario, dispatcher)

    assert _ids_in(result)[0] == -4
    assert result.trips[0].stops[0].arrival_min == 10.0
    assert result.trips[0].return_min == 20.0


def test_exact_tick_boundaries_release_orders_and_couriers_together():
    """A ready time or return time counts at that minute and not the minute before."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),
            Order(order_id=5, x_km=1.0, y_km=0.0, ready_min=1.25, deadline_min=20.0),
            Order(order_id=6, x_km=1.0, y_km=0.0, ready_min=2.0, deadline_min=20.0),
            Order(order_id=7, x_km=1.0, y_km=0.0, ready_min=4.0, deadline_min=20.0),
        ),
        courier_count=2,
        speed_km_per_min=1.0,
    )
    views: list[DispatchView] = []

    def dispatcher(view: DispatchView):
        views.append(view)
        if view.time_min == 0.0:
            return (Assignment(courier_id=2, order_ids=(1,)),)
        if view.time_min < 4.0:
            return ()
        return (
            Assignment(courier_id=1, order_ids=(5, 6)),
            Assignment(courier_id=2, order_ids=(7,)),
        )

    result = simulate(scenario, dispatcher)

    assert [(view.time_min, _ids(view), view.available_courier_ids) for view in views] == [
        (0.0, (1,), (1, 2)),
        (2.0, (5, 6), (1,)),
        (3.0, (5, 6), (1,)),
        (4.0, (5, 6, 7), (1, 2)),
    ]
    assert result.trips[0] == _trip(
        courier_id=2, depart_min=0.0, arrivals=((1, 2.0),), return_min=4.0
    )
    assert result.trips[1].depart_min == 4.0
    assert tuple(stop.order_id for stop in result.trips[1].stops) == (5, 6)
    assert result.trips[2].depart_min == 4.0
    assert result.trips[2].stops[0].order_id == 7


def test_fractional_return_keeps_the_courier_busy_until_the_next_tick():
    """A return between minutes becomes free on the following integer minute."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=30.0),
            Order(order_id=2, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    one_way = math.hypot(1.0, 1.0)
    views: list[DispatchView] = []

    def dispatcher(view: DispatchView):
        views.append(view)
        order_id = view.ready_orders[0].order_id
        return (Assignment(courier_id=1, order_ids=(order_id,)),)

    result = simulate(scenario, dispatcher)

    assert [view.time_min for view in views] == [0.0, 3.0]
    assert views[1].available_courier_ids == (1,)
    assert result.trips[0].stops[0].arrival_min == one_way
    assert result.trips[0].return_min == 2.0 * one_way
    assert result.trips[0].return_min != math.floor(result.trips[0].return_min)
    assert result.trips[1].depart_min == 3.0
    assert result.trips[1].stops[0].arrival_min == 3.0 + 3.0
    assert result.trips[1].return_min == 3.0 + 6.0


def test_ready_queue_orders_by_ready_time_then_id():
    """Unsorted input is queued by ready time, with order id only as a tie-break."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=10, x_km=1.0, y_km=0.0, ready_min=5.0, deadline_min=20.0),
            Order(order_id=-2, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),
            Order(order_id=4, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),
            Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=1.0, deadline_min=20.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    seen: list[tuple[int, ...]] = []

    def dispatcher(view: DispatchView):
        seen.append(_ids(view))
        if view.time_min < 5.0:
            return ()
        if 10 in _ids(view):
            return (Assignment(courier_id=1, order_ids=(-2, 10)),)
        return (Assignment(courier_id=1, order_ids=(4, 1)),)

    result = simulate(scenario, dispatcher)

    assert seen[0] == (-2, 4)
    assert seen[1] == (-2, 4, 1)
    assert seen[5] == (-2, 4, 1, 10)
    assert result.trips[0].depart_min == 5.0
    assert tuple(stop.order_id for stop in result.trips[0].stops) == (-2, 10)
    assert tuple(stop.order_id for stop in result.trips[1].stops) == (4, 1)


def test_deliberate_wait_shifts_fractional_departure():
    """Waiting one minute delays both legs and the return by that minute."""
    scenario = _triangle()

    def dispatcher(view: DispatchView):
        if view.time_min == 0.0:
            return ()
        return (Assignment(courier_id=1, order_ids=(1, 2)),)

    result = simulate(scenario, dispatcher)

    trip = result.trips[0]
    assert trip.depart_min == 1.0
    assert trip.stops[0].arrival_min == 7.0
    assert trip.stops[1].arrival_min == 17.0
    assert trip.return_min == 25.0


def test_same_tick_uses_named_couriers_and_zero_travel_waits_a_minute():
    """Two couriers can leave together. A zero-length trip is free on the next tick."""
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
    views: list[DispatchView] = []

    def dispatcher(view: DispatchView):
        views.append(view)
        if view.time_min == 0.0:
            return (
                Assignment(courier_id=2, order_ids=(8,)),
                Assignment(courier_id=1, order_ids=(2,)),
            )
        return (Assignment(courier_id=2, order_ids=(9,)),)

    result = simulate(scenario, dispatcher)

    assert views[0].available_courier_ids == (1, 2)
    assert views[1].time_min == 1.0
    assert views[1].available_courier_ids == (2,)
    assert _ids(views[1]) == (9,)
    assert result.trips[0].courier_id == 2
    assert result.trips[0].stops[0].arrival_min == 0.0
    assert result.trips[0].return_min == 0.0
    assert result.trips[1].courier_id == 1
    assert result.trips[1].stops[0].arrival_min == 3.0
    assert result.trips[1].return_min == 6.0
    assert result.trips[2].depart_min == 1.0
    assert result.trips[2].courier_id == 2
    assert result.end_min == 6.0


def test_rejects_invalid_assignments_before_any_trip_is_committed():
    """A bad decision raises and does not leave a completed result."""
    scenario = _triangle(courier_count=2)
    calls = {"count": 0}

    def dispatcher(view: DispatchView):
        calls["count"] += 1
        if calls["count"] == 1:
            return (
                Assignment(courier_id=1, order_ids=(1,)),
                Assignment(courier_id=2, order_ids=(1,)),
            )
        raise AssertionError("invalid decision must not be followed by another tick")

    with pytest.raises(ValueError, match="order 1 is assigned more than once"):
        simulate(scenario, dispatcher)

    with pytest.raises(ValueError, match="not available"):
        simulate(scenario, lambda view: (Assignment(courier_id=9, order_ids=(1,)),))
    with pytest.raises(ValueError, match="not in the ready queue"):
        simulate(
            scenario,
            lambda view: (Assignment(courier_id=1, order_ids=(1, 99)),),
        )
    with pytest.raises(ValueError, match="one or two"):
        Assignment(courier_id=1, order_ids=(1, 2, 3))
    with pytest.raises(ValueError, match="repeat"):
        Assignment(courier_id=1, order_ids=(1, 1))
    with pytest.raises(TypeError):
        Assignment(courier_id=True, order_ids=(1,))
    with pytest.raises(TypeError, match="sequence of Assignment"):
        simulate(scenario, lambda view: Assignment(courier_id=1, order_ids=(1,)))
    with pytest.raises(TypeError, match="sequence of Assignment"):
        simulate(scenario, lambda view: [(1, (1,))])
    with pytest.raises(ValueError, match="courier 1 is assigned more than once"):
        simulate(
            scenario,
            lambda view: (
                Assignment(courier_id=1, order_ids=(1,)),
                Assignment(courier_id=1, order_ids=(2,)),
            ),
        )
    with pytest.raises(ValueError, match="one or two"):
        Assignment(courier_id=1, order_ids=())


def test_courier_on_a_trip_cannot_be_assigned_again():
    """A courier who has not returned is absent, and naming that courier fails."""
    scenario = _triangle(courier_count=2)
    phase = {"tick": 0}

    def dispatcher(view: DispatchView):
        phase["tick"] += 1
        if phase["tick"] == 1:
            assert view.available_courier_ids == (1, 2)
            return (Assignment(courier_id=1, order_ids=(1,)),)
        assert view.time_min == 1.0
        assert view.available_courier_ids == (2,)
        return (Assignment(courier_id=1, order_ids=(2,)),)

    with pytest.raises(ValueError, match="courier 1 is not available"):
        simulate(scenario, dispatcher)


def test_order_ready_after_the_tick_cannot_be_taken_early():
    """An order still in the future is rejected even if the dispatcher names it."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),
            Order(order_id=2, x_km=1.0, y_km=0.0, ready_min=2.0, deadline_min=10.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    with pytest.raises(ValueError, match="order 2 is not in the ready queue"):
        simulate(scenario, lambda view: (Assignment(courier_id=1, order_ids=(2,)),))


def test_no_couriers_and_a_waiting_dispatcher_cannot_run_forever():
    """Fail immediately with no couriers, and stop a dispatcher that only waits."""
    order = Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=5.0)
    idle = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(order,),
        courier_count=0,
        speed_km_per_min=1.0,
    )
    waited: list[float] = []

    def always_wait(view: DispatchView):
        waited.append(view.time_min)
        return ()

    with pytest.raises(SimulationError, match="no couriers"):
        simulate(idle, always_wait)
    assert waited == []

    with pytest.raises(SimulationError, match="still unassigned"):
        simulate(_triangle(), always_wait, max_time_min=2)
    assert waited == [0.0, 1.0, 2.0]


def test_default_limit_stops_a_dispatcher_that_always_waits():
    """The built-in time limit ends a wait-only run without an explicit cap."""
    calls: list[float] = []

    def always_wait(view: DispatchView):
        calls.append(view.time_min)
        return ()

    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=4, x_km=0.0, y_km=0.0, ready_min=0.0, deadline_min=1.0),),
        courier_count=2,
        speed_km_per_min=1.0,
    )

    with pytest.raises(SimulationError):
        simulate(scenario, always_wait)

    assert calls == [0.0, 1.0, 2.0]


def test_order_already_waiting_before_start_is_available_at_zero():
    scenario = make_scenario(
        darkstore_x_km=0,
        darkstore_y_km=0,
        orders=(Order(order_id=1, x_km=1, y_km=0, ready_min=-10, deadline_min=10),),
        courier_count=1,
        speed_km_per_min=1,
    )

    result = simulate(scenario, lambda view: [Assignment(courier_id=1, order_ids=(1,))])

    assert result.trips[0].depart_min == 0
    assert result.end_min == 2


def test_future_order_is_first_offered_on_its_ready_tick():
    """Skip empty minutes and offer an order that becomes ready on an exact tick."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=11, x_km=2.5, y_km=0.0, ready_min=40.0, deadline_min=80.0),
        ),
        courier_count=1,
        speed_km_per_min=0.5,
    )
    views: list[DispatchView] = []

    def dispatcher(view: DispatchView):
        views.append(view)
        return (Assignment(courier_id=1, order_ids=(11,)),)

    result = simulate(scenario, dispatcher, max_time_min=40)

    assert [view.time_min for view in views] == [40.0]
    assert result.trips[0].depart_min == 40.0
    assert result.trips[0].stops[0].arrival_min == 45.0
    assert result.trips[0].return_min == 50.0


def test_order_ready_just_after_a_tick_is_offered_on_the_next_minute():
    """An order ready at 40.1 minutes is absent at minute 40 and present at 41."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=11, x_km=0.0, y_km=0.0, ready_min=40.1, deadline_min=80.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )
    views: list[DispatchView] = []

    def dispatcher(view: DispatchView):
        views.append(view)
        return (Assignment(courier_id=1, order_ids=(11,)),)

    result = simulate(scenario, dispatcher)

    assert [view.time_min for view in views] == [41.0]
    assert result.trips[0].depart_min == 41.0
    assert result.trips[0].stops[0].arrival_min == 41.0
    assert result.trips[0].return_min == 41.0


def test_empty_scenario_finishes_without_calling_the_dispatcher():
    """No orders means no trips, including when the scenario also has no couriers."""
    called = {"count": 0}

    def dispatcher(view: DispatchView):
        called["count"] += 1
        return ()

    empty = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(),
        courier_count=0,
        speed_km_per_min=0.5,
    )

    result = simulate(empty, dispatcher)
    assert result.trips == ()
    assert result.end_min == 0.0
    assert called["count"] == 0


def test_each_order_is_delivered_once_and_only_after_it_is_ready():
    """Assign every ready order at most once and keep departures on legal ticks."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=3, x_km=1.0, y_km=0.0, ready_min=2.0, deadline_min=9.0),
            Order(order_id=1, x_km=0.0, y_km=1.0, ready_min=0.2, deadline_min=9.0),
            Order(order_id=2, x_km=1.0, y_km=1.0, ready_min=0.2, deadline_min=4.0),
        ),
        courier_count=2,
        speed_km_per_min=1.0,
    )

    def dispatcher(view: DispatchView):
        return tuple(
            Assignment(courier_id=courier_id, order_ids=(order.order_id,))
            for courier_id, order in zip(view.available_courier_ids, view.ready_orders, strict=True)
        )

    result = simulate(scenario, dispatcher)

    delivered = [stop.order_id for trip in result.trips for stop in trip.stops]
    assert sorted(delivered) == [1, 2, 3]
    assert len(delivered) == len(set(delivered))
    depart_by_order = {
        stop.order_id: trip.depart_min for trip in result.trips for stop in trip.stops
    }
    ready_min = {order.order_id: order.ready_min for order in scenario.orders}
    assert depart_by_order[1] == 1.0
    assert depart_by_order[2] == 1.0
    assert depart_by_order[3] == 3.0
    for order_id, depart_min in depart_by_order.items():
        assert depart_min >= ready_min[order_id]
        assert depart_min == math.floor(depart_min)
    for trip in result.trips:
        assert trip.depart_min <= trip.stops[0].arrival_min <= trip.return_min
        assert 1 <= len(trip.stops) <= 2


def _triangle(courier_count: int = 1):
    return make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=40.0),
            Order(order_id=2, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=40.0),
        ),
        courier_count=courier_count,
        speed_km_per_min=0.5,
    )


def _pair(view: DispatchView, order_ids: tuple[int, int]):
    del view
    return (Assignment(courier_id=1, order_ids=order_ids),)


def _ids(view: DispatchView) -> tuple[int, ...]:
    return tuple(order.order_id for order in view.ready_orders)


def _ids_in(result) -> tuple[int, ...]:
    return tuple(stop.order_id for trip in result.trips for stop in trip.stops)


def _trip(
    *,
    courier_id: int,
    depart_min: float,
    arrivals: tuple[tuple[int, float], ...],
    return_min: float,
) -> Trip:
    return Trip(
        courier_id=courier_id,
        depart_min=depart_min,
        stops=tuple(
            Stop(order_id=order_id, arrival_min=arrival_min) for order_id, arrival_min in arrivals
        ),
        return_min=return_min,
    )


def test_metrics_include_waits_returns_and_exact_deadlines(monkeypatch):
    clock = iter((0.0, 0.1, 1.0, 1.3))
    monkeypatch.setattr("courier_batching.simulation.time.monotonic", lambda: next(clock))
    scenario = make_scenario(
        darkstore_x_km=0, darkstore_y_km=0,
        orders=(
            Order(order_id=1, x_km=3, y_km=0, ready_min=0, deadline_min=7),
            Order(order_id=2, x_km=0, y_km=4, ready_min=0, deadline_min=16),
        ), courier_count=1, speed_km_per_min=0.5,
    )
    result = simulate(scenario, lambda view: () if view.time_min == 0 else _pair(view, (1, 2)))
    assert [(d.ready_min, d.deadline_min, d.delivery_min) for d in result.deliveries] == [
        (0, 7, 7), (0, 16, 17),
    ]
    assert result.late_delivery_rate == 0.5
    assert result.mean_ready_to_delivery_min == 12
    assert result.trip_distances_km == (12,)
    assert result.km_per_delivered_order == 6
    assert [t.time_min for t in result.decision_timings] == [0, 1]
    assert result.mean_computation_sec == pytest.approx(0.2)


def test_empty_metrics_are_zero():
    scenario = make_scenario(darkstore_x_km=0, darkstore_y_km=0, orders=(),
                             courier_count=0, speed_km_per_min=1)
    result = simulate(scenario, lambda view: ())
    assert result.deliveries == result.decision_timings == result.trip_distances_km == ()
    assert result.late_delivery_rate == result.mean_ready_to_delivery_min == 0
    assert result.km_per_delivered_order == result.mean_computation_sec == 0
