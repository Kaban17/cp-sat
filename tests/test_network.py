"""Store ids, initial couriers, pickup stores and multi-store travel."""

import math

import numpy as np
import pytest

from courier_batching import (
    LEGACY_STORE_ID,
    Courier,
    Order,
    Scenario,
    Store,
    StoreNetwork,
    build_replay_case,
    courier_counts_by_store,
    distance_matrix_km,
    legacy_pickup_store_ids,
    make_dispatch_costs,
    make_scenario,
    network_distance_matrix_km,
    network_from_scenario,
    network_travel_time_matrix_min,
    order_matrix_index,
    pilot_store_network,
    simulate,
    store_matrix_index,
    travel_time_matrix_min,
    validate_fixed_return_without_relocation,
    validate_pickup_stores,
)
from courier_batching.load import default_load_grid


def test_two_store_matrix_is_hand_checked_and_ids_are_not_rows():
    """A 6-8-10 km layout at 0.5 km/min takes 12, 16 and 20 minutes.

    Store 9 is the first row even though store 5 has the smaller id.
    Order 100 is the third row, not row 100. Order 4 is the fourth row.
    """

    network = StoreNetwork(
        stores=(
            Store(store_id=9, x_km=0, y_km=0),
            Store(store_id=5, x_km=6, y_km=8),
        ),
        couriers=(Courier(courier_id=3, start_store_id=9),),
        speed_km_per_min=0.5,
    )
    orders = (
        Order(order_id=100, x_km=6, y_km=0, ready_min=0, deadline_min=30),
        Order(order_id=4, x_km=0, y_km=8, ready_min=1, deadline_min=40),
    )

    distance_km = network_distance_matrix_km(network, orders)
    time_min = network_travel_time_matrix_min(network, orders)

    assert distance_km.shape == (4, 4)
    assert distance_km.dtype == np.float64
    assert time_min.dtype == np.float64
    assert np.array_equal(
        distance_km,
        np.array(
            [
                [0.0, 10.0, 6.0, 8.0],
                [10.0, 0.0, 8.0, 6.0],
                [6.0, 8.0, 0.0, 10.0],
                [8.0, 6.0, 10.0, 0.0],
            ]
        ),
    )
    assert np.array_equal(time_min, distance_km / 0.5)
    assert store_matrix_index(network, 9) == 0
    assert store_matrix_index(network, 5) == 1
    assert order_matrix_index(network, orders, 100) == 2
    assert order_matrix_index(network, orders, 4) == 3
    assert store_matrix_index(network, 9) != 9
    assert order_matrix_index(network, orders, 100) != 100
    distance_km[0, 1] = 999.0
    assert network_distance_matrix_km(network, orders)[0, 1] == 10.0


def test_one_network_prices_two_order_sets():
    """Orders are not part of the network, so a second set gets its own matrix."""

    network = StoreNetwork(
        stores=(
            Store(store_id=1, x_km=0.0, y_km=0.0),
            Store(store_id=2, x_km=3.0, y_km=0.0),
        ),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1.0,
    )
    near = (Order(order_id=7, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=1.0),)
    pair = near + (Order(order_id=8, x_km=3.0, y_km=4.0, ready_min=0.0, deadline_min=1.0),)

    assert network_distance_matrix_km(network, near).shape == (3, 3)
    assert network_distance_matrix_km(network, pair).shape == (4, 4)
    assert network_distance_matrix_km(network, near)[0, 2] == 4.0
    assert network_distance_matrix_km(network, pair)[1, 3] == 4.0
    assert courier_counts_by_store(network) == (1, 0)


def test_coincident_coordinates_have_zero_travel():
    """Two stores and an order may share one point. The fleet may be empty."""

    network = StoreNetwork(
        stores=(
            Store(store_id=1, x_km=2, y_km=-3),
            Store(store_id=6, x_km=2.0, y_km=-3.0),
        ),
        couriers=(),
        speed_km_per_min=0.5,
    )
    orders = (Order(order_id=4, x_km=2, y_km=-3, ready_min=0, deadline_min=0),)

    assert np.all(network_distance_matrix_km(network, orders) == 0.0)
    assert np.all(network_travel_time_matrix_min(network, orders) == 0.0)
    assert courier_counts_by_store(network) == (0, 0)


