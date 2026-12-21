"""Check scenario geometry, travel times and reproducible order streams."""

import math

import numpy as np
import pytest

from courier_batching import (
    Order,
    StreamSpec,
    distance_matrix_km,
    generate_scenario,
    make_scenario,
    travel_time_matrix_min,
)


def test_right_triangle_has_hand_checked_km_and_minutes():
    """At 0.5 km/min, the sides of a 3-4-5 km triangle take 6, 8 and 10 minutes."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3, y_km=0, ready_min=0, deadline_min=30),
            Order(order_id=2, x_km=0, y_km=4, ready_min=5, deadline_min=40),
        ),
        courier_count=2,
        speed_km_per_min=0.5,
    )

    distance_km = distance_matrix_km(scenario)
    time_min = travel_time_matrix_min(scenario)

    assert distance_km.shape == (3, 3)
    assert distance_km.dtype == np.float64
    assert time_min.dtype == np.float64
    assert np.array_equal(
        distance_km,
        np.array(
            [
                [0.0, 3.0, 4.0],
                [3.0, 0.0, 5.0],
                [4.0, 5.0, 0.0],
            ]
        ),
    )
    assert np.array_equal(time_min, distance_km / 0.5)
    assert time_min[0, 1] == 6.0
    assert time_min[0, 2] == 8.0
    assert time_min[1, 2] == 10.0
    assert scenario.stream is None


def test_matrix_keeps_manual_order_and_offset_darkstore():
    """Matrix rows follow input order even when order IDs are unsorted."""
    scenario = make_scenario(
        darkstore_x_km=10.0,
        darkstore_y_km=20.0,
        orders=(
            Order(order_id=7, x_km=10.0, y_km=23.0, ready_min=0.0, deadline_min=1.0),
            Order(order_id=2, x_km=14.0, y_km=20.0, ready_min=0.0, deadline_min=1.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    distance_km = distance_matrix_km(scenario)

    assert distance_km[0, 1] == 3.0
    assert distance_km[0, 2] == 4.0
    assert distance_km[1, 2] == 5.0
    assert np.array_equal(distance_km, distance_km.T)
    assert np.all(np.diag(distance_km) == 0.0)


def test_travel_time_keeps_fractional_minutes():
    """Travel time retains fractional minutes after dividing distance by speed."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(
                order_id=1,
                x_km=1.0,
                y_km=1.0,
                ready_min=1.5,
                deadline_min=10.25,
            ),
        ),
        courier_count=1,
        speed_km_per_min=0.3,
    )

    distance_km = math.hypot(1.0, 1.0)
    time_min = travel_time_matrix_min(scenario)

    assert distance_matrix_km(scenario)[0, 1] == distance_km
    assert time_min[0, 1] == distance_km / 0.3
    assert time_min[0, 1] != math.floor(time_min[0, 1])
    assert scenario.orders[0].ready_min == 1.5
    assert scenario.orders[0].deadline_min == 10.25


def test_returned_matrix_is_a_copy():
    """Mutating a returned matrix leaves subsequent calculations intact."""
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=1.0),),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    distance_km = distance_matrix_km(scenario)
    distance_km[0, 1] = 999.0

    assert distance_matrix_km(scenario)[0, 1] == 3.0


def test_seed_reproduces_frozen_stream_and_a_second_call():
    """The same seed and parameters reproduce every value in the reference stream."""
    spec = StreamSpec(
        intensity_per_hour=60.0,
        horizon_min=5.0,
        seed=7,
        area_half_side_km=1.0,
        deadline_slack_min=15.0,
        courier_count=3,
        speed_km_per_min=0.4,
    )
    expected = (
        (1, 0.794427601939151, 0.551371380490387, 0.7075292557919215, 15.707529255791922),
        (2, -0.39966743017754913, 0.7471068907925238, 1.6026391193870844, 16.602639119387085),
        (3, 0.6424568367655326, 0.5941388575040925, 1.6123927460358352, 16.612392746035834),
        (4, -0.39393514636137295, -0.44314877579845335, 1.9129267585906895, 16.91292675859069),
        (5, -0.10984738823470686, 0.009096517915906599, 2.8126969135418896, 17.812696913541888),
        (6, 0.9910005668687853, 0.5853238384275061, 3.0347681759243974, 18.0347681759244),
    )

    first = generate_scenario(spec)
    second = generate_scenario(spec)

    assert first == second
    assert first.stream == spec
    assert _rows(first) == expected
    assert np.array_equal(distance_matrix_km(first), distance_matrix_km(second))
    assert np.array_equal(travel_time_matrix_min(first), travel_time_matrix_min(second))


