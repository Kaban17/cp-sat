import itertools

import pytest
from courier_batching import (Order, DispatchView, make_scenario, make_cp_sat_dispatcher,
    make_network_cp_sat_dispatcher)
from courier_batching.costs import make_network_dispatch_costs
from courier_batching.network import Store, StoreNetwork
from courier_batching.network_simulation import NetworkView


@pytest.mark.parametrize('pairs', [False, True])
def test_two_store_matches_exhaustive(pairs):
    net = StoreNetwork(stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=10, y_km=0)), couriers=(), speed_km_per_min=1)
    orders = tuple(Order(order_id=i, x_km=x, y_km=0, ready_min=0, deadline_min=20) for i, x in enumerate((1, 4, 9), 1))
    pickups = ((1,), (1, 2), (2,))
    view = NetworkView(2, orders, pickups, ((10, 1), (20, 2)))
    priced = make_network_dispatch_costs(net, orders, pickups)(view, allow_pairs=pairs)
    best = float('inf')
    for bits in itertools.product((0, 1), repeat=len(priced.candidates)):
        selected = [c for c, bit in zip(priced.candidates, bits) if bit]
        ids = [i for c in selected for i in c.order_ids]
        if len(ids) != len(set(ids)) or any(sum(c.pickup_store_id == s for c in selected) > 1 for s in (1, 2)):
            continue
        best = min(best, sum(c.cost for c in selected) + sum(w for o, w in zip(orders, priced.waiting_costs) if o.order_id not in ids))
    dispatch = make_network_cp_sat_dispatcher(net, orders, pickups, allow_pairs=pairs)
    actions = dispatch(view)
    assert dispatch.decisions[-1].objective == best
    assert len({a.courier_id for a in actions}) == len(actions)


def test_one_store_matches_legacy():
    orders = tuple(Order(order_id=i, x_km=x, y_km=0, ready_min=0, deadline_min=100) for i, x in enumerate((1, 1.2), 1))
    net = StoreNetwork(stores=(Store(store_id=1, x_km=0, y_km=0),), couriers=(), speed_km_per_min=1)
    scenario = make_scenario(darkstore_x_km=0, darkstore_y_km=0, orders=orders, courier_count=2, speed_km_per_min=1)
    legacy = make_cp_sat_dispatcher(scenario)
    legacy(DispatchView(time_min=1, ready_orders=orders, available_courier_ids=(1, 2)))
    network = make_network_cp_sat_dispatcher(net, orders, ((1,), (1,)))
    network(NetworkView(1, orders, ((1,), (1,)), ((1, 1), (2, 1))))
    assert network.decisions[-1].objective == legacy.decisions[-1].objective
