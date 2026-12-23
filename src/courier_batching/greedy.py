"""Earliest-deadline-first single-order dispatch."""

from courier_batching.simulation import Assignment, DispatchView


def greedy_dispatch(view: DispatchView) -> tuple[Assignment, ...]:
    """Assign ready orders by deadline, ready time, and ID to available couriers."""
    orders = sorted(view.ready_orders, key=lambda order: (
        order.deadline_min, order.ready_min, order.order_id
    ))
    return tuple(
        Assignment(courier_id=courier_id, order_ids=(order.order_id,))
        for courier_id, order in zip(view.available_courier_ids, orders)
    )
