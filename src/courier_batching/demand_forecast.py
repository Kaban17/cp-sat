"""Gamma–Poisson arrival forecasts for a single operating day.

Pilot days are separate from the day being forecast. Buckets start at minute
zero and closing is exclusive. A new forecaster must be created for each day.
"""

import math
from collections import Counter

from courier_batching.spatial_demand import demand_zones


class GammaPoissonForecast:
    def __init__(
        self,
        network,
        pilot_days,
        *,
        closing_min,
        time_bucket_min,
        prior_minutes=30,
        fallback_rate=0.01,
    ):
        if (
            not math.isfinite(closing_min)
            or closing_min <= 0
            or not math.isfinite(time_bucket_min)
            or time_bucket_min <= 0
            or not math.isfinite(prior_minutes)
            or prior_minutes <= 0
            or not math.isfinite(fallback_rate)
            or fallback_rate <= 0
        ):
            raise ValueError(
                "closing, bucket width, prior exposure and fallback rate must be positive"
            )
        self.network = network
        self.closing_min = closing_min
        self.time_bucket_min = time_bucket_min
        self.zones = tuple(sorted(s.store_id for s in network.stores))
        self.beta = prior_minutes
        self.counts = Counter()
        self.seen = set()
        self.last_tick = 0
        days = tuple(pilot_days)
        pilot_counts = Counter()
        for day in days:
            for order, zone in zip(day.orders, day.zone_ids, strict=True):
                if 0 <= order.ready_min < closing_min:
                    pilot_counts[zone, int(order.ready_min // time_bucket_min)] += 1
        self.alpha = {}
        for zone in self.zones:
            for bucket in range(math.ceil(closing_min / time_bucket_min)):
                duration = min(time_bucket_min, closing_min - bucket * time_bucket_min)
                # A positive fallback also supplies a proper prior for empty pilots.
                rate = (pilot_counts[zone, bucket] + fallback_rate * prior_minutes) / (
                    len(days) * duration + prior_minutes
                )
                self.alpha[zone, bucket] = rate * prior_minutes

    def __call__(self, view, buckets, width):
        if view.time_min < self.last_tick:
            raise ValueError("forecast ticks must be nondecreasing")
        self.last_tick = view.time_min
        zones = demand_zones(self.network, view.ready_orders, view.pickup_store_ids)
        for order, zone in zip(view.ready_orders, zones, strict=True):
            if (
                order.order_id not in self.seen
                and 0 <= order.ready_min <= view.time_min
                and order.ready_min < self.closing_min
            ):
                self.seen.add(order.order_id)
                self.counts[zone, int(order.ready_min // self.time_bucket_min)] += 1
        result = []
        for zone in self.zones:
            predictions = []
            for i in range(buckets):
                start = view.time_min + i * width
                end = min(start + width, self.closing_min)
                total = 0.0
                while start < end:
                    bucket = int(start // self.time_bucket_min)
                    boundary = min(end, (bucket + 1) * self.time_bucket_min)
                    exposure = max(
                        0,
                        min(
                            view.time_min,
                            (bucket + 1) * self.time_bucket_min,
                            self.closing_min,
                        )
                        - bucket * self.time_bucket_min,
                    )
                    total += (
                        (boundary - start)
                        * (self.alpha[zone, bucket] + self.counts[zone, bucket])
                        / (self.beta + exposure)
                    )
                    start = boundary
                predictions.append(total)
            result.append((zone, tuple(predictions)))
        return tuple(result)
