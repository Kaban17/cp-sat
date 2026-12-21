"""Данные сценария: координаты в километрах, время в минутах.

Ручной сценарий задаёт даркстор, адреса, готовность, дедлайн, число курьеров
и постоянную скорость. Синтетический поток — однородный пуассоновский процесс.
Интенсивность задаётся в заказах в час и переводится в минуты делением на 60.
Один seed передаётся в ``numpy.random.default_rng`` и определяет весь поток.

Порядок случайных вызовов для каждого принятого заказа: экспоненциальная
пауза, затем равномерные x и y. Если интервал дедлайна не вырожден, после
координат берётся равномерный запас минут. Заказ с готовностью ровно на
горизонте не входит в поток. Узел 0 матриц — даркстор, дальше заказы в
заданном порядке.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

MINUTES_PER_HOUR = 60.0


def _as_int(name: str, value: object) -> int:
    if type(value) is not int:
        raise TypeError(f"{name} должен быть int")
    return value


def _as_finite(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} должен быть числом")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} должен быть конечным")
    return number


@dataclass(frozen=True, kw_only=True)
class Order:
    """Один заказ. Координаты в км, готовность и дедлайн в минутах от t = 0."""

    order_id: int
    x_km: float
    y_km: float
    ready_min: float
    deadline_min: float

    def __post_init__(self) -> None:
        order_id = _as_int("order_id", self.order_id)
        x_km = _as_finite("x_km", self.x_km)
        y_km = _as_finite("y_km", self.y_km)
        ready_min = _as_finite("ready_min", self.ready_min)
        deadline_min = _as_finite("deadline_min", self.deadline_min)
        if deadline_min < ready_min:
            raise ValueError("дедлайн раньше готовности")
        object.__setattr__(self, "order_id", order_id)
        object.__setattr__(self, "x_km", x_km)
        object.__setattr__(self, "y_km", y_km)
        object.__setattr__(self, "ready_min", ready_min)
        object.__setattr__(self, "deadline_min", deadline_min)


@dataclass(frozen=True, kw_only=True)
class StreamSpec:
    """Параметры синтетического потока. Интенсивность — заказы в час."""

    intensity_per_hour: float
    horizon_min: float
    seed: int
    area_half_side_km: float
    deadline_slack_min: float
    courier_count: int
    speed_km_per_min: float
    deadline_slack_max_min: float | None = None
    darkstore_x_km: float = 0.0
    darkstore_y_km: float = 0.0

    def __post_init__(self) -> None:
        intensity_per_hour = _as_finite("intensity_per_hour", self.intensity_per_hour)
        horizon_min = _as_finite("horizon_min", self.horizon_min)
        seed = _as_int("seed", self.seed)
        area_half_side_km = _as_finite("area_half_side_km", self.area_half_side_km)
        deadline_slack_min = _as_finite("deadline_slack_min", self.deadline_slack_min)
        courier_count = _as_int("courier_count", self.courier_count)
        speed_km_per_min = _as_finite("speed_km_per_min", self.speed_km_per_min)
        darkstore_x_km = _as_finite("darkstore_x_km", self.darkstore_x_km)
        darkstore_y_km = _as_finite("darkstore_y_km", self.darkstore_y_km)
        if self.deadline_slack_max_min is None:
            deadline_slack_max_min = None
        else:
            deadline_slack_max_min = _as_finite(
                "deadline_slack_max_min", self.deadline_slack_max_min
            )
        if seed < 0:
            raise ValueError("seed не может быть отрицательным")
        if intensity_per_hour < 0:
            raise ValueError("интенсивность не может быть отрицательной")
        if horizon_min < 0:
            raise ValueError("горизонт не может быть отрицательным")
        if area_half_side_km < 0:
            raise ValueError("полусторона квадрата не может быть отрицательной")
        if deadline_slack_min < 0:
            raise ValueError("запас до дедлайна не может быть отрицательным")
        if deadline_slack_max_min is not None and deadline_slack_max_min < deadline_slack_min:
            raise ValueError("верх интервала дедлайна меньше нижнего")
        if courier_count < 0:
            raise ValueError("число курьеров не может быть отрицательным")
        if speed_km_per_min <= 0:
            raise ValueError("скорость должна быть положительной")
        object.__setattr__(self, "intensity_per_hour", intensity_per_hour)
        object.__setattr__(self, "horizon_min", horizon_min)
        object.__setattr__(self, "seed", seed)
        object.__setattr__(self, "area_half_side_km", area_half_side_km)
        object.__setattr__(self, "deadline_slack_min", deadline_slack_min)
        object.__setattr__(self, "deadline_slack_max_min", deadline_slack_max_min)
        object.__setattr__(self, "darkstore_x_km", darkstore_x_km)
        object.__setattr__(self, "darkstore_y_km", darkstore_y_km)
        object.__setattr__(self, "courier_count", courier_count)
        object.__setattr__(self, "speed_km_per_min", speed_km_per_min)


@dataclass(frozen=True, kw_only=True)
class Scenario:
    """Один даркстор, список заказов и одинаковые курьеры с общей скоростью."""

    darkstore_x_km: float
    darkstore_y_km: float
    orders: tuple[Order, ...]
    courier_count: int
    speed_km_per_min: float
    stream: StreamSpec | None = None

    def __post_init__(self) -> None:
        darkstore_x_km = _as_finite("darkstore_x_km", self.darkstore_x_km)
        darkstore_y_km = _as_finite("darkstore_y_km", self.darkstore_y_km)
        courier_count = _as_int("courier_count", self.courier_count)
        speed_km_per_min = _as_finite("speed_km_per_min", self.speed_km_per_min)
        if courier_count < 0:
            raise ValueError("число курьеров не может быть отрицательным")
        if speed_km_per_min <= 0:
            raise ValueError("скорость должна быть положительной")
        if self.stream is not None and not isinstance(self.stream, StreamSpec):
            raise TypeError("stream должен быть StreamSpec или None")
        orders: list[Order] = []
        seen_ids: set[int] = set()
        for order in self.orders:
            if not isinstance(order, Order):
                raise TypeError("заказ должен быть Order")
            if order.order_id in seen_ids:
                raise ValueError(f"повторяющийся order_id {order.order_id}")
            seen_ids.add(order.order_id)
            orders.append(order)
        object.__setattr__(self, "darkstore_x_km", darkstore_x_km)
        object.__setattr__(self, "darkstore_y_km", darkstore_y_km)
        object.__setattr__(self, "orders", tuple(orders))
        object.__setattr__(self, "courier_count", courier_count)
        object.__setattr__(self, "speed_km_per_min", speed_km_per_min)


def make_scenario(
    *,
    darkstore_x_km: float,
    darkstore_y_km: float,
    orders: Sequence[Order],
    courier_count: int,
    speed_km_per_min: float,
) -> Scenario:
    """Собрать сценарий из ручных координат и времён. ``stream`` остаётся None."""

    return Scenario(
        darkstore_x_km=darkstore_x_km,
        darkstore_y_km=darkstore_y_km,
        orders=tuple(orders),
        courier_count=courier_count,
        speed_km_per_min=speed_km_per_min,
        stream=None,
    )


def generate_scenario(spec: StreamSpec) -> Scenario:
    """Построить поток по спецификации. Повторный вызов с тем же spec совпадает."""

    if not isinstance(spec, StreamSpec):
        raise TypeError("spec должен быть StreamSpec")
    return Scenario(
        darkstore_x_km=spec.darkstore_x_km,
        darkstore_y_km=spec.darkstore_y_km,
        orders=tuple(_orders_from_stream(spec)),
        courier_count=spec.courier_count,
        speed_km_per_min=spec.speed_km_per_min,
        stream=spec,
    )


def distance_matrix_km(scenario: Scenario) -> np.ndarray:
    """Евклидовы расстояния, км. Строка 0 — даркстор, далее заказы сценария."""

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario должен быть Scenario")
    xy_km = _location_xy_km(scenario)
    delta_km = xy_km[:, None, :] - xy_km[None, :, :]
    return np.hypot(delta_km[..., 0], delta_km[..., 1])


def travel_time_matrix_min(scenario: Scenario) -> np.ndarray:
    """Время в пути, минуты: расстояние в км / скорость в км/мин. Дробное сохраняется."""

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario должен быть Scenario")
    return distance_matrix_km(scenario) / scenario.speed_km_per_min


def _location_xy_km(scenario: Scenario) -> np.ndarray:
    xy_km = np.empty((1 + len(scenario.orders), 2), dtype=np.float64)
    xy_km[0, 0] = scenario.darkstore_x_km
    xy_km[0, 1] = scenario.darkstore_y_km
    for index, order in enumerate(scenario.orders, start=1):
        xy_km[index, 0] = order.x_km
        xy_km[index, 1] = order.y_km
    return xy_km


def _orders_from_stream(spec: StreamSpec) -> list[Order]:
    if spec.intensity_per_hour == 0.0 or spec.horizon_min == 0.0:
        return []
    rng = np.random.default_rng(spec.seed)
    scale_min = MINUTES_PER_HOUR / spec.intensity_per_hour
    if spec.deadline_slack_max_min is None:
        slack_max_min = spec.deadline_slack_min
    else:
        slack_max_min = spec.deadline_slack_max_min
    ready_min = 0.0
    orders: list[Order] = []
    order_id = 1
    x_low_km = spec.darkstore_x_km - spec.area_half_side_km
    x_high_km = spec.darkstore_x_km + spec.area_half_side_km
    y_low_km = spec.darkstore_y_km - spec.area_half_side_km
    y_high_km = spec.darkstore_y_km + spec.area_half_side_km
    while True:
        ready_min = ready_min + float(rng.exponential(scale_min))
        if ready_min >= spec.horizon_min:
            break
        x_km = float(rng.uniform(x_low_km, x_high_km))
        y_km = float(rng.uniform(y_low_km, y_high_km))
        if slack_max_min == spec.deadline_slack_min:
            slack_min = float(spec.deadline_slack_min)
        else:
            slack_min = float(rng.uniform(spec.deadline_slack_min, slack_max_min))
        orders.append(
            Order(
                order_id=order_id,
                x_km=x_km,
                y_km=y_km,
                ready_min=ready_min,
                deadline_min=ready_min + slack_min,
            )
        )
        order_id += 1
    return orders
