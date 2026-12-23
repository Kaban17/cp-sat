"""Minimum-cost single-order dispatch with waiting and idle choices.

Waiting costs include projected lateness after one more minute in the queue.
The distance portion grows from zero to the full round-trip cost over the
first minute. After that, the default age penalty makes dispatch cheaper
than waiting whenever a spare courier is available.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

from courier_batching.scenario import Scenario
from courier_batching.simulation import Assignment, DispatchView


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


def make_hungarian_dispatcher(
    scenario: Scenario, *, weights: CostWeights = CostWeights()
) -> Callable[[DispatchView], tuple[Assignment, ...]]:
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
        couriers = view.available_courier_ids
        if not couriers or not view.ready_orders:
            return ()

        trip_costs = []
        wait_costs = []
        for order in view.ready_orders:
            if orders.get(order.order_id) != order:
                raise ValueError("ready order does not belong to scenario")
            distance = math.hypot(
                order.x_km - scenario.darkstore_x_km,
                order.y_km - scenario.darkstore_y_km,
            )
            arrival = view.time_min + distance / scenario.speed_km_per_min
            age = max(0, view.time_min - order.ready_min)
            distance_cost = weights.distance * 2 * distance
            late_now = max(0, arrival - order.deadline_min)
            late_next = max(0, arrival + 1 - order.deadline_min)
            trip_cost = distance_cost + weights.lateness * late_now
            wait_cost = (
                distance_cost * min(1, age)
                + weights.lateness * late_next
                + weights.waiting_age * age
                + weights.deadline_pressure * late_next
            )
            trip_costs.append(round(1000 * trip_cost))
            wait_costs.append(round(1000 * wait_cost))

        idle = [0] * len(couriers)
        matrix = [trip_costs + idle for _ in couriers]
        matrix.extend(wait_costs + idle for _ in view.ready_orders)
        columns = hungarian(matrix)
        return tuple(
            Assignment(courier_id=courier, order_ids=(view.ready_orders[column].order_id,))
            for courier, column in zip(couriers, columns)
            if column < len(view.ready_orders)
        )

    return dispatch
