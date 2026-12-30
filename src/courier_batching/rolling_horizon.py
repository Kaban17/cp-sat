"""Rolling-horizon dispatch with injectable demand and relocation policies."""

import math
from dataclasses import dataclass

from courier_batching.network_cp_sat import NetworkCpSatDispatcher
from courier_batching.network_simulation import (
    NetworkAction,
    NetworkView,
    simulate_network,
)


@dataclass(frozen=True)
class Projection:
    time_min: int
    bucket_min: int
    # Cumulative couriers available at each store at bucket boundaries.
    supply: tuple[tuple[int, tuple[int, ...]], ...]
    idle_couriers: tuple[tuple[int, int], ...]
    forecast: object
    fleet_targets: object = None


class RollingHorizonController:
    """Commit dispatches before asking an injected relocation policy for moves.

    Forecast receives the current view, bucket count and width; relocation receives
    a Projection and yields (departure_min, NetworkAction) pairs. Only departures
    at the current tick are executed. Neither callback receives future orders.
    """

    def __init__(
        self,
        network,
        demand,
        *,
        closing_min,
        forecast=None,
        relocation=None,
        target_estimator=None,
        dispatcher=None,
        lookahead_min=15,
        bucket_min=5,
    ):
        if not isinstance(closing_min, int) or closing_min < 0:
            raise ValueError("closing_min must be a nonnegative integer")
        if (
            not isinstance(lookahead_min, int)
            or not isinstance(bucket_min, int)
            or bucket_min <= 0
            or lookahead_min <= 0
            or lookahead_min % bucket_min
        ):
            raise ValueError("lookahead must be a positive multiple of bucket width")
        self.network = network
        self.closing_min = closing_min
        self.forecast = forecast
        self.relocation = relocation
        self.target_estimator = target_estimator
        self.target_log = []
        self.bucket_min = bucket_min
        self.buckets = lookahead_min // bucket_min
        self.dispatcher = dispatcher or NetworkCpSatDispatcher(
            network, demand.orders, demand.pickup_store_ids
        )
        self.recovery_moves = []
        self._stores = {s.store_id: s for s in network.stores}

    def __call__(self, view):
        actions = tuple(self.dispatcher(view))
        used = {a.courier_id for a in actions}
        idle = tuple((c, s) for c, s in view.idle_couriers if c not in used)
        returns = list(view.scheduled_returns)
        orders = {o.order_id: o for o in view.ready_orders}
        for action in actions:
            pos = self._stores[action.pickup_store_id]
            arrival = float(view.time_min)
            for order_id in action.order_ids:
                target = orders[order_id]
                arrival += (
                    math.hypot(pos.x_km - target.x_km, pos.y_km - target.y_km)
                    / self.network.speed_km_per_min
                )
                pos = target
            target = self._stores[action.destination_store_id]
            arrival += (
                math.hypot(pos.x_km - target.x_km, pos.y_km - target.y_km)
                / self.network.speed_km_per_min
            )
            returns.append((action.courier_id, arrival, action.destination_store_id))
        if view.time_min >= self.closing_min:
            assigned = {i for a in actions for i in a.order_ids}
            remaining = [
                (o, p)
                for o, p in zip(view.ready_orders, view.pickup_store_ids, strict=True)
                if o.order_id not in assigned
            ]
            moves = []
            # Send at most one courier per currently unserved pickup area.
            for _, eligible in remaining:
                if any(s in eligible for _, s in idle) or any(
                    s in eligible for _, _, s in returns
                ):
                    continue
                if not idle:
                    break
                c, origin = idle[0]
                dest = min(
                    eligible,
                    key=lambda s: (
                        math.hypot(
                            self._stores[origin].x_km - self._stores[s].x_km,
                            self._stores[origin].y_km - self._stores[s].y_km,
                        ),
                        s,
                    ),
                )
                move = NetworkAction(
                    courier_id=c, pickup_store_id=origin, destination_store_id=dest
                )
                moves.append(move)
                self.recovery_moves.append((view.time_min, move))
                idle = idle[1:]
                returns.append((c, float("inf"), dest))
            return actions + tuple(moves)
        forecast = (
            self.forecast(view, self.buckets, self.bucket_min)
            if self.forecast
            else None
        )
        if self.relocation is None and self.target_estimator is None:
            return actions
        supply = tuple(
            (
                s,
                tuple(
                    sum(store == s for _, store in idle)
                    + sum(
                        dest == s
                        and arrival <= view.time_min + (b + 1) * self.bucket_min
                        for _, arrival, dest in returns
                    )
                    for b in range(self.buckets)
                ),
            )
            for s in sorted(self._stores)
        )
        assigned = {i for a in actions for i in a.order_ids}
        remaining = [
            (o, p)
            for o, p in zip(view.ready_orders, view.pickup_store_ids, strict=True)
            if o.order_id not in assigned
        ]
        target_view = NetworkView(
            view.time_min,
            tuple(o for o, _ in remaining),
            tuple(p for _, p in remaining),
            idle,
        )
        targets = (
            self.target_estimator(
                target_view, returns, forecast, self.buckets, self.bucket_min
            )
            if self.target_estimator
            else None
        )
        if targets is not None:
            self.target_log.append((view.time_min, targets))
        projection = Projection(
            view.time_min, self.bucket_min, supply, idle, forecast, targets
        )
        if self.relocation is None:
            return actions
        moves = tuple(
            a
            for departure, a in self.relocation(projection)
            if departure == view.time_min
        )
        if any(a.order_ids for a in moves):
            raise ValueError("relocation actions must be empty")
        return actions + moves


def simulate_rolling_horizon(
    network, demand, *, closing_min, max_time_min=10000, **kwargs
):
    controller = RollingHorizonController(
        network, demand, closing_min=closing_min, **kwargs
    )
    return simulate_network(
        network,
        demand,
        controller,
        max_time_min=max_time_min,
        decision_horizon_min=closing_min,
    )
