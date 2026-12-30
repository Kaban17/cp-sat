"""Time-expanded minimum-cost flow relocation policy."""

import logging
import math
from collections import Counter, defaultdict

from ortools.graph.python import min_cost_flow

from courier_batching.network_simulation import NetworkAction

logger = logging.getLogger(__name__)


class MinCostFlowRelocation:
    """Plan coverage at bucket boundaries; execute only idle couriers' first moves.

    Costs use thousandths of a distance unit. Coverage rewards are per occupied
    target slot per bucket. The threshold is an additional cost for moving now.
    Fractional targets are rounded up to whole courier slots.
    """

    def __init__(self, network, *, coverage_reward=1.0, minimum_benefit=0.1):
        if not all(
            math.isfinite(x) and x >= 0 for x in (coverage_reward, minimum_benefit)
        ):
            raise ValueError("cost parameters must be finite and nonnegative")
        self.network = network
        self.reward = round(1000 * coverage_reward)
        self.threshold = round(1000 * minimum_benefit)
        self.statuses = []

    def __call__(self, projection):
        if projection.fleet_targets is None:
            self.statuses.append((projection.time_min, "SKIPPED_NO_TARGETS"))
            return ()
        stores = {s.store_id: s for s in self.network.stores}
        supply = dict(projection.supply)
        targets = dict(projection.fleet_targets.target)
        n = len(next(iter(supply.values()), ()))
        idle = defaultdict(list)
        for courier, store in sorted(projection.idle_couriers):
            idle[store].append(courier)
        total = sum(v[-1] for v in supply.values()) if n else 0
        if not total:
            self.statuses.append((projection.time_min, "SKIPPED_NO_SUPPLY"))
            return ()
        solver = min_cost_flow.SimpleMinCostFlow()
        nodes = {
            (s, b, side): i
            for i, (s, b, side) in enumerate(
                (s, b, side)
                for b in range(n + 1)
                for s in sorted(stores)
                for side in (0, 1)
            )
        }
        sink = len(nodes)
        moves = []
        for s in sorted(stores):
            previous = len(idle[s])
            solver.set_node_supply(nodes[s, 0, 0], previous)
            for b in range(1, n + 1):
                current = supply[s][b - 1]
                solver.set_node_supply(nodes[s, b, 0], current - previous)
                previous = current
            for b in range(n + 1):
                a, z = nodes[s, b, 0], nodes[s, b, 1]
                slots = (
                    min(total, max(0, math.ceil(targets.get(s, (0,) * n)[b - 1])))
                    if b
                    else 0
                )
                if slots:
                    solver.add_arc_with_capacity_and_unit_cost(
                        a, z, slots, -self.reward
                    )
                solver.add_arc_with_capacity_and_unit_cost(a, z, total, 0)
                if b == n:
                    solver.add_arc_with_capacity_and_unit_cost(z, sink, total, 0)
                    continue
                solver.add_arc_with_capacity_and_unit_cost(
                    z, nodes[s, b + 1, 0], total, 0
                )
                for dest in sorted(stores):
                    if dest == s:
                        continue
                    distance = math.hypot(
                        stores[s].x_km - stores[dest].x_km,
                        stores[s].y_km - stores[dest].y_km,
                    )
                    duration = max(
                        1,
                        math.ceil(
                            distance
                            / self.network.speed_km_per_min
                            / projection.bucket_min
                        ),
                    )
                    if b + duration <= n:
                        arc = solver.add_arc_with_capacity_and_unit_cost(
                            z,
                            nodes[dest, b + duration, 0],
                            total,
                            round(distance * 1000) + (self.threshold if b == 0 else 0),
                        )
                        if b == 0:
                            moves.append((arc, s, dest))
        solver.set_node_supply(sink, -total)
        status = solver.solve()
        self.statuses.append((projection.time_min, str(status)))
        if status != solver.OPTIMAL:
            logger.warning("Relocation min-cost flow failed with status %s", status)
            return ()
        result = []
        for arc, origin, dest in moves:
            for _ in range(solver.flow(arc)):
                courier = idle[origin].pop(0)
                result.append(
                    (
                        projection.time_min,
                        NetworkAction(
                            courier_id=courier,
                            pickup_store_id=origin,
                            destination_store_id=dest,
                        ),
                    )
                )
        return tuple(result)
