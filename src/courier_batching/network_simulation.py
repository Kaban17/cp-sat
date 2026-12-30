"""Minute-by-minute execution of committed trips on a store network.

The dispatcher sees only currently ready, unassigned orders. Its decisions are
validated together, then committed through their final store arrival. The time
limit bounds dispatch decisions, not travel already committed.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from courier_batching.network import StoreNetwork, validate_pickup_stores
from courier_batching.scenario import Order, _as_int
from courier_batching.simulation import SimulationError
from courier_batching.spatial_demand import SpatialDemand


@dataclass(frozen=True, kw_only=True)
class NetworkAction:
    courier_id: int
    pickup_store_id: int
    destination_store_id: int
    order_ids: tuple[int, ...] = ()

    def __post_init__(self):
        for name in ("courier_id", "pickup_store_id", "destination_store_id"):
            object.__setattr__(self, name, _as_int(name, getattr(self, name)))
        if isinstance(self.order_ids, (str, bytes)) or not isinstance(
            self.order_ids, Sequence
        ):
            raise TypeError("order_ids must be a sequence")
        ids = tuple(_as_int("order_id", i) for i in self.order_ids)
        if len(ids) > 2 or len(set(ids)) != len(ids):
            raise ValueError("a trip may visit at most two distinct orders")
        object.__setattr__(self, "order_ids", ids)


@dataclass(frozen=True)
class NetworkView:
    time_min: int
    ready_orders: tuple[Order, ...]
    pickup_store_ids: tuple[tuple[int, ...], ...]
    idle_couriers: tuple[tuple[int, int], ...]
    scheduled_returns: tuple[tuple[int, float, int], ...] = ()


@dataclass(frozen=True)
class Leg:
    origin: tuple[str, int]
    destination: tuple[str, int]
    depart_min: float
    arrival_min: float
    empty: bool


@dataclass(frozen=True)
class NetworkTrip:
    courier_id: int
    legs: tuple[Leg, ...]
    order_ids: tuple[int, ...]
    destination_store_id: int


@dataclass(frozen=True)
class NetworkResult:
    trips: tuple[NetworkTrip, ...]
    final_locations: tuple[tuple[int, int], ...]
    end_min: int


def simulate_network(
    network: StoreNetwork,
    demand: SpatialDemand,
    dispatcher: Callable[[NetworkView], Sequence[NetworkAction]],
    *,
    max_time_min: int = 10000,
    decision_horizon_min: int = 0,
    trip_observer: Callable[[NetworkTrip], None] | None = None,
) -> NetworkResult:
    """Run until all orders are assigned and all committed trips have arrived.

    Empty actions relocate between distinct stores. The dispatcher is called
    every tick while work remains, including when the ready queue is empty.
    The optional observer receives each committed trip, including scheduled
    future legs; it does not imply those legs completed if the run fails.
    """
    if not isinstance(network, StoreNetwork) or not isinstance(demand, SpatialDemand):
        raise TypeError("network and demand must be StoreNetwork and SpatialDemand")
    if not callable(dispatcher):
        raise TypeError("dispatcher must be callable")
    limit = _as_int("max_time_min", max_time_min)
    if limit < 0:
        raise ValueError("max_time_min must be nonnegative")
    horizon = _as_int("decision_horizon_min", decision_horizon_min)
    if horizon < 0:
        raise ValueError("decision_horizon_min must be nonnegative")
    pickups = validate_pickup_stores(network, demand.orders, demand.pickup_store_ids)
    orders = {o.order_id: o for o in demand.orders}
    eligible = dict(zip(orders, pickups, strict=True))
    stores = {s.store_id: s for s in network.stores}
    idle = {c.courier_id: c.start_store_id for c in network.couriers}
    if orders and not idle:
        raise SimulationError("orders require at least one courier")
    busy: dict[int, tuple[float, int]] = {}
    remaining = set(orders)
    trips: list[NetworkTrip] = []
    tick = 0
    while remaining or busy or tick < horizon:
        for courier, (arrival, dest) in tuple(busy.items()):
            if arrival <= tick:
                idle[courier] = dest
                del busy[courier]
        if not remaining and tick >= horizon:
            if busy:
                tick = math.ceil(max(arrival for arrival, _ in busy.values()))
                continue
            break
        if tick > limit:
            raise SimulationError(
                "orders remain unassigned after the dispatch time limit"
            )
        ready = tuple(
            sorted(
                (orders[i] for i in remaining if orders[i].ready_min <= tick),
                key=lambda o: (o.ready_min, o.order_id),
            )
        )
        actions = tuple(
            dispatcher(
                NetworkView(
                    tick,
                    ready,
                    tuple(eligible[o.order_id] for o in ready),
                    tuple(sorted(idle.items())),
                    tuple(
                        sorted(
                            (c, arrival, dest) for c, (arrival, dest) in busy.items()
                        )
                    ),
                )
            )
        )
        used_couriers: set[int] = set()
        used_orders: set[int] = set()
        for action in actions:
            if not isinstance(action, NetworkAction):
                raise TypeError("dispatcher must return NetworkAction values")
            c, origin, dest = (
                action.courier_id,
                action.pickup_store_id,
                action.destination_store_id,
            )
            if c in used_couriers or c not in idle or idle[c] != origin:
                raise ValueError("courier is unavailable or at a different store")
            if origin not in stores or dest not in stores:
                raise ValueError("unknown store")
            if not action.order_ids and origin == dest:
                raise ValueError("empty relocation must change stores")
            for i in action.order_ids:
                if (
                    i in used_orders
                    or i not in remaining
                    or orders[i].ready_min > tick
                    or origin not in eligible[i]
                ):
                    raise ValueError("order is unavailable or ineligible at pickup")
                used_orders.add(i)
            used_couriers.add(c)
        for action in actions:
            current = stores[action.pickup_store_id]
            origin = ("store", action.pickup_store_id)
            t = float(tick)
            legs = []
            for i in action.order_ids:
                target = orders[i]
                arrival = (
                    t
                    + math.hypot(current.x_km - target.x_km, current.y_km - target.y_km)
                    / network.speed_km_per_min
                )
                legs.append(Leg(origin, ("order", i), t, arrival, False))
                current, origin, t = target, ("order", i), arrival
            target = stores[action.destination_store_id]
            arrival = (
                t
                + math.hypot(current.x_km - target.x_km, current.y_km - target.y_km)
                / network.speed_km_per_min
            )
            legs.append(
                Leg(origin, ("store", action.destination_store_id), t, arrival, True)
            )
            trips.append(
                NetworkTrip(
                    action.courier_id,
                    tuple(legs),
                    action.order_ids,
                    action.destination_store_id,
                )
            )
            if trip_observer is not None:
                trip_observer(trips[-1])
            del idle[action.courier_id]
            busy[action.courier_id] = (arrival, action.destination_store_id)
        remaining.difference_update(used_orders)
        if remaining or tick < horizon:
            tick += 1
        elif busy:
            # No decisions remain. Release all couriers at the last arrival tick.
            tick = math.ceil(max(arrival for arrival, _ in busy.values()))
    return NetworkResult(tuple(trips), tuple(sorted(idle.items())), tick)
