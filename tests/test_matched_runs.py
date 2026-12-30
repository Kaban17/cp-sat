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