def test_legacy_scenario_keeps_single_store_trip_times():
    """The 3-4-5 km scenario and an offset store match the legacy matrices."""

    triangle = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(
            Order(order_id=1, x_km=3, y_km=0, ready_min=0, deadline_min=30),
            Order(order_id=2, x_km=0, y_km=4, ready_min=5, deadline_min=40),
        ),
        courier_count=2,
        speed_km_per_min=0.5,
    )
    offset = make_scenario(
        darkstore_x_km=10.0,
        darkstore_y_km=20.0,
        orders=(
            Order(order_id=7, x_km=10.0, y_km=23.0, ready_min=0.0, deadline_min=1.0),
            Order(order_id=2, x_km=14.0, y_km=20.0, ready_min=0.0, deadline_min=1.0),
        ),
        courier_count=1,
        speed_km_per_min=1.0,
    )

    for scenario in (triangle, offset):
        network = network_from_scenario(scenario)
        assert scenario.store_network is None
        assert len(network.stores) == 1
        assert network.stores[0].store_id == LEGACY_STORE_ID
        assert network.stores[0].x_km == scenario.darkstore_x_km
        assert network.stores[0].y_km == scenario.darkstore_y_km
        assert tuple(courier.courier_id for courier in network.couriers) == tuple(
            range(1, scenario.courier_count + 1)
        )
        assert all(courier.start_store_id == LEGACY_STORE_ID for courier in network.couriers)
        assert legacy_pickup_store_ids(scenario) == tuple(
            (LEGACY_STORE_ID,) for _order in scenario.orders
        )
        assert store_matrix_index(network, LEGACY_STORE_ID) == 0
        assert np.array_equal(
            network_distance_matrix_km(network, scenario.orders),
            distance_matrix_km(scenario),
        )
        assert np.array_equal(
            network_travel_time_matrix_min(network, scenario.orders),
            travel_time_matrix_min(scenario),
        )
        validate_fixed_return_without_relocation(
            network,
            scenario.orders,
            legacy_pickup_store_ids(scenario),
        )

    assert order_matrix_index(network_from_scenario(offset), offset.orders, 7) == 1
    assert travel_time_matrix_min(triangle)[0, 1] == 6.0
    assert travel_time_matrix_min(triangle)[1, 2] == 10.0
    explicit = Scenario(
        darkstore_x_km=triangle.darkstore_x_km,
        darkstore_y_km=triangle.darkstore_y_km,
        orders=triangle.orders,
        courier_count=triangle.courier_count,
        speed_km_per_min=triangle.speed_km_per_min,
        store_network=network_from_scenario(triangle),
    )
    assert np.array_equal(travel_time_matrix_min(explicit), travel_time_matrix_min(triangle))


def test_zero_courier_store_fails_only_orders_that_cannot_be_picked_up_there():
    """A store may start nobody. Fixed return still needs one staffed pickup."""

    network = StoreNetwork(
        stores=(
            Store(store_id=1, x_km=0.0, y_km=0.0),
            Store(store_id=2, x_km=4.0, y_km=0.0),
        ),
        couriers=(
            Courier(courier_id=1, start_store_id=1),
            Courier(courier_id=2, start_store_id=1),
        ),
        speed_km_per_min=0.5,
    )
    staffed = Order(order_id=10, x_km=1, y_km=1, ready_min=0, deadline_min=5)
    stranded = Order(order_id=11, x_km=4, y_km=1, ready_min=0, deadline_min=5)
    either = Order(order_id=12, x_km=2, y_km=0, ready_min=0, deadline_min=5)

    assert courier_counts_by_store(network) == (2, 0)
    validate_fixed_return_without_relocation(network, (staffed,), ((1,),))
    validate_fixed_return_without_relocation(network, (either,), ((2, 1),))
    validate_fixed_return_without_relocation(network, (), ())
    with pytest.raises(ValueError, match="no staffed pickup"):
        validate_fixed_return_without_relocation(network, (stranded,), ((2,),))
    empty = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(),
        courier_count=0,
        speed_km_per_min=0.2,
    )
    idle = network_from_scenario(empty)
    assert idle.couriers == ()
    validate_fixed_return_without_relocation(idle, (), legacy_pickup_store_ids(empty))
    held = make_scenario(
        darkstore_x_km=1.0,
        darkstore_y_km=1.0,
        orders=(Order(order_id=1, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=1.0),),
        courier_count=0,
        speed_km_per_min=0.2,
    )
    with pytest.raises(ValueError, match="no staffed pickup"):
        validate_fixed_return_without_relocation(
            network_from_scenario(held),
            held.orders,
            legacy_pickup_store_ids(held),
        )


