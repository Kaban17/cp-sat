"""Minimum-cost single-order dispatch with waiting and idle choices.

Waiting costs include projected lateness after one more minute in the queue.
The distance portion grows from zero to the full round-trip cost over the
first minute. After that, the default age penalty makes dispatch cheaper
than waiting whenever a spare courier is available. Those costs come from
``courier_batching.costs`` so a later pair solver can share them.
"""

from collections.abc import Callable

from courier_batching.costs import CostWeights, make_dispatch_costs
from courier_batching.scenario import Scenario
from courier_batching.simulation import Assignment, DispatchView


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
    price = make_dispatch_costs(scenario, weights=weights)

    def dispatch(view: DispatchView) -> tuple[Assignment, ...]:
        couriers = view.available_courier_ids
        if not couriers or not view.ready_orders:
            return ()
        priced = price(view, allow_pairs=False)
        trip_costs = [candidate.cost for candidate in priced.candidates]
        wait_costs = list(priced.waiting_costs)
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
