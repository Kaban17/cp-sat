import pytest

from courier_batching.fleet_targets import FleetTargetEstimator
from courier_batching.network import Courier, Store, StoreNetwork
from courier_batching.network_simulation import NetworkView
from courier_batching.scenario import Order


def test_workload_inbound_balance_and_shortage():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=2, y_km=0)),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    estimator = FleetTargetEstimator(net, service_minutes=10, orders_per_trip=2)
    orders = tuple(
        Order(order_id=i, x_km=0, y_km=0, ready_min=0, deadline_min=20)
        for i in range(3)
    )
    view = NetworkView(0, orders, ((1, 2),) * 3, ((1, 2),))
    result = estimator(view, ((2, 2.5, 1),), ((1, (0, 0)), (2, (1, 1))), 2, 5)
    assert dict(result.available)[1] == (2, 5)
    assert dict(result.workload)[1] == (15, 13)
    assert dict(result.deficit)[1] == (2.6, 1.6)
    assert dict(result.deficit)[2] == (0, 0)
    assert dict(result.target)[2] == (1, 1)
    assert dict(result.forecast)[1] == (0, 0)
