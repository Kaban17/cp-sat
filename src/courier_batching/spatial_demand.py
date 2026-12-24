"""Spatial demand for a store network, independent of legacy scenario generation.

The pilot defaults use the stream's service square, a 70% hotspot mixture,
0.35 km Gaussian spread and 20 minute peak periods. The hotspot starts at
the lowest store id; the moving peak cycles through sorted store ids. Gaussian
samples are clipped to the service square. Zones are accounting labels only;
all stores remain eligible for pickup by default.
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from courier_batching.network import StoreNetwork, validate_pickup_stores
from courier_batching.scenario import MINUTES_PER_HOUR, Order, StreamSpec, _as_finite


def demand_zones(
    network: StoreNetwork,
    orders: Sequence[Order],
    pickup_store_ids: Sequence[Sequence[int]],
) -> tuple[int, ...]:
    """Assign each order to its nearest eligible store; lowest store id breaks ties."""
    pickups = validate_pickup_stores(network, orders, pickup_store_ids)
    stores = {store.store_id: store for store in network.stores}
    return tuple(
        min(
            ids,
            key=lambda i: (
                math.hypot(order.x_km - stores[i].x_km, order.y_km - stores[i].y_km),
                i,
            ),
        )
        for order, ids in zip(orders, pickups, strict=True)
    )


@dataclass(frozen=True)
class SpatialDemand:
    orders: tuple[Order, ...]
    pickup_store_ids: tuple[tuple[int, ...], ...]
    zone_ids: tuple[int, ...]

    def zone_counts(self) -> dict[int, int]:
        """Counts for zones with arrivals."""
        return dict(Counter(self.zone_ids))


def generate_spatial_demand(
    spec: StreamSpec,
    network: StoreNetwork,
    pattern: str = "uniform",
    *,
    hotspot_fraction: float = 0.7,
    hotspot_spread_km: float = 0.35,
    peak_period_min: float = 20.0,
) -> SpatialDemand:
    """Generate arrivals with identical times and deadlines across spatial patterns.

    Time, deadline slack and location use independent seeded streams. The
    horizon is exclusive. The uniform component covers the entire square.
    """
    if not isinstance(spec, StreamSpec) or not isinstance(network, StoreNetwork):
        raise TypeError("spec and network must be a StreamSpec and StoreNetwork")
    if pattern not in ("uniform", "hotspot", "moving_peak"):
        raise ValueError("unknown spatial pattern")
    fraction = _as_finite("hotspot_fraction", hotspot_fraction)
    spread = _as_finite("hotspot_spread_km", hotspot_spread_km)
    period = _as_finite("peak_period_min", peak_period_min)
    if not 0 <= fraction <= 1 or spread < 0 or period <= 0:
        raise ValueError("invalid hotspot fraction, spread or peak period")
    time_seed, location_seed, slack_seed = np.random.SeedSequence(spec.seed).spawn(3)
    times = np.random.default_rng(time_seed)
    locations = np.random.default_rng(location_seed)
    slacks = np.random.default_rng(slack_seed)
    stores = sorted(network.stores, key=lambda s: s.store_id)
    ids = tuple(s.store_id for s in stores)
    orders = []
    ready = 0.0
    low = np.array([spec.darkstore_x_km, spec.darkstore_y_km]) - spec.area_half_side_km
    high = np.array([spec.darkstore_x_km, spec.darkstore_y_km]) + spec.area_half_side_km
    if spec.intensity_per_hour > 0 and spec.horizon_min > 0:
        while True:
            ready += float(
                times.exponential(MINUTES_PER_HOUR / spec.intensity_per_hour)
            )
            if ready >= spec.horizon_min:
                break
            if pattern != "uniform" and locations.random() < fraction:
                index = (
                    0 if pattern == "hotspot" else int(ready // period) % len(stores)
                )
                store = stores[index]
                xy = np.clip(
                    locations.normal([store.x_km, store.y_km], spread), low, high
                )
            else:
                xy = locations.uniform(low, high)
            maximum = spec.deadline_slack_max_min
            slack = (
                spec.deadline_slack_min
                if maximum is None or maximum == spec.deadline_slack_min
                else float(slacks.uniform(spec.deadline_slack_min, maximum))
            )
            orders.append(
                Order(
                    order_id=len(orders) + 1,
                    x_km=float(xy[0]),
                    y_km=float(xy[1]),
                    ready_min=ready,
                    deadline_min=ready + slack,
                )
            )
    result = tuple(orders)
    pickups = tuple(ids for _ in result)
    return SpatialDemand(result, pickups, demand_zones(network, result, pickups))
