"""CP-SAT dispatch for store networks."""

from collections import defaultdict

from ortools.sat.python import cp_model

from courier_batching.costs import CostWeights, make_network_dispatch_costs
from courier_batching.cp_sat import DEFAULT_TIME_LIMIT_SEC, CpSatDecision, _time_limit
from courier_batching.network_simulation import NetworkAction, NetworkView


class NetworkCpSatDispatcher:
    def __init__(
        self,
        network,
        orders,
        pickup_store_ids,
        *,
        weights=CostWeights(),
        pickup_policy="flexible",
        return_policy="original",
        max_pickup_stores=None,
        allow_pairs=True,
        time_limit_sec=DEFAULT_TIME_LIMIT_SEC,
    ):
        if type(allow_pairs) is not bool:
            raise TypeError("allow_pairs must be a bool")
        self._price = make_network_dispatch_costs(
            network,
            orders,
            pickup_store_ids,
            weights=weights,
            pickup_policy=pickup_policy,
            return_policy=return_policy,
            max_pickup_stores=max_pickup_stores,
        )
        self._pairs = allow_pairs
        self._limit = _time_limit(time_limit_sec)
        self.decisions = []

    def __call__(self, view):
        if not isinstance(view, NetworkView):
            raise TypeError("view must be a NetworkView")
        if not view.ready_orders or not view.idle_couriers:
            self.decisions.append(
                CpSatDecision(
                    time_min=view.time_min,
                    status_name="SKIPPED",
                    fallback=False,
                    objective=None,
                    candidate_count=0,
                )
            )
            return ()
        priced = self._price(view, allow_pairs=self._pairs)
        candidates = priced.candidates
        by_order = {o.order_id: [] for o in view.ready_orders}
        by_store = defaultdict(list)
        couriers = defaultdict(list)
        for courier, store in sorted(view.idle_couriers):
            couriers[store].append(courier)
        model = cp_model.CpModel()
        chosen = [model.new_bool_var(f"route_{i}") for i in range(len(candidates))]
        for i, candidate in enumerate(candidates):
            by_store[candidate.pickup_store_id].append(i)
            for order_id in candidate.order_ids:
                by_order[order_id].append(i)
        for indexes in by_order.values():
            model.add(sum(chosen[i] for i in indexes) <= 1)
        for store, indexes in by_store.items():
            model.add(sum(chosen[i] for i in indexes) <= len(couriers[store]))
        model.minimize(
            sum(c.cost * chosen[i] for i, c in enumerate(candidates))
            + sum(
                wait * (1 - sum(chosen[i] for i in by_order[o.order_id]))
                for o, wait in zip(view.ready_orders, priced.waiting_costs, strict=True)
            )
        )
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = self._limit
        solver.parameters.num_workers = 1
        solver.parameters.random_seed = 1
        status = solver.solve(model)
        name = solver.status_name(status)
        fallback = status == cp_model.UNKNOWN
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE, cp_model.UNKNOWN):
            self.decisions.append(
                CpSatDecision(
                    time_min=view.time_min,
                    status_name=name,
                    fallback=False,
                    objective=None,
                    candidate_count=len(candidates),
                )
            )
            raise RuntimeError(f"CP-SAT status {name}")
        if fallback:
            # Oldest eligible orders first, with a distinct locally idle courier.
            selected = []
            for order in view.ready_orders:
                for c in candidates:
                    if c.order_ids == (order.order_id,) and couriers[c.pickup_store_id]:
                        selected.append(c)
                        couriers[c.pickup_store_id].pop(0)
                        break
            couriers = defaultdict(list)
            for courier, store in sorted(view.idle_couriers):
                couriers[store].append(courier)
            objective = None
        else:
            selected = [c for i, c in enumerate(candidates) if solver.value(chosen[i])]
            covered = {o for c in selected for o in c.order_ids}
            objective = sum(c.cost for c in selected) + sum(
                w
                for o, w in zip(view.ready_orders, priced.waiting_costs, strict=True)
                if o.order_id not in covered
            )
        actions = tuple(
            NetworkAction(
                courier_id=couriers[c.pickup_store_id].pop(0),
                pickup_store_id=c.pickup_store_id,
                destination_store_id=c.return_store_id,
                order_ids=c.order_ids,
            )
            for c in selected
        )
        self.decisions.append(
            CpSatDecision(
                time_min=view.time_min,
                status_name=name,
                fallback=fallback,
                objective=objective,
                candidate_count=len(candidates),
            )
        )
        return actions


def make_network_cp_sat_dispatcher(network, orders, pickup_store_ids, **kwargs):
    return NetworkCpSatDispatcher(network, orders, pickup_store_ids, **kwargs)
