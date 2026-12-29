import itertools

import pytest

from courier_batching import (
    DispatchView,
    Order,
    make_cp_sat_dispatcher,
    make_network_cp_sat_dispatcher,
    make_scenario,
)
from courier_batching.costs import make_network_dispatch_costs
from courier_batching.network import Store, StoreNetwork
from courier_batching.network_simulation import NetworkView


@pytest.mark.parametrize("pairs", [False, True])
def test_two_store_matches_exhaustive(pairs):
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=10, y_km=0)),
        couriers=(),
        speed_km_per_min=1,
    )
    orders = tuple(
        Order(order_id=i, x_km=x, y_km=0, ready_min=0, deadline_min=20)
        for i, x in enumerate((1, 4, 9), 1)
    )
    pickups = ((1,), (1, 2), (2,))
    view = NetworkView(2, orders, pickups, ((10, 1), (20, 2)))
    priced = make_network_dispatch_costs(net, orders, pickups)(view, allow_pairs=pairs)
    best = float("inf")
    for bits in itertools.product((0, 1), repeat=len(priced.candidates)):
        selected = [c for c, bit in zip(priced.candidates, bits) if bit]
        ids = [i for c in selected for i in c.order_ids]
        if len(ids) != len(set(ids)) or any(
            sum(c.pickup_store_id == s for c in selected) > 1 for s in (1, 2)
        ):
            continue
        best = min(
            best,
            sum(c.cost for c in selected)
            + sum(
                w for o, w in zip(orders, priced.waiting_costs) if o.order_id not in ids
            ),
        )
    dispatch = make_network_cp_sat_dispatcher(net, orders, pickups, allow_pairs=pairs)
    actions = dispatch(view)
    assert dispatch.decisions[-1].objective == best
    assert len({a.courier_id for a in actions}) == len(actions)


def test_one_store_matches_legacy():
    orders = tuple(
        Order(order_id=i, x_km=x, y_km=0, ready_min=0, deadline_min=100)
        for i, x in enumerate((1, 1.2), 1)
    )
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0),), couriers=(), speed_km_per_min=1
    )
    scenario = make_scenario(
        darkstore_x_km=0,
        darkstore_y_km=0,
        orders=orders,
        courier_count=2,
        speed_km_per_min=1,
    )
    legacy = make_cp_sat_dispatcher(scenario)
    legacy(DispatchView(time_min=1, ready_orders=orders, available_courier_ids=(1, 2)))
    network = make_network_cp_sat_dispatcher(net, orders, ((1,), (1,)))
    network(NetworkView(1, orders, ((1,), (1,)), ((1, 1), (2, 1))))
    assert network.decisions[-1].objective == legacy.decisions[-1].objective


def test_fallback_obeys_local_capacity_and_pickup_eligibility(monkeypatch):
    from ortools.sat.python import cp_model

    monkeypatch.setattr(
        cp_model.CpSolver, "solve", lambda self, model: cp_model.UNKNOWN
    )
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=4, y_km=0)),
        couriers=(),
        speed_km_per_min=1,
    )
    orders = tuple(
        Order(order_id=i, x_km=i, y_km=0, ready_min=0, deadline_min=10)
        for i in (1, 2, 3)
    )
    pickups = ((1,), (1,), (2,))
    view = NetworkView(1, orders, pickups, ((11, 1), (22, 2)))
    dispatcher = make_network_cp_sat_dispatcher(net, orders, pickups)
    actions = dispatcher(view)
    assert {(a.courier_id, a.pickup_store_id, a.order_ids) for a in actions} == {
        (11, 1, (1,)),
        (22, 2, (3,)),
    }
    assert dispatcher.decisions[-1].fallback


def test_wait_costs_are_common_across_pickup_and_return_policies():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=4, y_km=0)),
        couriers=(),
        speed_km_per_min=1,
    )
    orders = (Order(order_id=1, x_km=3, y_km=0, ready_min=0, deadline_min=2),)
    pickups = ((1, 2),)
    view = NetworkView(2, orders, pickups, ((11, 1),))
    costs = [
        make_network_dispatch_costs(
            net, orders, pickups, pickup_policy=p, return_policy=r
        )(view).waiting_costs
        for p in ("nearest", "flexible")
        for r in ("original", "nearest")
    ]
    assert len(set(costs)) == 1
