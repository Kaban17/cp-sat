"""Minute-by-minute dispatch of one-stop and two-stop courier trips.

Decision ticks are the integer minutes 0, 1, 2, and so on. At each tick the
simulator adds orders whose ready time is at most that minute and releases
couriers whose return time is at most that minute. It then asks the dispatcher
for trips when the ready queue and the free-courier list are both non-empty.

A trip leaves the dark store, visits one or two ready orders in the given
order, and returns to the dark store. Arrival and return times come from
``travel_time_matrix_min`` and may fall between ticks. An empty assignment
sequence waits until the next minute on purpose.

The run ends at the final return. Dispatch raises ``SimulationError`` when
the scenario has orders but no couriers, or when orders are still unassigned
after the dispatch time limit. The default limit starts at the later of zero
and the last ready time, plus
single-courier round trips for every order, plus one minute per order and one
extra minute. Pass ``max_time_min`` to allow a longer deliberate wait.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic

from numpy import ndarray

from courier_batching.scenario import (
    Order,
    Scenario,
    _as_finite,
    _as_int,
    require_single_store_scenario,
    travel_time_matrix_min,
)


class SimulationError(Exception):
    """The minute loop cannot complete every delivery and return."""


@dataclass(frozen=True, kw_only=True)
class DispatchView:
    """Ready queue and free couriers at one decision tick.

    ``ready_orders`` is sorted by ready time, then by order id.
    ``available_courier_ids`` lists couriers who are at the dark store, in id
    order. Courier ids are the integers 1 through ``courier_count``.
    """

    time_min: float
    ready_orders: tuple[Order, ...]
    available_courier_ids: tuple[int, ...]


@dataclass(frozen=True, kw_only=True)
class Assignment:
    """A dispatch decision: one courier and one or two stops, in visit order."""

    courier_id: int
    order_ids: tuple[int, ...]

    def __post_init__(self) -> None:
        courier_id = _as_int("courier_id", self.courier_id)
        if isinstance(self.order_ids, (str, bytes)) or not isinstance(self.order_ids, Sequence):
            raise TypeError("order_ids must be a sequence of order ids")
        order_ids = tuple(_as_int("order_id", order_id) for order_id in self.order_ids)
        if not 1 <= len(order_ids) <= 2:
            raise ValueError("a trip must serve one or two orders")
        if len(set(order_ids)) != len(order_ids):
            raise ValueError("a trip cannot repeat an order")
        object.__setattr__(self, "courier_id", courier_id)
        object.__setattr__(self, "order_ids", order_ids)


@dataclass(frozen=True, kw_only=True)
class Stop:
    """One delivery, with an arrival time in minutes from t = 0."""

    order_id: int
    arrival_min: float


@dataclass(frozen=True, kw_only=True)
class Trip:
    """A committed trip with fractional arrival and return times."""

    courier_id: int
    depart_min: float
    stops: tuple[Stop, ...]
    return_min: float


@dataclass(frozen=True, kw_only=True)
class Delivery:
    """An order's readiness, deadline and delivery time in minutes."""

    order_id: int
    ready_min: float
    deadline_min: float
    delivery_min: float


@dataclass(frozen=True, kw_only=True)
class DecisionTiming:
    """Dispatcher computation at a decision tick, in seconds."""

    time_min: float
    computation_sec: float
    ready_count: int = 0


@dataclass(frozen=True, kw_only=True)
class SimulationResult:
    """Trips in the order the dispatcher committed them."""

    trips: tuple[Trip, ...]
    deliveries: tuple[Delivery, ...] = ()
    decision_timings: tuple[DecisionTiming, ...] = ()
    trip_distances_km: tuple[float, ...] = ()

    @property
    def late_delivery_rate(self) -> float:
        if not self.deliveries:
            return 0.0
        late = sum(d.delivery_min > d.deadline_min for d in self.deliveries)
        return late / len(self.deliveries)

    @property
    def mean_ready_to_delivery_min(self) -> float:
        if not self.deliveries:
            return 0.0
        total = sum(d.delivery_min - d.ready_min for d in self.deliveries)
        return total / len(self.deliveries)

    @property
    def km_per_delivered_order(self) -> float:
        return sum(self.trip_distances_km) / len(self.deliveries) if self.deliveries else 0.0

    @property
    def mean_computation_sec(self) -> float:
        if not self.decision_timings:
            return 0.0
        return sum(t.computation_sec for t in self.decision_timings) / len(self.decision_timings)

    @property
    def end_min(self) -> float:
        """Skip directly to the final return once all trips are scheduled."""
        return max((trip.return_min for trip in self.trips), default=0.0)


