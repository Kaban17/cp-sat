"""Stores, starting couriers and Euclidean travel for more than one dark store.

A ``StoreNetwork`` is reusable across order sets. Store ids and courier ids
are stable labels. They are not rows of the travel matrix. Matrix rows follow
``stores`` in input order, then the orders passed to that call, in that
order. A legacy ``Scenario`` is one store: ``network_from_scenario`` places
it at the dark-store coordinates and numbers couriers from 1.

Fixed return without relocation means a courier starts at one store and does
not move to another store to pick up. An order is feasible only when one of
its eligible pickup stores has a courier who starts there. A store may have
no couriers. Coordinates may coincide.

Single-store solvers, the minute loop and replay keep using ``Scenario``.
They reject a network with more than one store.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from courier_batching.scenario import Order, Scenario, _as_finite, _as_int

LEGACY_STORE_ID = 1

# One kilometer east of the legacy dark store, and one kilometer north.
# Both sit inside the existing 4 km service square centered on the origin.
_PILOT_OFFSET_KM = 1.0


def courier_counts_by_store(network: StoreNetwork) -> tuple[int, ...]:
    """Count couriers who start at each store, in store input order."""

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    return tuple(
        sum(courier.start_store_id == store.store_id for courier in network.couriers)
        for store in network.stores
    )


def network_from_scenario(scenario: Scenario) -> StoreNetwork:
    """Map a legacy scenario onto one store and the couriers who start there.

    The store id is ``LEGACY_STORE_ID``. Courier ids are 1 through
    ``courier_count``. Every courier starts at that store. The result does
    not copy orders; pair it with ``legacy_pickup_store_ids``.
    """

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario must be a Scenario")
    if scenario.store_network is not None:
        if len(scenario.store_network.stores) != 1:
            raise ValueError(
                "single-store path cannot use a network with more than one store"
            )
        return scenario.store_network
    return StoreNetwork(
        stores=(
            Store(
                store_id=LEGACY_STORE_ID,
                x_km=scenario.darkstore_x_km,
                y_km=scenario.darkstore_y_km,
            ),
        ),
        couriers=tuple(
            Courier(courier_id=courier_id, start_store_id=LEGACY_STORE_ID)
            for courier_id in range(1, scenario.courier_count + 1)
        ),
        speed_km_per_min=scenario.speed_km_per_min,
    )


def legacy_pickup_store_ids(scenario: Scenario) -> tuple[tuple[int, ...], ...]:
    """Every legacy order may be picked up at the scenario's one store."""

    network = network_from_scenario(scenario)
    store_id = network.stores[0].store_id
    return tuple((store_id,) for _order in scenario.orders)


def pilot_store_network() -> StoreNetwork:
    """Three stores and four couriers at the existing 0.5 km/min.

    Store 1 keeps the legacy dark store at the origin and starts two
    couriers. Store 2 is one kilometer east and starts one courier. Store 3
    is one kilometer north and starts one courier. Courier ids are 1 through
    4. This is the fleet default, not the single-store weight-calibration
    pilot.
    """

    return StoreNetwork(
        stores=(
            Store(store_id=1, x_km=0.0, y_km=0.0),
            Store(store_id=2, x_km=_PILOT_OFFSET_KM, y_km=0.0),
            Store(store_id=3, x_km=0.0, y_km=_PILOT_OFFSET_KM),
        ),
        couriers=(
            Courier(courier_id=1, start_store_id=1),
            Courier(courier_id=2, start_store_id=1),
            Courier(courier_id=3, start_store_id=2),
            Courier(courier_id=4, start_store_id=3),
        ),
        speed_km_per_min=0.5,
    )