def test_another_seed_changes_the_stream():
    """Changing only the seed produces a different stream."""
    common = dict(
        intensity_per_hour=60.0,
        horizon_min=5.0,
        area_half_side_km=1.0,
        deadline_slack_min=15.0,
        courier_count=3,
        speed_km_per_min=0.4,
    )

    seeded = generate_scenario(StreamSpec(seed=7, **common))
    other = generate_scenario(StreamSpec(seed=8, **common))

    assert _rows(other)[0] == (
        1,
        0.9745536866758511,
        -0.36257832302896653,
        0.5380124255411626,
        15.538012425541163,
    )
    assert _rows(seeded) != _rows(other)


def test_slack_draw_and_darkstore_offset_are_in_the_stream():
    """Sample deadline slack within bounds and center addresses on the dark store."""
    spec = StreamSpec(
        intensity_per_hour=120.0,
        horizon_min=30.0,
        seed=3,
        area_half_side_km=2.5,
        deadline_slack_min=10.0,
        deadline_slack_max_min=25.0,
        darkstore_x_km=5.0,
        darkstore_y_km=-2.0,
        courier_count=4,
        speed_km_per_min=0.25,
    )

    scenario = generate_scenario(spec)

    assert scenario.darkstore_x_km == 5.0
    assert scenario.darkstore_y_km == -2.0
    assert _rows(scenario)[:3] == (
        (1, 3.6840525329804983, -0.49362767396801555, 0.05500740633901992, 18.787437947304536),
        (2, 4.665634701182369, -2.10474350929583, 0.22675431592318113, 12.62283803547936),
        (3, 3.068360099607017, -2.54385904752169, 0.7272350994025243, 18.47833783872298),
    )
    for order in scenario.orders:
        assert 5.0 - 2.5 <= order.x_km < 5.0 + 2.5
        assert -2.0 - 2.5 <= order.y_km < -2.0 + 2.5
        assert 10.0 <= order.deadline_min - order.ready_min <= 25.0
        assert 0.0 <= order.ready_min < 30.0


def test_arrival_at_horizon_is_excluded():
    """Exclude orders that become ready exactly at the horizon."""
    common = dict(
        intensity_per_hour=90.0,
        seed=11,
        area_half_side_km=1.0,
        deadline_slack_min=20.0,
        courier_count=1,
        speed_km_per_min=1.0,
    )
    first_ready_min = 0.15306162087829356
    second_ready_min = 0.18359298077951314

    empty = generate_scenario(StreamSpec(horizon_min=first_ready_min, **common))
    one = generate_scenario(StreamSpec(horizon_min=second_ready_min, **common))

    assert empty.orders == ()
    assert distance_matrix_km(empty).shape == (1, 1)
    assert _rows(one) == (
        (
            1,
            -0.0014442751197700776,
            0.20299671524671492,
            first_ready_min,
            20.153061620878294,
        ),
    )


def test_zero_intensity_or_horizon_yields_no_orders():
    """Zero intensity or duration leaves only the dark store."""
    base = dict(
        seed=7,
        area_half_side_km=1.0,
        deadline_slack_min=15.0,
        courier_count=2,
        speed_km_per_min=0.5,
    )

    idle = generate_scenario(StreamSpec(intensity_per_hour=0.0, horizon_min=60.0, **base))
    closed = generate_scenario(StreamSpec(intensity_per_hour=60.0, horizon_min=0.0, **base))

    assert idle.orders == ()
    assert closed.orders == ()
    assert np.array_equal(distance_matrix_km(idle), np.zeros((1, 1)))
    assert np.array_equal(travel_time_matrix_min(closed), np.zeros((1, 1)))


def test_zero_area_puts_every_address_on_the_darkstore():
    """With zero area, every address coincides with the dark store."""
    scenario = generate_scenario(
        StreamSpec(
            intensity_per_hour=60.0,
            horizon_min=30.0,
            seed=4,
            area_half_side_km=0.0,
            deadline_slack_min=10.0,
            darkstore_x_km=2.0,
            darkstore_y_km=-3.0,
            courier_count=1,
            speed_km_per_min=0.5,
        )
    )

    assert len(scenario.orders) >= 1
    assert all(order.x_km == 2.0 and order.y_km == -3.0 for order in scenario.orders)
    assert np.all(distance_matrix_km(scenario) == 0.0)
    assert np.all(travel_time_matrix_min(scenario) == 0.0)


