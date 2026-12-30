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
