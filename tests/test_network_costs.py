from courier_batching.costs import make_network_dispatch_costs
from courier_batching.network import Store, StoreNetwork
from courier_batching.network_simulation import NetworkView
from courier_batching.scenario import Order


def test_network_candidates_and_pickup_policies():
    net = StoreNetwork(
        stores=tuple(
            Store(store_id=i + 1, x_km=x, y_km=0) for i, x in enumerate((0, 10, 20, 30))
        ),
        couriers=(),
        speed_km_per_min=1,
    )
    orders = (
        Order(order_id=1, x_km=1, y_km=0, ready_min=0, deadline_min=100),
        Order(order_id=2, x_km=9, y_km=0, ready_min=0, deadline_min=100),
    )
    pickups = ((1, 2, 3, 4), (1, 2, 3, 4))
    view = NetworkView(2, orders, pickups, tuple((i, i) for i in range(1, 5)))
    full = make_network_dispatch_costs(net, orders, pickups, return_policy="nearest")(
        view
    )
    forward = next(
        c for c in full.candidates if c.pickup_store_id == 1 and c.order_ids == (1, 2)
    )
    reverse = next(
        c for c in full.candidates if c.pickup_store_id == 1 and c.order_ids == (2, 1)
    )
    assert (forward.return_store_id, reverse.return_store_id) == (2, 1)
    assert forward.distance_km == 10
    assert len(full.waiting_costs) == 2
    limited = make_network_dispatch_costs(
        net, orders, pickups, max_pickup_stores=3, return_policy="nearest"
    )(view)
    assert set(limited.candidates) < set(full.candidates)
    nearest = make_network_dispatch_costs(
        net, orders, pickups, pickup_policy="nearest"
    )(view)
    assert all(len(c.order_ids) == 1 for c in nearest.candidates)
    disjoint = ((1,), (2,))
    result = make_network_dispatch_costs(net, orders, disjoint)(
        NetworkView(2, orders, disjoint, view.idle_couriers)
    )
    assert len(result.candidates) == len(result.waiting_costs) == 2
    assert all(c.cost > 0 for c in result.candidates)


def test_equal_distances_choose_lowest_store_id():
    net = StoreNetwork(
        stores=(Store(store_id=9, x_km=0, y_km=0), Store(store_id=2, x_km=2, y_km=0)),
        couriers=(),
        speed_km_per_min=1,
    )
    order = Order(order_id=1, x_km=1, y_km=0, ready_min=0, deadline_min=10)
    view = NetworkView(0, (order,), ((9, 2),), ((1, 9), (2, 2)))
    result = make_network_dispatch_costs(
        net, (order,), ((9, 2),), pickup_policy="nearest", return_policy="nearest"
    )(view)
    assert len(result.candidates) == 1
    assert result.candidates[0].pickup_store_id == 2
    assert result.candidates[0].return_store_id == 2
