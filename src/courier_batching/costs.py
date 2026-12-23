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
        for name in ('distance', 'lateness', 'waiting_age', 'deadline_pressure'):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f'{name} must be a nonnegative integer')
        if not (self.waiting_age or self.deadline_pressure):
            raise ValueError('at least one waiting weight must be positive')


@dataclass(frozen=True, kw_only=True)
class RouteCandidate:
    """One trip through ready orders, in visit order, returning to the store."""

    order_ids: tuple[int, ...]
    distance_km: float
    arrivals_min: tuple[float, ...]
    lateness_min: tuple[float, ...]
    cost: int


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
        raise TypeError('scenario must be a Scenario')
    if not isinstance(weights, CostWeights):
        raise TypeError('weights must be CostWeights')
    # Indexed on later ticks. The full location matrix is not rebuilt.
    distance_km_matrix = distance_matrix_km(scenario)
    orders_by_id = {order.order_id: order for order in scenario.orders}
    index_by_id = {
        order.order_id: index for index, order in enumerate(scenario.orders, start=1)
    }
    speed_km_per_min = scenario.speed_km_per_min

    def evaluate(view: DispatchView, *, allow_pairs: bool = True) -> DispatchCosts:
        if not isinstance(view, DispatchView):
            raise TypeError('view must be a DispatchView')
        if type(allow_pairs) is not bool:
            raise TypeError('allow_pairs must be a bool')
        ready = tuple(view.ready_orders)
        for order in ready:
            if orders_by_id.get(order.order_id) != order:
                raise ValueError('ready order does not belong to scenario')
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
            waiting_cost(order, single) for order, single in zip(ready, singles, strict=True)
        )
        return DispatchCosts(candidates=tuple(candidates), waiting_costs=waits)

    return evaluate
