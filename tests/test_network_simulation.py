import pytest

from courier_batching.network import Courier, Store, StoreNetwork
from courier_batching.network_simulation import NetworkAction, simulate_network
from courier_batching.scenario import Order
from courier_batching.simulation import SimulationError
from courier_batching.spatial_demand import SpatialDemand


def test_delivery_return_relocation_and_fractional_release():
    net = StoreNetwork(
        stores=tuple(
            Store(store_id=i, x_km=x, y_km=0) for i, x in [(1, 0), (2, 3), (3, 4)]
        ),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=2,
    )
    orders = tuple(
        Order(order_id=i, x_km=x, y_km=0, ready_min=0, deadline_min=20)
        for i, x in [(1, 1), (2, 2), (3, 4)]
    )
    demand = SpatialDemand(orders, ((1,), (1,), (3,)), (1, 1, 3))
    seen = []

    def dispatch(view):
        seen.append(view)
        if view.time_min == 0:
            return [
                NetworkAction(
                    courier_id=1,
                    pickup_store_id=1,
                    destination_store_id=2,
                    order_ids=(1, 2),
                )
            ]
        if view.idle_couriers == ((1, 2),):
            return [
                NetworkAction(courier_id=1, pickup_store_id=2, destination_store_id=3)
            ]
        if view.idle_couriers == ((1, 3),):
            return [
                NetworkAction(
                    courier_id=1,
                    pickup_store_id=3,
                    destination_store_id=3,
                    order_ids=(3,),
                )
            ]
        return []

    result = simulate_network(net, demand, dispatch)
    assert result.trips[0].legs[-1].arrival_min == 1.5
    assert result.trips[1].legs[0].depart_min == 2
    assert result.trips[1].legs[0].empty
    assert result.final_locations == ((1, 3),)
    assert all(len(v.idle_couriers) <= 1 for v in seen)


def test_atomic_validation_and_wait_limit():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0),),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    order = Order(order_id=1, x_km=1, y_km=0, ready_min=0, deadline_min=10)
    demand = SpatialDemand((order,), ((1,),), (1,))
    action = NetworkAction(
        courier_id=1, pickup_store_id=1, destination_store_id=1, order_ids=(1,)
    )
    with pytest.raises(ValueError):
        simulate_network(net, demand, lambda view: [action, action])
    with pytest.raises(SimulationError):
        simulate_network(net, demand, lambda view: [], max_time_min=1)


def test_simultaneous_returns_preserve_fleet():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0),),
        couriers=tuple(Courier(courier_id=i, start_store_id=1) for i in (1, 2)),
        speed_km_per_min=1,
    )
    orders = tuple(
        Order(order_id=i, x_km=1, y_km=0, ready_min=0, deadline_min=10)
        for i in (1, 2, 3)
    )
    demand = SpatialDemand(orders, ((1,),) * 3, (1,) * 3)
    views = []

    def dispatch(view):
        views.append(view)
        if view.time_min == 0:
            return [
                NetworkAction(
                    courier_id=i,
                    pickup_store_id=1,
                    destination_store_id=1,
                    order_ids=(i,),
                )
                for i in (1, 2)
            ]
        if view.time_min == 2:
            assert view.idle_couriers == ((1, 1), (2, 1))
            return [
                NetworkAction(
                    courier_id=1,
                    pickup_store_id=1,
                    destination_store_id=1,
                    order_ids=(3,),
                )
            ]
        return []

    result = simulate_network(net, demand, dispatch)
    assert result.end_min == 4
    assert result.final_locations == ((1, 1), (2, 1))
    assert all(len(view.idle_couriers) <= len(net.couriers) for view in views)


def test_relocation_before_first_order_and_return_after_dispatch_limit():
    net = StoreNetwork(
        stores=(Store(store_id=10, x_km=0, y_km=0), Store(store_id=20, x_km=1, y_km=0)),
        couriers=(Courier(courier_id=7, start_store_id=10),),
        speed_km_per_min=1,
    )
    order = Order(order_id=5, x_km=1.5, y_km=0, ready_min=0.5, deadline_min=5)
    demand = SpatialDemand((order,), ((20,),), (20,))
    move = NetworkAction(courier_id=7, pickup_store_id=10, destination_store_id=20)
    delivery = NetworkAction(
        courier_id=7, pickup_store_id=20, destination_store_id=20, order_ids=(5,)
    )

    def dispatch(view):
        if view.time_min == 0:
            assert view.ready_orders == view.pickup_store_ids == ()
            return (move,)
        assert view.time_min == 1
        assert view.idle_couriers == ((7, 20),)
        assert view.ready_orders == (order,)
        return (delivery,)

    result = simulate_network(net, demand, dispatch, max_time_min=1)
    assert result.end_min == 2
    assert result.final_locations == ((7, 20),)
    assert [leg.empty for trip in result.trips for leg in trip.legs] == [
        True,
        False,
        True,
    ]
    with pytest.raises(ValueError, match="different store"):
        simulate_network(net, demand, lambda view: (delivery,))
    with pytest.raises(ValueError, match="unavailable or ineligible"):
        simulate_network(
            net,
            demand,
            lambda view: (
                (
                    NetworkAction(
                        courier_id=7,
                        pickup_store_id=10,
                        destination_store_id=20,
                        order_ids=(5,),
                    ),
                )
                if view.time_min == 1
                else ()
            ),
        )