@dataclass
class _Courier:
    courier_id: int
    free_at_min: float


def simulate(
    scenario: Scenario,
    dispatcher: Callable[[DispatchView], Sequence[Assignment]],
    *,
    max_time_min: float | None = None,
) -> SimulationResult:
    """Run the minute loop until every order is delivered and has a return.

    ``dispatcher`` is called with a ``DispatchView`` and returns the trips to
    start at that minute. Return an empty sequence to leave couriers waiting.
    Couriers are numbered from 1. max_time_min limits dispatch decisions only.
    Trips already scheduled run through their return to the dark store.
    """

    require_single_store_scenario(scenario)
    if not callable(dispatcher):
        raise TypeError("dispatcher must be callable")
    travel = travel_time_matrix_min(scenario)
    limit_min = _time_limit(scenario, travel, max_time_min)
    if scenario.orders and scenario.courier_count == 0:
        raise SimulationError("cannot dispatch orders with no couriers")

    index_by_id = {
        order.order_id: index for index, order in enumerate(scenario.orders, start=1)
    }
    unassigned = {order.order_id: order for order in scenario.orders}
    couriers = [
        _Courier(courier_id=courier_id, free_at_min=0.0)
        for courier_id in range(1, scenario.courier_count + 1)
    ]
    trips: list[Trip] = []
    timings: list[DecisionTiming] = []
    tick = 0
    while unassigned:
        time_min = float(tick)
        if time_min > limit_min:
            _raise_unfinished(unassigned, time_min, limit_min)
        ready_orders = _ready_queue(unassigned, time_min)
        available = _free_courier_ids(couriers, time_min)
        if ready_orders and available:
            view = DispatchView(
                time_min=time_min,
                ready_orders=ready_orders,
                available_courier_ids=available,
            )
            started = monotonic()
            decision = dispatcher(view)
            elapsed = monotonic() - started
            timings.append(
                DecisionTiming(
                    time_min=time_min,
                    computation_sec=elapsed,
                    ready_count=len(ready_orders),
                )
            )
            assignments = _validate_decision(decision)
            _commit_assignments(
                assignments,
                view,
                travel,
                index_by_id,
                unassigned,
                couriers,
                trips,
            )
            tick += 1
        elif not available:
            tick = math.ceil(min(courier.free_at_min for courier in couriers))
        else:
            tick = math.ceil(min(order.ready_min for order in unassigned.values()))
    orders_by_id = {order.order_id: order for order in scenario.orders}
    deliveries = tuple(
        Delivery(order_id=stop.order_id, ready_min=orders_by_id[stop.order_id].ready_min,
                 deadline_min=orders_by_id[stop.order_id].deadline_min,
                 delivery_min=stop.arrival_min)
        for trip in trips for stop in trip.stops
    )
    return SimulationResult(
        trips=tuple(trips), deliveries=deliveries, decision_timings=tuple(timings),
        trip_distances_km=tuple((trip.return_min - trip.depart_min) * scenario.speed_km_per_min
                                for trip in trips),
    )


def _time_limit(scenario: Scenario, travel: ndarray, max_time_min: float | None) -> float:
    if max_time_min is None:
        return _default_max_time_min(scenario, travel)
    limit_min = _as_finite("max_time_min", max_time_min)
    if limit_min < 0.0:
        raise ValueError("max_time_min must be nonnegative")
    return limit_min