def validate_pickup_stores(
    network: StoreNetwork,
    orders: Sequence[Order],
    pickup_store_ids: Sequence[Sequence[int]],
) -> tuple[tuple[int, ...], ...]:
    """Check pickup store ids for these orders and return them as tuples.

    ``pickup_store_ids`` lines up with ``orders``. An entry lists store ids,
    not matrix positions. Each order names at least one store, without
    repeating a store. Every id must belong to ``network``.
    """

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    normalized_orders = _orders(orders)
    if isinstance(pickup_store_ids, (str, bytes)) or not isinstance(pickup_store_ids, Sequence):
        raise TypeError("pickup_store_ids must be a sequence aligned with orders")
    listed = tuple(pickup_store_ids)
    if len(listed) != len(normalized_orders):
        raise ValueError("pickup_store_ids must align with orders")
    known = {store.store_id for store in network.stores}
    normalized: list[tuple[int, ...]] = []
    for order, store_ids in zip(normalized_orders, listed, strict=True):
        if isinstance(store_ids, (str, bytes)) or not isinstance(store_ids, Sequence):
            raise TypeError("each pickup list must be a sequence of store ids")
        picked: list[int] = []
        for store_id in store_ids:
            number = _as_int("store_id", store_id)
            if number not in known:
                raise ValueError(
                    f"unknown pickup store {number} for order {order.order_id}"
                )
            if number in picked:
                raise ValueError(
                    f"order {order.order_id} repeats pickup store {number}"
                )
            picked.append(number)
        if not picked:
            raise ValueError(f"order {order.order_id} must name at least one pickup store")
        normalized.append(tuple(picked))
    return tuple(normalized)


def validate_fixed_return_without_relocation(
    network: StoreNetwork,
    orders: Sequence[Order],
    pickup_store_ids: Sequence[Sequence[int]],
) -> None:
    """Require a staffed eligible pickup when couriers cannot change stores.

    A pickup is staffed when at least one courier starts there. An empty
    order list passes. A store with no couriers stays in the network; an
    order that can be picked up only there does not.
    """

    pickups = validate_pickup_stores(network, orders, pickup_store_ids)
    staffed = {courier.start_store_id for courier in network.couriers}
    for order, store_ids in zip(_orders(orders), pickups, strict=True):
        if not any(store_id in staffed for store_id in store_ids):
            raise ValueError(
                f"order {order.order_id} has no staffed pickup "
                "under fixed return without relocation"
            )


def network_distance_matrix_km(
    network: StoreNetwork,
    orders: Sequence[Order] = (),
) -> np.ndarray:
    """Euclidean kilometers. Rows are stores, then orders. Ids are not rows."""

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    normalized_orders = _orders(orders)
    xy_km = _location_xy_km(network, normalized_orders)
    delta_km = xy_km[:, None, :] - xy_km[None, :, :]
    return np.hypot(delta_km[..., 0], delta_km[..., 1])


def network_travel_time_matrix_min(
    network: StoreNetwork,
    orders: Sequence[Order] = (),
) -> np.ndarray:
    """Travel minutes for ``network_distance_matrix_km``, as a fraction."""

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    return network_distance_matrix_km(network, orders) / network.speed_km_per_min


def store_matrix_index(network: StoreNetwork, store_id: int) -> int:
    """Row of this store. The row is its position in ``stores``, not its id."""

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    number = _as_int("store_id", store_id)
    for index, store in enumerate(network.stores):
        if store.store_id == number:
            return index
    raise ValueError(f"unknown store_id {number}")


def order_matrix_index(
    network: StoreNetwork,
    orders: Sequence[Order],
    order_id: int,
) -> int:
    """Row of this order: store count plus input position, not ``order_id``."""

    if not isinstance(network, StoreNetwork):
        raise TypeError("network must be a StoreNetwork")
    number = _as_int("order_id", order_id)
    normalized_orders = _orders(orders)
    for position, order in enumerate(normalized_orders):
        if order.order_id == number:
            return len(network.stores) + position
    raise ValueError(f"unknown order_id {number}")


def assert_scenario_store_network(
    network: StoreNetwork,
    *,
    darkstore_x_km: float,
    darkstore_y_km: float,
    courier_count: int,
    speed_km_per_min: float,
) -> None:
    """Accept only the one store a ``Scenario`` already describes.

    Courier ids on that network are 1 through ``courier_count``, in that
    order, and each courier starts at the only store. Several stores stay on
    ``StoreNetwork`` so single-store code cannot read the first store and
    ignore the rest.
    """

    if not isinstance(network, StoreNetwork):
        raise TypeError("store_network must be a StoreNetwork or None")
    if len(network.stores) != 1:
        raise ValueError(
            "Scenario keeps a single dark store; build a StoreNetwork for more stores"
        )
    store = network.stores[0]
    if store.x_km != darkstore_x_km or store.y_km != darkstore_y_km:
        raise ValueError("store coordinates must match the dark store")
    if network.speed_km_per_min != speed_km_per_min:
        raise ValueError("store network speed must match speed_km_per_min")
    expected_ids = tuple(range(1, courier_count + 1))
    if tuple(courier.courier_id for courier in network.couriers) != expected_ids:
        raise ValueError("store network couriers must be numbered 1 through courier_count")
    for courier in network.couriers:
        if courier.start_store_id != store.store_id:
            raise ValueError("single-store couriers must start at the dark store")


