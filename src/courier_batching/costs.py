"""Route candidates and integer costs for one decision tick.

Single-order route costs and per-order waiting costs are the same numbers
the Hungarian dispatcher minimizes. Pair candidates add both visit orders
for every unordered pair in the ready queue. Round-trip distance includes
the return to the dark store. Lateness on a stop is the positive part of
its arrival time minus the deadline. Arrival times use the scenario travel
matrix, so they match the simulator, including times between minutes.

Weighted costs are rounded to the nearest ``COST_SCALE`` after the weights
are applied. The distance matrix is built once for the scenario and reused
at every tick. A later solver can choose among these candidates and add the
waiting cost of each ready order it leaves unassigned.
"""

from collections.abc import Callable
from dataclasses import dataclass

from courier_batching.scenario import Order, Scenario, distance_matrix_km
from courier_batching.simulation import DispatchView

COST_SCALE = 1000


@dataclass(frozen=True, kw_only=True)
class CostWeights:
    """Integer weights per round-trip km, late minute, and waiting minute.

    Deadline pressure is projected lateness for departure at the next tick,
    in minutes. Waiting age is measured from readiness. At least one of the
    waiting weights must be positive to ensure eventual dispatch.
    """

    distance: int = 1
    lateness: int = 10
    waiting_age: int = 1
    deadline_pressure: int = 1

    def __post_init__(self):
        for name in ("distance", "lateness", "waiting_age", "deadline_pressure"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if not (self.waiting_age or self.deadline_pressure):
            raise ValueError("at least one waiting weight must be positive")


@dataclass(frozen=True, kw_only=True)
class RouteCandidate:
    """One trip through ready orders, in visit order, returning to the store."""

    order_ids: tuple[int, ...]
    distance_km: float
    arrivals_min: tuple[float, ...]
    lateness_min: tuple[float, ...]
    cost: int
    pickup_store_id: int | None = None
    return_store_id: int | None = None


@dataclass(frozen=True, kw_only=True)
class DispatchCosts:
    """Candidates for one tick and the waiting penalty of each ready order.

    ``waiting_costs`` lines up with ``DispatchView.ready_orders``. Each entry
    is the penalty for leaving that order unassigned for one more minute.
    """

    candidates: tuple[RouteCandidate, ...]
    waiting_costs: tuple[int, ...]


def make_dispatch_costs(
    scenario: Scenario, *, weights: CostWeights = CostWeights()
) -> Callable[..., DispatchCosts]:
    """Bind route pricing to one scenario.

    The returned function accepts a ``DispatchView`` and ``allow_pairs``.
    Pair sequences are omitted when ``allow_pairs`` is false. Singles stay
    in ready-queue order, then each unordered pair contributes visit order
    ``(i, j)`` and ``(j, i)`` for ``i`` before ``j`` in that queue.
    """

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario must be a Scenario")
    if not isinstance(weights, CostWeights):
        raise TypeError("weights must be CostWeights")
    # Indexed on later ticks. The full location matrix is not rebuilt.
    distance_km_matrix = distance_matrix_km(scenario)
    orders_by_id = {order.order_id: order for order in scenario.orders}
    index_by_id = {
        order.order_id: index for index, order in enumerate(scenario.orders, start=1)
    }
    speed_km_per_min = scenario.speed_km_per_min

    def evaluate(view: DispatchView, *, allow_pairs: bool = True) -> DispatchCosts:
        if not isinstance(view, DispatchView):
            raise TypeError("view must be a DispatchView")
        if type(allow_pairs) is not bool:
            raise TypeError("allow_pairs must be a bool")
        ready = tuple(view.ready_orders)
        for order in ready:
            if orders_by_id.get(order.order_id) != order:
                raise ValueError("ready order does not belong to scenario")
        time_min = view.time_min

        def route(order_ids: tuple[int, ...]) -> RouteCandidate:
            clock_min = float(time_min)
            distance_km = 0.0
            previous = 0
            arrivals: list[float] = []
            for order_id in order_ids:
                index = index_by_id[order_id]
                leg_km = float(distance_km_matrix[previous, index])
                distance_km += leg_km
                clock_min += leg_km / speed_km_per_min
                arrivals.append(clock_min)
                previous = index
            distance_km += float(distance_km_matrix[previous, 0])
            lateness = tuple(
                max(0, arrival_min - orders_by_id[order_id].deadline_min)
                for arrival_min, order_id in zip(arrivals, order_ids, strict=True)
            )
            raw_cost = weights.distance * distance_km + weights.lateness * sum(lateness)
            return RouteCandidate(
                order_ids=order_ids,
                distance_km=distance_km,
                arrivals_min=tuple(arrivals),
                lateness_min=lateness,
                cost=round(COST_SCALE * raw_cost),
            )

        def waiting_cost(order: Order, single: RouteCandidate) -> int:
            # Distance ramps from 0 to the full round trip over the first minute.
            age_min = max(0, time_min - order.ready_min)
            distance_cost = weights.distance * single.distance_km
            late_next_min = max(0, single.arrivals_min[0] + 1 - order.deadline_min)
            raw_cost = (
                distance_cost * min(1, age_min)
                + weights.lateness * late_next_min
                + weights.waiting_age * age_min
                + weights.deadline_pressure * late_next_min
            )
            return round(COST_SCALE * raw_cost)

        singles = [route((order.order_id,)) for order in ready]
        candidates = list(singles)
        if allow_pairs:
            for left in range(len(ready)):
                for right in range(left + 1, len(ready)):
                    first_id = ready[left].order_id
                    second_id = ready[right].order_id
                    candidates.append(route((first_id, second_id)))
                    candidates.append(route((second_id, first_id)))
        waits = tuple(
            waiting_cost(order, single)
            for order, single in zip(ready, singles, strict=True)
        )
        return DispatchCosts(candidates=tuple(candidates), waiting_costs=waits)

    return evaluate


def make_network_dispatch_costs(
    network,
    orders,
    pickup_store_ids,
    *,
    weights=CostWeights(),
    pickup_policy="flexible",
    return_policy="original",
    max_pickup_stores=None,
):
    """Bind network pricing. Limits apply per order before intersecting pair pickups.

    Nearest ties use the lowest store ID. Waiting penalties use the nearest
    eligible pickup, regardless of current idle capacity.
    """
    from courier_batching.network import (
        StoreNetwork,
        network_distance_matrix_km,
        validate_pickup_stores,
    )
    from courier_batching.network_simulation import NetworkView

    if not isinstance(network, StoreNetwork) or not isinstance(weights, CostWeights):
        raise TypeError("network and weights must be StoreNetwork and CostWeights")
    orders = tuple(orders)
    pickups = validate_pickup_stores(network, orders, pickup_store_ids)
    if pickup_policy not in ("nearest", "flexible"):
        raise ValueError("unknown pickup policy")
    if return_policy not in ("original", "nearest"):
        raise ValueError("unknown return policy")
    if max_pickup_stores is not None and (
        type(max_pickup_stores) is not int or max_pickup_stores < 1
    ):
        raise ValueError("max_pickup_stores must be a positive integer")
    matrix = network_distance_matrix_km(network, orders)
    store_ids = tuple(s.store_id for s in network.stores)
    store_index = {s: i for i, s in enumerate(store_ids)}
    order_index = {o.order_id: len(store_ids) + i for i, o in enumerate(orders)}
    order_map = {o.order_id: o for o in orders}
    eligible = {}
    for order, ids in zip(orders, pickups, strict=True):
        ranked = sorted(
            ids, key=lambda s: (matrix[order_index[order.order_id], store_index[s]], s)
        )
        limit = 1 if pickup_policy == "nearest" else max_pickup_stores
        eligible[order.order_id] = tuple(ranked[:limit])

    def evaluate(view, *, allow_pairs=True):
        if not isinstance(view, NetworkView):
            raise TypeError("view must be a NetworkView")
        if type(allow_pairs) is not bool:
            raise TypeError("allow_pairs must be a bool")
        ready = tuple(view.ready_orders)
        for order, ids in zip(ready, view.pickup_store_ids, strict=True):
            if order_map.get(order.order_id) != order or set(ids) != set(
                pickups[order_index[order.order_id] - len(store_ids)]
            ):
                raise ValueError("ready order or pickup stores do not match demand")
        idle_stores = {store for _, store in view.idle_couriers}

        def route(ids, origin):
            previous = store_index[origin]
            distance = 0.0
            clock = float(view.time_min)
            arrivals = []
            for order_id in ids:
                index = order_index[order_id]
                leg = float(matrix[previous, index])
                distance += leg
                clock += leg / network.speed_km_per_min
                arrivals.append(clock)
                previous = index
            destination = (
                origin
                if return_policy == "original"
                else min(store_ids, key=lambda s: (matrix[previous, store_index[s]], s))
            )
            distance += float(matrix[previous, store_index[destination]])
            late = tuple(
                max(0, t - order_map[i].deadline_min)
                for t, i in zip(arrivals, ids, strict=True)
            )
            return RouteCandidate(
                order_ids=ids,
                distance_km=distance,
                arrivals_min=tuple(arrivals),
                lateness_min=late,
                cost=round(
                    COST_SCALE
                    * (weights.distance * distance + weights.lateness * sum(late))
                ),
                pickup_store_id=origin,
                return_store_id=destination,
            )

        candidates = []
        for origin in store_ids:
            if origin not in idle_stores:
                continue
            available = [o for o in ready if origin in eligible[o.order_id]]
            candidates.extend(route((o.order_id,), origin) for o in available)
            if allow_pairs:
                for i, left in enumerate(available):
                    for right in available[i + 1 :]:
                        candidates.append(
                            route((left.order_id, right.order_id), origin)
                        )
                        candidates.append(
                            route((right.order_id, left.order_id), origin)
                        )
        waits = []
        for order in ready:
            single = route((order.order_id,), eligible[order.order_id][0])
            # Use a direct round trip as the common reference for every return policy.
            reference_distance = 2 * float(
                matrix[
                    order_index[order.order_id],
                    store_index[eligible[order.order_id][0]],
                ]
            )
            age = max(0, view.time_min - order.ready_min)
            late = max(0, single.arrivals_min[0] + 1 - order.deadline_min)
            waits.append(
                round(
                    COST_SCALE
                    * (
                        weights.distance * reference_distance * min(1, age)
                        + weights.lateness * late
                        + weights.waiting_age * age
                        + weights.deadline_pressure * late
                    )
                )
            )
        return DispatchCosts(candidates=tuple(candidates), waiting_costs=tuple(waits))

    return evaluate
