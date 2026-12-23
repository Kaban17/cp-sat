"""Minimum-cost single-order dispatch with explicit waiting and idle choices.

Costs are integer thousandths of weighted kilometers/minutes. Waiting includes unavoidable direct lateness, an age-dependent trip cost,
and age and deadline pressure. This prevents overdue orders from being deferred indefinitely. The
positive default age weight dispatches ready orders within one decision tick
when a courier is free, compatible with the simulator's default limit.
"""

from dataclasses import dataclass
import math

from courier_batching.scenario import Scenario
from courier_batching.simulation import Assignment, DispatchView


@dataclass(frozen=True, kw_only=True)
class CostWeights:
    """Integer weights per round-trip km, late minute, and waiting minute.

    Deadline pressure is max(0, 1 - remaining minutes until direct arrival),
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


def hungarian(costs: list[list[int]]) -> tuple[int, ...]:
    """Return the minimum-cost column for each row of a square integer matrix."""
    n = len(costs)
    if any(len(row) != n for row in costs):
        raise ValueError('cost matrix must be square')
    if any(type(x) is not int for row in costs for x in row):
        raise TypeError('costs must be integers')
    # Successive shortest augmenting paths with row and column potentials.
    u = [0] * (n + 1)
    v = [0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minimum = [None] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = None
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = costs[i0 - 1][j - 1] - u[i0] - v[j]
                    if minimum[j] is None or cur < minimum[j]:
                        minimum[j] = cur
                        way[j] = j0
                    if delta is None or minimum[j] < delta:
                        delta, j1 = minimum[j], j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                elif j:
                    minimum[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if not j0:
                break
    result = [0] * n
    for j in range(1, n + 1):
        result[p[j] - 1] = j - 1
    return tuple(result)


def make_hungarian_dispatcher(scenario: Scenario, *, weights: CostWeights = CostWeights()):
    """Bind a dispatcher to a scenario for use with ``simulate``.

    Each order has a waiting row and each courier an idle column. Real courier
    to order edges represent one-stop trips; dummy-to-dummy and idle costs are 0.
    Costs are rounded to the nearest thousandth after applying weights.
    """
    if not isinstance(scenario, Scenario):
        raise TypeError('scenario must be a Scenario')
    if not isinstance(weights, CostWeights):
        raise TypeError('weights must be CostWeights')
    orders = {o.order_id: o for o in scenario.orders}

    def dispatch(view: DispatchView) -> tuple[Assignment, ...]:
        m, n = len(view.available_courier_ids), len(view.ready_orders)
        trip, wait = [], []
        for order in view.ready_orders:
            if orders.get(order.order_id) != order:
                raise ValueError('ready order does not belong to scenario')
            distance = math.hypot(order.x_km - scenario.darkstore_x_km,
                                  order.y_km - scenario.darkstore_y_km)
            arrival = view.time_min + distance / scenario.speed_km_per_min
            direct = weights.distance * 2 * distance + weights.lateness * max(0, arrival - order.deadline_min)
            penalty = (weights.waiting_age * max(0, view.time_min - order.ready_min)
                       + weights.deadline_pressure * max(0, 1 + arrival - order.deadline_min))
            trip.append(round(1000 * direct))
            deferred = (weights.lateness * max(0, arrival - order.deadline_min)
                        + weights.distance * 2 * distance * min(1, max(0, view.time_min - order.ready_min)))
            wait.append(round(1000 * deferred) + round(1000 * penalty))
        matrix = [trip + [0] * m for _ in range(m)]
        matrix += [wait + [0] * m for _ in range(n)]
        columns = hungarian(matrix)
        return tuple(Assignment(courier_id=view.available_courier_ids[i],
                                order_ids=(view.ready_orders[j].order_id,))
                     for i, j in enumerate(columns[:m]) if j < n)

    return dispatch
