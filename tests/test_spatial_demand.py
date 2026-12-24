from courier_batching.network import pilot_store_network
from courier_batching.scenario import Order, StreamSpec
from courier_batching.spatial_demand import demand_zones, generate_spatial_demand


def spec(**changes):
    values = dict(intensity_per_hour=120, horizon_min=120, seed=7, area_half_side_km=2, deadline_slack_min=10, deadline_slack_max_min=20, courier_count=4, speed_km_per_min=0.5)
    values.update(changes)
    return StreamSpec(**values)


def test_patterns_repeat_and_share_times_and_deadlines():
    network = pilot_store_network()
    results = [generate_spatial_demand(spec(), network, p) for p in ("uniform", "hotspot", "moving_peak")]
    assert results[1] == generate_spatial_demand(spec(), network, "hotspot")
    assert all([(o.ready_min, o.deadline_min) for o in r.orders] == [(o.ready_min, o.deadline_min) for o in results[0].orders] for r in results)
    for r in results:
        assert sum(r.zone_counts().values()) == len(r.orders)
        assert all(ids == (1, 2, 3) for ids in r.pickup_store_ids)
        assert all(-2 <= o.x_km <= 2 and -2 <= o.y_km <= 2 for o in r.orders)
    assert results[0].orders != results[1].orders


def test_ties_eligibility_and_empty_stream():
    network = pilot_store_network()
    order = Order(order_id=1, x_km=0.5, y_km=0, ready_min=0, deadline_min=0)
    assert demand_zones(network, (order,), ((2, 1),)) == (1,)
    assert demand_zones(network, (order,), ((2,),)) == (2,)
    assert generate_spatial_demand(spec(horizon_min=0), network).zone_counts() == {}
