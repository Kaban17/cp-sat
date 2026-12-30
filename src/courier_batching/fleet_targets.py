"""Convert observed queues and arrival forecasts into bucket fleet targets."""

import math
from collections import Counter
from dataclasses import dataclass

from courier_batching.spatial_demand import demand_zones


@dataclass(frozen=True)
class FleetTargets:
    forecast: tuple
    target: tuple
    deficit: tuple
    workload: tuple
    available: tuple


class FleetTargetEstimator:
    """Estimate workload using pilot mean trip duration and mean orders per trip.

    Forecast values are expected *new* orders, excluding the current queue.
    Work remaining after each bucket is carried into the next exactly once.
    """

    def __init__(self, network, *, service_minutes, orders_per_trip):
        if not all(
            math.isfinite(x) and x > 0 for x in (service_minutes, orders_per_trip)
        ):
            raise ValueError(
                "pilot service minutes and orders per trip must be positive"
            )
        self.network = network
        self.minutes_per_order = service_minutes / orders_per_trip

    def __call__(self, view, returns, forecast, buckets, width):
        zones = tuple(sorted(s.store_id for s in self.network.stores))
        counts = Counter(
            demand_zones(self.network, view.ready_orders, view.pickup_store_ids)
        )
        predictions = dict(forecast or ())
        if set(predictions) - set(zones):
            raise ValueError("unknown forecast zone")
        forecasts, targets, deficits, workloads, availabilities = [], [], [], [], []
        for zone in zones:
            values = tuple(predictions.get(zone, (0.0,) * buckets))
            if len(values) != buckets or any(
                not math.isfinite(x) or x < 0 for x in values
            ):
                raise ValueError("invalid forecast")
            carry = counts[zone] * self.minutes_per_order
            target, deficit, workload, available = [], [], [], []
            for i, value in enumerate(values):
                start = view.time_min + i * width
                end = start + width
                capacity = width * sum(s == zone for _, s in view.idle_couriers)
                capacity += sum(
                    max(0.0, end - max(start, math.ceil(arrival)))
                    for _, arrival, dest in returns
                    if dest == zone and arrival < end
                )
                work = carry + value * self.minutes_per_order
                target.append(work / width)
                deficit.append(max(0.0, work - capacity) / width)
                workload.append(work)
                available.append(capacity)
                carry = max(0.0, work - capacity)
            forecasts.append((zone, values))
            targets.append((zone, tuple(target)))
            deficits.append((zone, tuple(deficit)))
            workloads.append((zone, tuple(workload)))
            availabilities.append((zone, tuple(available)))
        return FleetTargets(
            tuple(forecasts),
            tuple(targets),
            tuple(deficits),
            tuple(workloads),
            tuple(availabilities),
        )