def test_invalid_store_courier_and_pickup_references_are_rejected():
    store = Store(store_id=1, x_km=0.0, y_km=0.0)
    other = Store(store_id=2, x_km=1.0, y_km=0.0)
    courier = Courier(courier_id=1, start_store_id=1)
    order = Order(order_id=5, x_km=0.0, y_km=1.0, ready_min=0.0, deadline_min=1.0)
    network = StoreNetwork(stores=(store, other), couriers=(courier,), speed_km_per_min=0.5)

    with pytest.raises(ValueError, match="duplicate store_id"):
        StoreNetwork(stores=(store, store), couriers=(), speed_km_per_min=0.5)
    with pytest.raises(ValueError, match="duplicate courier_id"):
        StoreNetwork(
            stores=(store,),
            couriers=(courier, Courier(courier_id=1, start_store_id=1)),
            speed_km_per_min=0.5,
        )
    with pytest.raises(ValueError, match="unknown store"):
        StoreNetwork(
            stores=(store,),
            couriers=(Courier(courier_id=4, start_store_id=9),),
            speed_km_per_min=0.5,
        )
    with pytest.raises(ValueError, match="unknown pickup store 9"):
        validate_pickup_stores(network, (order,), ((9,),))
    with pytest.raises(ValueError, match="at least one pickup"):
        validate_pickup_stores(network, (order,), ((),))
    with pytest.raises(ValueError, match="repeats pickup store"):
        validate_pickup_stores(network, (order,), ((1, 1),))
    with pytest.raises(ValueError, match="align with orders"):
        validate_pickup_stores(network, (order,), ())
    with pytest.raises(ValueError, match="duplicate order_id"):
        validate_pickup_stores(network, (order, order), ((1,), (2,)))
    with pytest.raises(ValueError, match="unknown store_id"):
        store_matrix_index(network, 3)
    with pytest.raises(ValueError, match="unknown order_id"):
        order_matrix_index(network, (order,), 1)
    with pytest.raises(TypeError):
        Store(store_id=True, x_km=0.0, y_km=0.0)
    with pytest.raises(ValueError):
        Store(store_id=1, x_km=math.nan, y_km=0.0)
    with pytest.raises(ValueError):
        StoreNetwork(stores=(store,), couriers=(), speed_km_per_min=0.0)
    with pytest.raises(ValueError, match="must not be empty"):
        StoreNetwork(stores=(), couriers=(), speed_km_per_min=0.5)
    with pytest.raises(TypeError):
        network_distance_matrix_km(order)


def test_pilot_fleet_is_three_stores_and_four_couriers_at_the_existing_speed():
    """Two couriers start at the legacy origin. The other stores start one each."""

    grid = default_load_grid()
    network = pilot_store_network()

    assert len(network.stores) == 3
    assert tuple(store.store_id for store in network.stores) == (1, 2, 3)
    assert (network.stores[0].x_km, network.stores[0].y_km) == (
        grid.darkstore_x_km,
        grid.darkstore_y_km,
    )
    assert (network.stores[1].x_km, network.stores[1].y_km) == (1.0, 0.0)
    assert (network.stores[2].x_km, network.stores[2].y_km) == (0.0, 1.0)
    assert courier_counts_by_store(network) == (2, 1, 1)
    assert len(network.couriers) == grid.courier_count == 4
    assert network.speed_km_per_min == grid.speed_km_per_min == 0.5
    assert tuple(courier.start_store_id for courier in network.couriers) == (1, 1, 2, 3)


def test_single_store_paths_reject_a_multi_store_network():
    """Solvers, replay and the minute loop do not read the first store only."""

    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=1.0),),
        courier_count=1,
        speed_km_per_min=0.5,
    )
    fleet = pilot_store_network()
    with pytest.raises(ValueError, match="single dark store"):
        Scenario(
            darkstore_x_km=0.0,
            darkstore_y_km=0.0,
            orders=(),
            courier_count=4,
            speed_km_per_min=0.5,
            store_network=fleet,
        )
    object.__setattr__(scenario, "store_network", fleet)
    with pytest.raises(ValueError, match="more than one store"):
        network_from_scenario(scenario)
    with pytest.raises(ValueError, match="more than one store"):
        legacy_pickup_store_ids(scenario)
    with pytest.raises(ValueError, match="more than one store"):
        distance_matrix_km(scenario)
    with pytest.raises(ValueError, match="more than one store"):
        travel_time_matrix_min(scenario)
    with pytest.raises(ValueError, match="more than one store"):
        simulate(scenario, lambda _view: ())
    with pytest.raises(ValueError, match="more than one store"):
        make_dispatch_costs(scenario)
    with pytest.raises(ValueError, match="more than one store"):
        build_replay_case(
            level="normal",
            seed=1,
            intensity_per_hour=1.0,
            horizon_min=1.0,
            area_half_side_km=1.0,
            deadline_slack_min=1.0,
            deadline_slack_max_min=None,
            scenario=scenario,
            results={},
        )
    with pytest.raises(TypeError):
        distance_matrix_km(fleet)
    with pytest.raises(TypeError):
        simulate(fleet, lambda _view: ())