@dataclass(frozen=True, kw_only=True)
class Store:
    """A dark store. ``store_id`` stays fixed when the travel matrix is rebuilt."""

    store_id: int
    x_km: float
    y_km: float

    def __post_init__(self) -> None:
        store_id = _as_int("store_id", self.store_id)
        x_km = _as_finite("x_km", self.x_km)
        y_km = _as_finite("y_km", self.y_km)
        object.__setattr__(self, "store_id", store_id)
        object.__setattr__(self, "x_km", x_km)
        object.__setattr__(self, "y_km", y_km)


@dataclass(frozen=True, kw_only=True)
class Courier:
    """A courier and the store where that courier starts the day."""

    courier_id: int
    start_store_id: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "courier_id", _as_int("courier_id", self.courier_id))
        object.__setattr__(self, "start_store_id", _as_int("start_store_id", self.start_store_id))


@dataclass(frozen=True, kw_only=True)
class StoreNetwork:
    """Stores, the couriers who start at them, and one shared speed.

    The same network can price many order sets. Orders and their eligible
    pickup stores are not stored here.
    """

    stores: tuple[Store, ...]
    couriers: tuple[Courier, ...]
    speed_km_per_min: float

    def __post_init__(self) -> None:
        stores = _stores(self.stores)
        couriers = _couriers(self.couriers)
        speed_km_per_min = _as_finite("speed_km_per_min", self.speed_km_per_min)
        if speed_km_per_min <= 0:
            raise ValueError("speed_km_per_min must be positive")
        known = {store.store_id for store in stores}
        for courier in couriers:
            if courier.start_store_id not in known:
                raise ValueError(
                    f"courier {courier.courier_id} starts at unknown store "
                    f"{courier.start_store_id}"
                )
        object.__setattr__(self, "stores", stores)
        object.__setattr__(self, "couriers", couriers)
        object.__setattr__(self, "speed_km_per_min", speed_km_per_min)


def _stores(value: object) -> tuple[Store, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("stores must be a sequence of Store")
    stores = tuple(value)
    if not stores:
        raise ValueError("stores must not be empty")
    seen: set[int] = set()
    for store in stores:
        if not isinstance(store, Store):
            raise TypeError("stores must be a sequence of Store")
        if store.store_id in seen:
            raise ValueError(f"duplicate store_id {store.store_id}")
        seen.add(store.store_id)
    return stores


def _couriers(value: object) -> tuple[Courier, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("couriers must be a sequence of Courier")
    couriers = tuple(value)
    seen: set[int] = set()
    for courier in couriers:
        if not isinstance(courier, Courier):
            raise TypeError("couriers must be a sequence of Courier")
        if courier.courier_id in seen:
            raise ValueError(f"duplicate courier_id {courier.courier_id}")
        seen.add(courier.courier_id)
    return couriers


def _orders(value: object) -> tuple[Order, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("orders must be a sequence of Order")
    orders = tuple(value)
    seen: set[int] = set()
    for order in orders:
        if not isinstance(order, Order):
            raise TypeError("each order must be an Order instance")
        if order.order_id in seen:
            raise ValueError(f"duplicate order_id {order.order_id}")
        seen.add(order.order_id)
    return orders


def _location_xy_km(network: StoreNetwork, orders: tuple[Order, ...]) -> np.ndarray:
    xy_km = np.empty((len(network.stores) + len(orders), 2), dtype=np.float64)
    for index, store in enumerate(network.stores):
        xy_km[index, 0] = store.x_km
        xy_km[index, 1] = store.y_km
    offset = len(network.stores)
    for position, order in enumerate(orders):
        xy_km[offset + position, 0] = order.x_km
        xy_km[offset + position, 1] = order.y_km
    return xy_km
