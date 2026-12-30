from courier_batching.network import Courier, Store, StoreNetwork
from courier_batching.network_simulation import NetworkAction, simulate_network
from courier_batching.rolling_horizon import RollingHorizonController
from courier_batching.scenario import Order
from courier_batching.spatial_demand import SpatialDemand


def test_closing_recovery_and_committed_return():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=2, y_km=0)),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    order = Order(order_id=1, x_km=2, y_km=0, ready_min=0, deadline_min=20)
    demand = SpatialDemand((order,), ((2,),), (2,))

    def dispatch(view):
        if view.idle_couriers == ((1, 2),):
            return (
                NetworkAction(
                    courier_id=1,
                    pickup_store_id=2,
                    destination_store_id=2,
                    order_ids=(1,),
                ),
            )
        return ()

    controller = RollingHorizonController(
        net, demand, closing_min=0, dispatcher=dispatch
    )
    result = simulate_network(net, demand, controller)
    assert len(result.trips) == 2
    assert controller.recovery_moves[0][0] == 0
    assert result.trips[1].legs[0].depart_min == 2


def test_future_orders_do_not_change_first_decision():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=2, y_km=0)),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    first = Order(order_id=1, x_km=1, y_km=0, ready_min=0, deadline_min=20)

    def run(x):
        later = Order(order_id=2, x_km=x, y_km=0, ready_min=10, deadline_min=30)
        demand = SpatialDemand((first, later), ((1,), (1,)), (1, 1))
        projections = []

        def relocate(projection):
            projections.append(projection)
            return ()

        controller = RollingHorizonController(
            net, demand, closing_min=20, relocation=relocate
        )
        result = simulate_network(net, demand, controller)
        return result.trips[0], projections[0]

    assert run(1) == run(9)


def test_rolling_horizon_runs_until_closing_and_drains_relocation():
    from courier_batching.rolling_horizon import simulate_rolling_horizon

    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=4, y_km=0)),
        couriers=(Courier(courier_id=1, start_store_id=1),),
        speed_km_per_min=1,
    )
    demand = SpatialDemand((), (), ())
    seen = []
    def forecast(view, buckets, width):
        seen.append((view.time_min, view.ready_orders))
    def relocate(projection):
        if projection.time_min == 2:
            return ((2, NetworkAction(courier_id=1, pickup_store_id=1, destination_store_id=2)),)
        return ()
    result = simulate_rolling_horizon(net, demand, closing_min=3, forecast=forecast, relocation=relocate, dispatcher=lambda view: ())
    assert seen == [(0, ()), (1, ()), (2, ())]
    assert result.end_min == 6
    assert result.final_locations == ((1, 2),)
    assert len(result.trips) == 1
    assert simulate_network(net, demand, lambda view: ()).end_min == 0


def test_rolling_horizon_continues_after_last_order():
    from courier_batching.rolling_horizon import simulate_rolling_horizon

    net = StoreNetwork(stores=(Store(store_id=1, x_km=0, y_km=0),), couriers=(Courier(courier_id=1, start_store_id=1),), speed_km_per_min=1)
    order = Order(order_id=1, x_km=0, y_km=0, ready_min=0, deadline_min=20)
    demand = SpatialDemand((order,), ((1,),), (1,))
    seen = []
    def dispatch(view):
        if view.ready_orders:
            return (NetworkAction(courier_id=1, pickup_store_id=1, destination_store_id=1, order_ids=(1,)),)
        return ()
    result = simulate_rolling_horizon(net, demand, closing_min=4, dispatcher=dispatch, relocation=lambda p: seen.append(p.time_min) or ())
    assert seen == [0, 1, 2, 3]
    assert result.end_min == 4
