"""Matched network experiment. Run with ``python -m courier_batching.matched_runs``.

Pilot seeds 100-104 are disjoint from evaluation seeds 1000-1009. Capacity
is measured from occupied courier ticks per delivered order on saturated,
uniform, single-order pilot days; it is an empirical reference, not a
promise that every policy or pattern achieves that throughput. Forecast pilots
are generated independently for each rate and pattern. All configuration
parameters are fixed before evaluation.
"""

import argparse
import hashlib
import json
import math
import time
import statistics
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from courier_batching.costs import CostWeights
from courier_batching.demand_forecast import GammaPoissonForecast
from courier_batching.fleet_targets import FleetTargetEstimator
from courier_batching.network import pilot_store_network
from courier_batching.network_cp_sat import NetworkCpSatDispatcher
from courier_batching.network_simulation import simulate_network
from courier_batching.relocation import MinCostFlowRelocation
from courier_batching.rolling_horizon import RollingHorizonController
from courier_batching.scenario import StreamSpec
from courier_batching.spatial_demand import generate_spatial_demand

CLOSING = 20
PILOT_SEEDS = tuple(range(100, 105))
SEEDS = tuple(range(1000, 1010))
PATTERNS = ('uniform', 'hotspot', 'moving_peak')
LEVELS = {'low': .7, 'medium': 1.0, 'high': 1.3}
WEIGHTS = CostWeights()
CONFIGS = tuple((p, pair) for p in 'ABCDE' for pair in (False, True))


def demand(network, rate, seed, pattern):
    return generate_spatial_demand(StreamSpec(intensity_per_hour=rate,
        horizon_min=CLOSING, seed=seed, area_half_side_km=2,
        deadline_slack_min=30, courier_count=4, speed_km_per_min=.5), network, pattern)


def run_one(network, day, policy, pairs, pilots, service_minutes):
    """Return a run record, including partial logs if simulation fails."""
    dispatcher = NetworkCpSatDispatcher(network, day.orders, day.pickup_store_ids,
        weights=WEIGHTS, pickup_policy='nearest' if policy == 'A' else 'flexible',
        return_policy='original' if policy in 'AB' else 'nearest', allow_pairs=pairs)
    forecast = GammaPoissonForecast(network, pilots, closing_min=CLOSING,
        time_bucket_min=5, prior_minutes=30, fallback_rate=.01) if policy == 'E' else None
    flow = MinCostFlowRelocation(network, coverage_reward=1, minimum_benefit=.1) if policy in 'DE' else None
    estimator = FleetTargetEstimator(network, service_minutes=service_minutes, orders_per_trip=1) if flow else None
    timings, snapshots, forecasts, trip_log = [], [], [], []
    def timed(stage, fn):
        if fn is None:
            return None
        def call(*args):
            start = time.perf_counter()
            try:
                value = fn(*args)
                if stage == 'forecast':
                    forecasts.append((args[0].time_min, value))
                return value
            finally:
                timings.append({'time_min': args[0].time_min, 'stage': stage, 'seconds': time.perf_counter()-start})
        return call
    controller = RollingHorizonController(network, day, closing_min=CLOSING,
        dispatcher=timed('dispatch', dispatcher), forecast=timed('forecast', forecast),
        target_estimator=timed('targets', estimator), relocation=timed('relocation', flow),
        lookahead_min=15, bucket_min=5)
    zone_by_order = dict(zip((o.order_id for o in day.orders), day.zone_ids, strict=True))
    def observe(view):
        queue = Counter(zone_by_order[o.order_id] for o in view.ready_orders)
        idle = Counter(s for _, s in view.idle_couriers)
        busy = Counter(s for _, _, s in view.scheduled_returns)
        snapshots.append({'time_min': view.time_min,
                          'queue': {s.store_id: queue[s.store_id] for s in network.stores},
                          'idle_by_store': {s.store_id: idle[s.store_id] for s in network.stores},
                          'busy_by_destination': {s.store_id: busy[s.store_id] for s in network.stores}})
        start = time.perf_counter()
        try:
            return controller(view)
        finally:
            timings.append({'time_min': view.time_min, 'stage': 'total', 'seconds': time.perf_counter()-start})
    record = {'policy': policy, 'pairing': pairs, 'status': 'failed', 'snapshots': snapshots,
              'timings': timings, 'dispatch_statuses': dispatcher.decisions,
              'flow_statuses': flow.statuses if flow else [], 'forecast_errors': [],
              'trip_log': trip_log}
    try:
        result = simulate_network(network, day, observe, max_time_min=1000, decision_horizon_min=CLOSING,
                                  trip_observer=lambda trip: trip_log.append(asdict(trip)))
        if any(d.fallback or d.status_name not in ('OPTIMAL', 'FEASIBLE', 'SKIPPED') for d in dispatcher.decisions):
            raise RuntimeError('dispatch solver failed or used a fallback')
        if flow and any(status not in ('Status.OPTIMAL', 'SKIPPED_NO_TARGETS', 'SKIPPED_NO_SUPPLY') for _, status in flow.statuses):
            raise RuntimeError('relocation solver failed')
        components = {'with_orders_km': 0., 'empty_return_km': 0., 'relocation_km': 0.}
        total = 0.
        for trip in result.trips:
            for leg in trip.legs:
                distance = (leg.arrival_min-leg.depart_min)*network.speed_km_per_min
                total += distance
                key = 'relocation_km' if not trip.order_ids else ('empty_return_km' if leg.empty else 'with_orders_km')
                components[key] += distance
        if not math.isclose(sum(components.values()), total, rel_tol=1e-10, abs_tol=1e-10):
            raise AssertionError('mileage components do not sum to total')
        order_by_id = {order.order_id: order for order in day.orders}
        deliveries = {}
        for trip in result.trips:
            leg_orders = tuple(leg.destination[1] for leg in trip.legs if leg.destination[0] == 'order')
            if leg_orders != trip.order_ids:
                raise ValueError('trip orders do not match delivery legs')
            for leg in trip.legs:
                if leg.destination[0] == 'order':
                    order_id = leg.destination[1]
                    if order_id not in order_by_id or order_id in deliveries:
                        raise ValueError('unknown or duplicate delivery')
                    order = order_by_id[order_id]
                    if leg.arrival_min < order.ready_min:
                        raise ValueError('delivery before readiness')
                    deliveries[order_id] = {'order_id': order_id,
                        'ready_min': order.ready_min, 'deadline_min': order.deadline_min,
                        'delivery_min': leg.arrival_min, 'courier_id': trip.courier_id,
                        'delivery_time_min': leg.arrival_min - order.ready_min,
                        'late': leg.arrival_min > order.deadline_min}
        if set(deliveries) != set(order_by_id):
            raise ValueError('not every order was delivered exactly once')
        delivery_records = [deliveries[order_id] for order_id in sorted(deliveries)]
        durations = sorted(d['delivery_time_min'] for d in delivery_records)
        # Linear interpolation at rank (n-1)*0.95, matching numpy's default.
        rank = .95 * (len(durations) - 1) if durations else 0
        lower = math.floor(rank)
        p95 = (durations[lower] + (rank-lower) *
               (durations[math.ceil(rank)]-durations[lower])) if durations else None
        metrics = {'late_fraction': sum(d['late'] for d in delivery_records) / len(durations) if durations else None,
                   'mean_delivery_min': statistics.mean(durations) if durations else None,
                   'p95_delivery_min': p95}
        record.update(status='completed', deliveries=delivery_records, metrics=metrics,
                      mileage_km=components, total_mileage_km=total,
                      end_min=result.end_min, trips=len(result.trips), orders=len(day.orders))
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
    for tick, predictions in forecasts:
        for zone, values in predictions:
            for i, prediction in enumerate(values):
                start, end = tick+i*5, min(tick+(i+1)*5, CLOSING)
                actual = sum(start <= o.ready_min < end and z == zone for o, z in zip(day.orders, day.zone_ids, strict=True))
                record['forecast_errors'].append({'time_min': tick, 'zone': zone, 'bucket': i,
                    'predicted': prediction, 'actual': actual, 'error': prediction-actual})
    record['target_log'] = [{'time_min': tick, **asdict(targets)}
                            for tick, targets in controller.target_log]
    record['recovery_moves'] = [{'time_min': tick, **asdict(action)}
                                for tick, action in controller.recovery_moves]
    record['dispatch_statuses'] = [asdict(x) for x in dispatcher.decisions]
    return record


