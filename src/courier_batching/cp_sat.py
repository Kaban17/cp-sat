"""CP-SAT dispatch over shared single-order and pair routes.

Each route candidate is one Boolean variable. A ready order belongs to at most
one selected route, and the number of selected routes is at most the number of
free couriers. Couriers are interchangeable, so after the solve each selected
route is given to a distinct available courier. The objective is the integer
route cost plus the waiting penalty of every ready order that stays unassigned.

``allow_pairs`` is passed only to candidate generation. The solver runs with
one worker and a fixed seed. A time limit keeps a feasible incumbent and the
solver status. If the limit expires before any feasible solution exists, that
tick uses ``greedy_dispatch`` and the decision records the fallback. An
infeasible or invalid model raises instead of being replaced.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from ortools.sat.python import cp_model

from courier_batching.costs import CostWeights, make_dispatch_costs
from courier_batching.greedy import greedy_dispatch
from courier_batching.scenario import Scenario
from courier_batching.simulation import Assignment, DispatchView

logger = logging.getLogger(__name__)

DEFAULT_TIME_LIMIT_SEC = 1.0
_EXACT_FLOAT_LIMIT = 2**53


@dataclass(frozen=True, kw_only=True)
class CpSatDecision:
    """Solver outcome for one dispatcher call.

    ``status_name`` is the CP-SAT status, or ``SKIPPED`` when there are no
    ready orders or no free couriers. ``fallback`` is true only when the time
    limit produced no feasible solution and the returned trips come from
    ``greedy_dispatch``. ``objective`` is the integer route cost plus waiting
    penalties. It is ``None`` when the call is skipped or the solver did not
    return a solution. ``candidate_count`` is the number of routes offered to
    the solver.
    """

    time_min: float
    status_name: str
    fallback: bool
    objective: int | None
    candidate_count: int


class CpSatDispatcher:
    """Scenario-bound dispatcher accepted by ``simulate``.

    ``decisions`` grows by one record on every call, including skipped calls
    and solver failures.
    """

    def __init__(
        self,
        scenario: Scenario,
        *,
        weights: CostWeights,
        allow_pairs: bool,
        time_limit_sec: float,
    ) -> None:
        self._price = make_dispatch_costs(scenario, weights=weights)
        self._allow_pairs = allow_pairs
        self._time_limit_sec = time_limit_sec
        self.decisions: list[CpSatDecision] = []

    def __call__(self, view: DispatchView) -> tuple[Assignment, ...]:
        if not isinstance(view, DispatchView):
            raise TypeError('view must be a DispatchView')
        if not view.ready_orders or not view.available_courier_ids:
            self._record(view, 'SKIPPED', fallback=False, objective=None, candidate_count=0)
            return ()

        priced = self._price(view, allow_pairs=self._allow_pairs)
        candidates = priced.candidates
        waiting_costs = priced.waiting_costs
        routes_by_order = _routes_by_order(view, candidates)
        model, chosen = _build_model(
            view, candidates, waiting_costs, routes_by_order
        )
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = self._time_limit_sec
        solver.parameters.num_workers = 1
        solver.parameters.random_seed = 1
        status = solver.solve(model)
        status_name = solver.status_name(status)
        candidate_count = len(candidates)

        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            selected, objective = _read_solution(
                solver, chosen, candidates, waiting_costs, view, routes_by_order
            )
            _check_reported_objective(solver.objective_value, objective)
            assignments = tuple(
                Assignment(courier_id=courier_id, order_ids=candidate.order_ids)
                for courier_id, candidate in zip(view.available_courier_ids, selected)
            )
            self._record(
                view,
                status_name,
                fallback=False,
                objective=objective,
                candidate_count=candidate_count,
            )
            return assignments

        if status == cp_model.UNKNOWN:
            logger.warning(
                'CP-SAT status %s at minute %s with no feasible solution; '
                'using greedy dispatch',
                status_name,
                view.time_min,
            )
            self._record(
                view,
                status_name,
                fallback=True,
                objective=None,
                candidate_count=candidate_count,
            )
            return greedy_dispatch(view)

        self._record(
            view,
            status_name,
            fallback=False,
            objective=None,
            candidate_count=candidate_count,
        )
        raise RuntimeError(f'CP-SAT status {status_name}')

    def _record(
        self,
        view: DispatchView,
        status_name: str,
        *,
        fallback: bool,
        objective: int | None,
        candidate_count: int,
    ) -> None:
        self.decisions.append(
            CpSatDecision(
                time_min=view.time_min,
                status_name=status_name,
                fallback=fallback,
                objective=objective,
                candidate_count=candidate_count,
            )
        )


def make_cp_sat_dispatcher(
    scenario: Scenario,
    *,
    weights: CostWeights = CostWeights(),
    allow_pairs: bool = True,
    time_limit_sec: float = DEFAULT_TIME_LIMIT_SEC,
) -> CpSatDispatcher:
    """Bind a CP-SAT dispatcher to one scenario for use with ``simulate``."""

    if not isinstance(scenario, Scenario):
        raise TypeError('scenario must be a Scenario')
    if not isinstance(weights, CostWeights):
        raise TypeError('weights must be CostWeights')
    if type(allow_pairs) is not bool:
        raise TypeError('allow_pairs must be a bool')
    limit_sec = _time_limit(time_limit_sec)
    return CpSatDispatcher(
        scenario,
        weights=weights,
        allow_pairs=allow_pairs,
        time_limit_sec=limit_sec,
    )


def _time_limit(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError('time_limit_sec must be a number')
    limit_sec = float(value)
    if limit_sec <= 0.0 or (not math.isfinite(limit_sec) and limit_sec != math.inf):
        raise ValueError('time_limit_sec must be positive or infinite')
    return limit_sec


def _routes_by_order(view: DispatchView, candidates: tuple) -> dict[int, list[int]]:
    ready_ids = {order.order_id for order in view.ready_orders}
    routes_by_order = {order.order_id: [] for order in view.ready_orders}
    for index, candidate in enumerate(candidates):
        unknown = [order_id for order_id in candidate.order_ids if order_id not in ready_ids]
        if unknown:
            raise RuntimeError(
                f'route candidate {candidate.order_ids} is outside the ready queue'
            )
        for order_id in candidate.order_ids:
            routes_by_order[order_id].append(index)
    missing = [order_id for order_id, indexes in routes_by_order.items() if not indexes]
    if missing:
        raise RuntimeError(f'orders {missing} have no route candidate')
    return routes_by_order


def _build_model(view, candidates, waiting_costs, routes_by_order):
    model = cp_model.CpModel()
    chosen = [model.new_bool_var(f'route_{index}') for index in range(len(candidates))]
    for indexes in routes_by_order.values():
        model.add(sum(chosen[index] for index in indexes) <= 1)
    model.add(sum(chosen) <= len(view.available_courier_ids))

    terms = [
        candidate.cost * chosen[index] for index, candidate in enumerate(candidates)
    ]
    for order, wait in zip(view.ready_orders, waiting_costs, strict=True):
        covered = sum(chosen[index] for index in routes_by_order[order.order_id])
        terms.append(wait * (1 - covered))
    model.minimize(sum(terms))
    return model, chosen


def _read_solution(solver, chosen, candidates, waiting_costs, view, routes_by_order):
    selected = []
    covered: set[int] = set()
    for var, candidate in zip(chosen, candidates, strict=True):
        value = solver.value(var)
        if value not in (0, 1):
            raise RuntimeError(f'CP-SAT returned a non-binary route value {value}')
        if not value:
            continue
        overlap = covered.intersection(candidate.order_ids)
        if overlap:
            order_ids = ', '.join(str(order_id) for order_id in sorted(overlap))
            raise RuntimeError(f'CP-SAT selected overlapping routes for orders {order_ids}')
        covered.update(candidate.order_ids)
        selected.append(candidate)
    if len(selected) > len(view.available_courier_ids):
        raise RuntimeError('CP-SAT selected more routes than free couriers')

    for order_id, indexes in routes_by_order.items():
        used = sum(solver.value(chosen[index]) for index in indexes)
        if used > 1:
            raise RuntimeError(f'CP-SAT assigned order {order_id} more than once')

    objective = sum(candidate.cost for candidate in selected)
    for order, wait in zip(view.ready_orders, waiting_costs, strict=True):
        if order.order_id not in covered:
            objective += wait
    return selected, objective


def _check_reported_objective(reported: float, objective: int) -> None:
    """Reject a solver objective that disagrees with the integer cost.

    Values past 2**53 are not exact in float64, so only a gross mismatch can
    be detected there. Smaller costs must match to the nearest thousandth.
    """

    if not math.isfinite(reported):
        raise RuntimeError(
            f'CP-SAT objective {reported} does not match route and waiting cost {objective}'
        )
    if abs(objective) <= _EXACT_FLOAT_LIMIT:
        mismatch = abs(reported - objective) > 1e-3
    else:
        mismatch = abs(reported - objective) > abs(objective) * 1e-6
    if mismatch:
        raise RuntimeError(
            f'CP-SAT objective {reported} does not match route and waiting cost {objective}'
        )
