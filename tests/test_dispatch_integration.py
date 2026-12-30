from collections import Counter

from courier_batching.demand_forecast import GammaPoissonForecast
from courier_batching.fleet_targets import FleetTargetEstimator
from courier_batching.network import Courier, Store, StoreNetwork
from courier_batching.network_cp_sat import NetworkCpSatDispatcher
from courier_batching.network_simulation import simulate_network
from courier_batching.relocation import MinCostFlowRelocation
from courier_batching.rolling_horizon import RollingHorizonController
from courier_batching.scenario import Order
from courier_batching.spatial_demand import SpatialDemand


def test_dispatch_forecast_and_flow_share_courier():
    net = StoreNetwork(
        stores=tuple(
            Store(store_id=i, x_km=x, y_km=0) for i, x in ((1, 0), (2, 2), (3, 3))
        ),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    orders = (
        Order(order_id=1, x_km=2, y_km=0, ready_min=0, deadline_min=3),
        Order(order_id=2, x_km=3, y_km=0, ready_min=8, deadline_min=10),
    )
    demand = SpatialDemand(orders, ((1,), (3,)), (1, 3))
    pilot_orders = tuple(
        Order(order_id=i, x_km=3, y_km=0, ready_min=4, deadline_min=20)
        for i in range(20)
    )
    pilot = SpatialDemand(pilot_orders, ((3,),) * 20, (3,) * 20)
    forecast = GammaPoissonForecast(net, (pilot,), closing_min=12, time_bucket_min=4)
    dispatch = NetworkCpSatDispatcher(
        net, orders, demand.pickup_store_ids, return_policy="nearest"
    )
    flow = MinCostFlowRelocation(net, coverage_reward=10)
    projections = []

    def relocate(projection):
        projections.append(projection)
        return flow(projection)

    controller = RollingHorizonController(
        net,
        demand,
        closing_min=12,
        forecast=forecast,
        relocation=relocate,
        target_estimator=FleetTargetEstimator(
            net, service_minutes=2, orders_per_trip=1
        ),
        dispatcher=dispatch,
        lookahead_min=4,
        bucket_min=1,
    )
    views = []

    def decide(view):
        views.append(view)
        return controller(view)

    result = simulate_network(net, demand, decide, decision_horizon_min=12)
    assert [trip.order_ids for trip in result.trips] == [(1,), (), (2,)]
    assert [trip.courier_id for trip in result.trips] == [1, 1, 1]
    assert [trip.destination_store_id for trip in result.trips] == [2, 3, 3]
    assert Counter(i for trip in result.trips for i in trip.order_ids) == {1: 1, 2: 1}
    assert all(
        o.ready_min <= view.time_min for view in views for o in view.ready_orders
    )
    assert all(
        not p.idle_couriers
        for p in projections
        if p.time_min == result.trips[0].legs[0].depart_min
    )
    assert len([trip for trip in result.trips if not trip.order_ids]) == 1
    assert all(
        a.legs[-1].arrival_min <= b.legs[0].depart_min
        for a, b in zip(result.trips, result.trips[1:])
    )


def test_disabled_relocation_matches_selected_return_policy():
    net = StoreNetwork(
        stores=(
            Store(store_id=1, x_km=0, y_km=0),
            Store(store_id=2, x_km=2, y_km=0),
            Store(store_id=3, x_km=3, y_km=0),
        ),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    order = Order(order_id=1, x_km=2, y_km=0, ready_min=0, deadline_min=3)
    demand = SpatialDemand((order,), ((1,),), (1,))
    for policy, destination in (("original", 1), ("nearest", 2)):
        direct = NetworkCpSatDispatcher(
            net, demand.orders, demand.pickup_store_ids, return_policy=policy
        )
        controlled = NetworkCpSatDispatcher(
            net, demand.orders, demand.pickup_store_ids, return_policy=policy
        )
        expected = simulate_network(net, demand, direct, decision_horizon_min=5)
        controller = RollingHorizonController(
            net, demand, closing_min=5, dispatcher=controlled
        )
        actual = simulate_network(net, demand, controller, decision_horizon_min=5)
        assert actual == expected
        assert actual.trips[0].destination_store_id == destination
