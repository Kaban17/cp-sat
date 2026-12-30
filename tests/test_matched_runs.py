import math

from courier_batching.matched_runs import CONFIGS, demand, run_one
from courier_batching.network import pilot_store_network


def test_matched_policies_and_mileage():
    network = pilot_store_network()
    day = demand(network, 8, 1000, 'uniform')
    assert len(CONFIGS) == 10
    for policy, pairs in CONFIGS:
        record = run_one(network, day, policy, pairs, [], 6)
        assert record['status'] == 'completed', record.get('error')
        assert math.isclose(sum(record['mileage_km'].values()), record['total_mileage_km'])
        assert record['orders'] == len(day.orders)
        assert record['end_min'] >= 20
        assert record['snapshots'] and record['timings']
        assert record['dispatch_statuses']


def test_failure_is_retained(monkeypatch):
    from courier_batching import matched_runs
    network = pilot_store_network()
    day = demand(network, 8, 1000, 'uniform')
    def fail(*args, **kwargs):
        raise RuntimeError('test failure')
    monkeypatch.setattr(matched_runs, 'simulate_network', fail)
    record = run_one(network, day, 'A', False, [], 6)
    assert record['status'] == 'failed'
    assert 'test failure' in record['error']


def test_fallback_is_not_counted_as_success(monkeypatch):
    from courier_batching import matched_runs
    from courier_batching.cp_sat import CpSatDecision

    class FallbackDispatcher:
        def __init__(self, *args, **kwargs):
            self.decisions = [CpSatDecision(time_min=0, status_name='UNKNOWN',
                fallback=True, objective=None, candidate_count=0)]
        def __call__(self, view):
            return ()

    monkeypatch.setattr(matched_runs, 'NetworkCpSatDispatcher', FallbackDispatcher)
    day = demand(pilot_store_network(), 0, 1000, 'uniform')
    record = run_one(pilot_store_network(), day, 'A', False, [], 6)
    assert record['status'] == 'failed'
    assert 'fallback' in record['error']
    assert 'total_mileage_km' not in record


def test_delivery_metrics_from_exact_legs_and_targets():
    import statistics
    import pytest

    network = pilot_store_network()
    day = demand(network, 35, 1000, 'hotspot')
    record = run_one(network, day, 'E', True, [], 6)
    assert record['status'] == 'completed', record.get('error')
    assert len(record['deliveries']) == len(day.orders) > 1
    assert {d['order_id'] for d in record['deliveries']} == {o.order_id for o in day.orders}
    legs = {leg['destination'][1]: leg['arrival_min'] for trip in record['trip_log']
            for leg in trip['legs'] if leg['destination'][0] == 'order'}
    assert len(legs) == len(day.orders)
    assert all(d['delivery_min'] == legs[d['order_id']] for d in record['deliveries'])
    durations = sorted(d['delivery_min'] - d['ready_min'] for d in record['deliveries'])
    rank = .95 * (len(durations) - 1)
    expected_p95 = durations[math.floor(rank)] + (rank % 1) * (durations[math.ceil(rank)] - durations[math.floor(rank)])
    assert record['metrics']['mean_delivery_min'] == pytest.approx(statistics.mean(durations))
    assert record['metrics']['p95_delivery_min'] == pytest.approx(expected_p95)
    assert record['metrics']['late_fraction'] == pytest.approx(sum(d['delivery_min'] > d['deadline_min'] for d in record['deliveries']) / len(durations))
    assert record['target_log']
    assert all({'time_min', 'forecast', 'target', 'deficit'} <= set(t) for t in record['target_log'])
    assert len(record['target_log']) == 20


def test_recovery_moves_are_recorded():
    from courier_batching.network import Courier, Store, StoreNetwork
    from courier_batching.scenario import Order
    from courier_batching.spatial_demand import SpatialDemand

    network = StoreNetwork(stores=(Store(store_id=1, x_km=0, y_km=0),
                                   Store(store_id=2, x_km=1, y_km=0)),
                           couriers=(Courier(courier_id=1, start_store_id=1),),
                           speed_km_per_min=1)
    order = Order(order_id=1, x_km=1, y_km=0, ready_min=0, deadline_min=30)
    day = SpatialDemand((order,), ((2,),), (2,))
    record = run_one(network, day, 'A', False, [], 6)
    assert record['status'] == 'completed', record.get('error')
    assert len(record['recovery_moves']) == 1
    assert record['recovery_moves'][0]['time_min'] == 20
    assert record['recovery_moves'][0]['destination_store_id'] == 2
    assert record['deliveries'][0]['delivery_min'] >= 20


def test_failed_run_keeps_trip_and_target_diagnostics(monkeypatch):
    from courier_batching import matched_runs
    from courier_batching.network_simulation import Leg, NetworkTrip, NetworkView

    def fail(network, day, observer, **kwargs):
        observer(NetworkView(0, (), (), tuple((c.courier_id, c.start_store_id) for c in network.couriers)))
        kwargs['trip_observer'](NetworkTrip(1, (Leg(('store', 1), ('store', 2), 0, 2, True),), (), 2))
        raise RuntimeError('interrupted')
    monkeypatch.setattr(matched_runs, 'simulate_network', fail)
    net = pilot_store_network()
    record = run_one(net, demand(net, 0, 1000, 'uniform'), 'E', False, [], 6)
    assert record['status'] == 'failed'
    assert record['trip_log'] and record['target_log']
    assert 'metrics' not in record and 'deliveries' not in record


def test_duplicate_deliveries_cannot_be_success(monkeypatch):
    from courier_batching import matched_runs
    from courier_batching.network_simulation import Leg, NetworkResult, NetworkTrip
    from courier_batching.scenario import Order
    from courier_batching.spatial_demand import SpatialDemand

    order = Order(order_id=1, x_km=0, y_km=0, ready_min=0, deadline_min=3)
    day = SpatialDemand((order,), ((1,),), (1,))
    trip = NetworkTrip(1, (Leg(('store', 1), ('order', 1), 0, 1, False),), (1,), 1)
    monkeypatch.setattr(matched_runs, 'simulate_network', lambda *args, **kwargs:
                        NetworkResult((trip, trip), ((1, 1),), 20))
    record = run_one(pilot_store_network(), day, 'A', False, [], 6)
    assert record['status'] == 'failed'
    assert 'duplicate' in record['error']
    assert 'metrics' not in record
