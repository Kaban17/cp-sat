import pytest

from courier_batching.demand_forecast import GammaPoissonForecast
from courier_batching.network import Store, StoreNetwork
from courier_batching.network_simulation import NetworkView
from courier_batching.scenario import Order
from courier_batching.spatial_demand import SpatialDemand


def test_updates_exposure_deduplication_and_closing():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0),), couriers=(), speed_km_per_min=1
    )
    f = GammaPoissonForecast(
        net, [], closing_min=10, time_bucket_min=10, prior_minutes=10, fallback_rate=0.2
    )
    order = Order(order_id=1, x_km=0, y_km=0, ready_min=1, deadline_min=20)

    def view(t, orders=()):
        return NetworkView(t, orders, tuple((1,) for _ in orders), ())

    assert f(view(0), 1, 5)[0][1][0] == pytest.approx(1)
    assert f(view(2, (order,)), 1, 5)[0][1][0] == pytest.approx(5 * 3 / 12)
    assert f(view(8, (order,)), 2, 5)[0][1] == pytest.approx((2 * 3 / 18, 0))
    with pytest.raises(ValueError):
        f(view(7), 1, 5)


def test_pilot_and_held_out_error():
    net = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0),), couriers=(), speed_km_per_min=1
    )

    def day(n):
        orders = tuple(
            Order(order_id=i, x_km=0, y_km=0, ready_min=i, deadline_min=20)
            for i in range(n)
        )
        return SpatialDemand(orders, ((1,),) * n, (1,) * n)

    pilots = [day(2), day(4)]
    forecast = GammaPoissonForecast(
        net,
        pilots,
        closing_min=10,
        time_bucket_min=10,
        prior_minutes=10,
        fallback_rate=0.3,
    )
    prediction = forecast(NetworkView(0, (), (), ()), 1, 10)[0][1][0]
    baseline = 3
    assert sum(abs(prediction - n) for n in (2, 3, 4)) <= sum(
        abs(baseline - n) for n in (2, 3, 4)
    )