def test_courier_count_and_speed_do_not_change_the_draw():
    """Courier count and speed have no effect on the generated orders."""
    common = dict(
        intensity_per_hour=60.0,
        horizon_min=5.0,
        seed=7,
        area_half_side_km=1.0,
        deadline_slack_min=15.0,
    )

    slow = generate_scenario(StreamSpec(courier_count=2, speed_km_per_min=0.5, **common))
    fast = generate_scenario(StreamSpec(courier_count=5, speed_km_per_min=1.25, **common))

    assert slow.orders == fast.orders
    assert slow.courier_count == 2
    assert fast.courier_count == 5
    assert np.array_equal(distance_matrix_km(slow), distance_matrix_km(fast))
    leg_km = math.hypot(0.794427601939151, 0.551371380490387)
    assert travel_time_matrix_min(slow)[0, 1] == leg_km / 0.5
    assert travel_time_matrix_min(fast)[0, 1] == leg_km / 1.25


def test_manual_edges_zero_couriers_same_point_and_empty():
    """Check empty scenarios, zero couriers and zero distances between identical points."""
    empty = make_scenario(
        darkstore_x_km=1.0,
        darkstore_y_km=1.0,
        orders=(),
        courier_count=0,
        speed_km_per_min=0.2,
    )
    same_point = make_scenario(
        darkstore_x_km=1.0,
        darkstore_y_km=1.0,
        orders=(
            Order(order_id=1, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=0.0),
            Order(order_id=2, x_km=1.0, y_km=1.0, ready_min=2.5, deadline_min=2.5),
        ),
        courier_count=0,
        speed_km_per_min=0.2,
    )

    assert empty.courier_count == 0
    assert distance_matrix_km(empty).shape == (1, 1)
    assert np.all(travel_time_matrix_min(same_point) == 0.0)
    assert same_point.orders[0].deadline_min == same_point.orders[0].ready_min


@pytest.mark.parametrize(
    "kwargs",
    [
        {"deadline_min": 1.0, "ready_min": 2.0},
        {"x_km": math.nan},
        {"y_km": math.inf},
        {"ready_min": math.nan},
        {"order_id": True},
        {"order_id": 1.5},
    ],
)
def test_order_rejects_bad_values(kwargs):
    fields = dict(order_id=1, x_km=0.0, y_km=0.0, ready_min=0.0, deadline_min=1.0)
    fields.update(kwargs)

    with pytest.raises((TypeError, ValueError)):
        Order(**fields)


def test_scenario_rejects_duplicate_ids_and_bad_speed_or_couriers():
    order = Order(order_id=1, x_km=0.0, y_km=0.0, ready_min=0.0, deadline_min=1.0)
    duplicate = Order(order_id=1, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=1.0)

    with pytest.raises(ValueError):
        make_scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=(order, duplicate),
            courier_count=1,
            speed_km_per_min=0.5,
        )
    with pytest.raises(ValueError):
        make_scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=(order,),
            courier_count=1,
            speed_km_per_min=0.0,
        )
    with pytest.raises(ValueError):
        make_scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=(order,),
            courier_count=1,
            speed_km_per_min=-0.1,
        )
    with pytest.raises(ValueError):
        make_scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=(order,),
            courier_count=-1,
            speed_km_per_min=0.5,
        )
    with pytest.raises((TypeError, ValueError)):
        make_scenario(
            darkstore_x_km=math.nan,
            darkstore_y_km=0.0,
            orders=(),
            courier_count=1,
            speed_km_per_min=0.5,
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"intensity_per_hour": -1.0},
        {"horizon_min": -1.0},
        {"area_half_side_km": -0.1},
        {"deadline_slack_min": -1.0},
        {"deadline_slack_max_min": 5.0},
        {"seed": True},
        {"seed": -1},
        {"courier_count": 1.2},
        {"speed_km_per_min": 0.0},
    ],
)
def test_stream_spec_rejects_bad_values(kwargs):
    fields = dict(
        intensity_per_hour=10.0,
        horizon_min=30.0,
        seed=1,
        area_half_side_km=1.0,
        deadline_slack_min=10.0,
        courier_count=1,
        speed_km_per_min=0.5,
    )
    fields.update(kwargs)

    with pytest.raises((TypeError, ValueError)):
        StreamSpec(**fields)


def _rows(scenario):
    return tuple(
        (order.order_id, order.x_km, order.y_km, order.ready_min, order.deadline_min)
        for order in scenario.orders
    )