def experiment():
    network = pilot_store_network()
    # Saturated pilots use singles and original returns; durations include tick rounding.
    durations = []
    for seed in PILOT_SEEDS:
        day = demand(network, 120, seed, 'uniform')
        dispatcher = NetworkCpSatDispatcher(network, day.orders, day.pickup_store_ids,
                                             pickup_policy='nearest', allow_pairs=False)
        result = simulate_network(network, day, dispatcher, decision_horizon_min=CLOSING)
        durations.extend(max(1, math.ceil(t.legs[-1].arrival_min)-int(t.legs[0].depart_min)) for t in result.trips)
    service = sum(durations)/len(durations)
    capacity = 4*60/service
    result = {'settings': {'closing_min': CLOSING, 'pilot_seeds': PILOT_SEEDS,
        'evaluation_seeds': SEEDS, 'patterns': PATTERNS, 'load_factors': LEVELS,
        'capacity_orders_per_hour': capacity, 'pilot_minutes_per_order': service,
        'weights': asdict(WEIGHTS), 'forecast': {'bucket_min': 5, 'prior_minutes': 30, 'fallback_rate': .01},
        'lookahead_min': 15, 'minimum_benefit': .1, 'coverage_reward': 1,
        'network': asdict(network), 'configurations': CONFIGS}, 'runs': []}
    for pattern in PATTERNS:
        for level, factor in LEVELS.items():
            rate = capacity*factor
            pilots = [demand(network, rate, seed, pattern) for seed in PILOT_SEEDS]
            for seed in SEEDS:
                day = demand(network, rate, seed, pattern)
                fingerprint = hashlib.sha256(json.dumps(asdict(day), sort_keys=True).encode()).hexdigest()
                for policy, pairs in CONFIGS:
                    run = run_one(network, day, policy, pairs, pilots, service)
                    run.update(pattern=pattern, load=level, rate_per_hour=rate, seed=seed, input_sha256=fingerprint)
                    result['runs'].append(run)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('matched-runs.json'))
    args = parser.parse_args()
    data = experiment()
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False)+'\n')
    print(f"Wrote {len(data['runs'])} runs to {args.output}; failures: "
          f"{sum(r['status'] != 'completed' for r in data['runs'])}")


if __name__ == '__main__':
    main()