def _default_max_time_min(scenario: Scenario, travel: ndarray) -> float:
    if not scenario.orders:
        return 0.0
    service_min = 0.0
    for index in range(1, len(scenario.orders) + 1):
        service_min += 2.0 * float(travel[0, index])
    last_ready_min = max(order.ready_min for order in scenario.orders)
    slack_min = float(len(scenario.orders) + 1)
    return max(0.0, last_ready_min) + service_min + slack_min


def _ready_queue(unassigned: dict[int, Order], time_min: float) -> tuple[Order, ...]:
    ready = [order for order in unassigned.values() if order.ready_min <= time_min]
    ready.sort(key=lambda order: (order.ready_min, order.order_id))
    return tuple(ready)


def _free_courier_ids(couriers: Sequence[_Courier], time_min: float) -> tuple[int, ...]:
    return tuple(
        courier.courier_id for courier in couriers if courier.free_at_min <= time_min
    )


def _validate_decision(returned: Sequence[Assignment]) -> tuple[Assignment, ...]:
    if isinstance(returned, (str, bytes, Assignment)) or not isinstance(returned, Sequence):
        raise TypeError("dispatcher must return a sequence of Assignment values")
    assignments: list[Assignment] = []
    for item in returned:
        if not isinstance(item, Assignment):
            raise TypeError("dispatcher must return a sequence of Assignment values")
        assignments.append(item)
    return tuple(assignments)


def _commit_assignments(
    assignments: Sequence[Assignment],
    view: DispatchView,
    travel: ndarray,
    index_by_id: dict[int, int],
    unassigned: dict[int, Order],
    couriers: Sequence[_Courier],
    trips: list[Trip],
) -> None:
    ready_ids = {order.order_id for order in view.ready_orders}
    available = set(view.available_courier_ids)
    seen_orders: set[int] = set()
    seen_couriers: set[int] = set()
    for assignment in assignments:
        if assignment.courier_id in seen_couriers:
            raise ValueError(f"courier {assignment.courier_id} is assigned more than once")
        if assignment.courier_id not in available:
            raise ValueError(f"courier {assignment.courier_id} is not available")
        if not 1 <= len(assignment.order_ids) <= 2:
            raise ValueError("a trip must serve one or two orders")
        if len(set(assignment.order_ids)) != len(assignment.order_ids):
            raise ValueError("a trip cannot repeat an order")
        for order_id in assignment.order_ids:
            if order_id in seen_orders:
                raise ValueError(f"order {order_id} is assigned more than once")
            if order_id not in ready_ids:
                raise ValueError(f"order {order_id} is not in the ready queue")
        seen_couriers.add(assignment.courier_id)
        seen_orders.update(assignment.order_ids)

    courier_by_id = {courier.courier_id: courier for courier in couriers}
    for assignment in assignments:
        stops, return_min = _schedule(
            view.time_min, assignment.order_ids, index_by_id, travel
        )
        trips.append(
            Trip(
                courier_id=assignment.courier_id,
                depart_min=view.time_min,
                stops=stops,
                return_min=return_min,
            )
        )
        courier_by_id[assignment.courier_id].free_at_min = return_min
        for order_id in assignment.order_ids:
            del unassigned[order_id]


def _schedule(
    depart_min: float,
    order_ids: Sequence[int],
    index_by_id: dict[int, int],
    travel: ndarray,
) -> tuple[tuple[Stop, ...], float]:
    clock_min = depart_min
    previous = 0
    stops: list[Stop] = []
    for order_id in order_ids:
        index = index_by_id[order_id]
        clock_min = clock_min + float(travel[previous, index])
        stops.append(Stop(order_id=order_id, arrival_min=clock_min))
        previous = index
    return_min = clock_min + float(travel[previous, 0])
    return tuple(stops), return_min


def _raise_unfinished(unassigned: dict[int, Order], time_min: float, limit_min: float) -> None:
    order_ids = ", ".join(str(order_id) for order_id in sorted(unassigned))
    raise SimulationError(
        f"orders [{order_ids}] are still unassigned at minute {time_min:g}; "
        f"limit is {limit_min:g}"
    )
