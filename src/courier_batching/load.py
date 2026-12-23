"""Reproducible load levels that share one scenario across four dispatchers.

Each level changes only the Poisson rate in orders per hour. Courier count,
the service square, speed, the arrival horizon and the deadline rule stay
fixed. A case draws one immutable scenario and binds greedy, Hungarian,
single-order CP-SAT and pair CP-SAT to that same object. Building the grid
or generating orders does not allocate travel matrices. A matrix appears
when a cost-based dispatcher is bound, and only for that scenario.

The default sweep uses four couriers on a 4 km square at 0.5 km per minute,
which is 30 km/h with no service dwell. A uniform drop is at expected
distance ``side * (sqrt(2) + ln(1 + sqrt(2))) / 6`` from the store. A
single-stop trip travels that distance out and back. For these defaults the
mean round trip is about 6.12 minutes, so one courier finishes about 9.80
orders per hour and the fleet finishes about 39.2. That figure is a fluid
ceiling: it ignores queueing, the longer corner trip (about 11.3 minutes)
and any gain from pairing. Rates of 20 and 30 orders per hour sit below it.
Rates of 40, 50 and 60 sit above it. Every order is due 30 minutes after it
is ready, which covers the corner trip and a short queue. The horizon is 60
minutes, so the expected order count equals the hourly rate. Seeds are 1, 2
and 3.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from courier_batching.costs import CostWeights
from courier_batching.cp_sat import DEFAULT_TIME_LIMIT_SEC, make_cp_sat_dispatcher
from courier_batching.greedy import greedy_dispatch
from courier_batching.hungarian import make_hungarian_dispatcher
from courier_batching.scenario import (
    MINUTES_PER_HOUR,
    Scenario,
    StreamSpec,
    _as_finite,
    _as_int,
    generate_scenario,
)
from courier_batching.simulation import Assignment, DispatchView

# Mean distance from the center of a square to a uniform point, divided by the side.
_MEAN_CENTER_DISTANCE_PER_SIDE = (math.sqrt(2.0) + math.log1p(math.sqrt(2.0))) / 6.0

CONFIGURATION_NAMES = ("greedy", "hungarian", "cp_sat_singles", "cp_sat_pairs")

Dispatcher = Callable[[DispatchView], Sequence[Assignment]]


def single_trip_capacity_per_hour(
    *,
    area_half_side_km: float,
    speed_km_per_min: float,
    courier_count: int,
) -> float:
    """Return the fleet's mean single-stop throughput in orders per hour.

    Each courier rides the expected center-to-drop distance and the same
    distance back, then starts another trip. Zero couriers have no capacity.
    A zero-area square with a positive fleet has no travel, so the capacity
    is infinite. The result is not a calibrated service level.
    """

    area_km = _as_finite("area_half_side_km", area_half_side_km)
    speed = _as_finite("speed_km_per_min", speed_km_per_min)
    couriers = _as_int("courier_count", courier_count)
    if area_km < 0:
        raise ValueError("area_half_side_km must be nonnegative")
    if speed <= 0:
        raise ValueError("speed_km_per_min must be positive")
    if couriers < 0:
        raise ValueError("courier_count must be nonnegative")
    if couriers == 0:
        return 0.0
    if area_km == 0.0:
        return math.inf
    side_km = 2.0 * area_km
    mean_round_trip_km = 2.0 * _MEAN_CENTER_DISTANCE_PER_SIDE * side_km
    minutes_per_trip = mean_round_trip_km / speed
    return couriers * (MINUTES_PER_HOUR / minutes_per_trip)


@dataclass(frozen=True, kw_only=True)
class LoadLevel:
    """One offered rate. The name is unique inside a grid."""

    name: str
    intensity_per_hour: float

    def __post_init__(self) -> None:
        if type(self.name) is not str or self.name == "":
            raise ValueError("name must be a non-empty string")
        intensity_per_hour = _as_finite("intensity_per_hour", self.intensity_per_hour)
        if intensity_per_hour <= 0:
            raise ValueError("intensity_per_hour must be positive")
        object.__setattr__(self, "intensity_per_hour", intensity_per_hour)


@dataclass(frozen=True, kw_only=True)
class LoadGrid:
    """Fixed fleet, geography, horizon and deadline rule, with a rate sweep.

    ``stream_spec`` and ``cases`` do not build distance or pair matrices.
    ``case`` generates one order stream. Call ``LoadCase.configurations`` to
    bind the four dispatchers, which is when cost-based solvers allocate the
    travel matrix for that scenario alone.
    """

    levels: tuple[LoadLevel, ...]
    seeds: tuple[int, ...]
    courier_count: int
    horizon_min: float
    area_half_side_km: float
    speed_km_per_min: float
    deadline_slack_min: float
    deadline_slack_max_min: float | None = None
    darkstore_x_km: float = 0.0
    darkstore_y_km: float = 0.0

    def __post_init__(self) -> None:
        levels = _levels(self.levels)
        seeds = _seeds(self.seeds)
        courier_count = _as_int("courier_count", self.courier_count)
        horizon_min = _as_finite("horizon_min", self.horizon_min)
        area_half_side_km = _as_finite("area_half_side_km", self.area_half_side_km)
        speed_km_per_min = _as_finite("speed_km_per_min", self.speed_km_per_min)
        deadline_slack_min = _as_finite("deadline_slack_min", self.deadline_slack_min)
        darkstore_x_km = _as_finite("darkstore_x_km", self.darkstore_x_km)
        darkstore_y_km = _as_finite("darkstore_y_km", self.darkstore_y_km)
        if self.deadline_slack_max_min is None:
            deadline_slack_max_min = None
        else:
            deadline_slack_max_min = _as_finite(
                "deadline_slack_max_min", self.deadline_slack_max_min
            )
        if courier_count < 1:
            raise ValueError("courier_count must be positive")
        if horizon_min <= 0:
            raise ValueError("horizon_min must be positive")
        if area_half_side_km < 0:
            raise ValueError("area_half_side_km must be nonnegative")
        if speed_km_per_min <= 0:
            raise ValueError("speed_km_per_min must be positive")
        if deadline_slack_min < 0:
            raise ValueError("deadline_slack_min must be nonnegative")
        if deadline_slack_max_min is not None and deadline_slack_max_min < deadline_slack_min:
            raise ValueError("deadline_slack_max_min must be at least deadline_slack_min")
        object.__setattr__(self, "levels", levels)
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(self, "courier_count", courier_count)
        object.__setattr__(self, "horizon_min", horizon_min)
        object.__setattr__(self, "area_half_side_km", area_half_side_km)
        object.__setattr__(self, "speed_km_per_min", speed_km_per_min)
        object.__setattr__(self, "deadline_slack_min", deadline_slack_min)
        object.__setattr__(self, "deadline_slack_max_min", deadline_slack_max_min)
        object.__setattr__(self, "darkstore_x_km", darkstore_x_km)
        object.__setattr__(self, "darkstore_y_km", darkstore_y_km)

    def stream_spec(self, level: LoadLevel, seed: int) -> StreamSpec:
        """Return the stream inputs for one rate and seed, without drawing orders."""

        known = self._known_level(level)
        known_seed = self._known_seed(seed)
        return StreamSpec(
            intensity_per_hour=known.intensity_per_hour,
            horizon_min=self.horizon_min,
            seed=known_seed,
            area_half_side_km=self.area_half_side_km,
            deadline_slack_min=self.deadline_slack_min,
            deadline_slack_max_min=self.deadline_slack_max_min,
            courier_count=self.courier_count,
            speed_km_per_min=self.speed_km_per_min,
            darkstore_x_km=self.darkstore_x_km,
            darkstore_y_km=self.darkstore_y_km,
        )

    def case(self, level: LoadLevel, seed: int) -> LoadCase:
        """Draw one scenario. A second call with the same inputs repeats it."""

        known = self._known_level(level)
        known_seed = self._known_seed(seed)
        scenario = generate_scenario(self.stream_spec(known, known_seed))
        return LoadCase(level=known, seed=known_seed, scenario=scenario)

    def cases(self) -> Iterator[LoadCase]:
        """Yield every rate and seed. Each case owns a newly drawn scenario."""

        for level in self.levels:
            for seed in self.seeds:
                yield self.case(level, seed)

    def _known_level(self, level: LoadLevel) -> LoadLevel:
        if not isinstance(level, LoadLevel):
            raise TypeError("level must be a LoadLevel")
        for known in self.levels:
            if known == level:
                return known
        raise ValueError(f"unknown load level {level.name!r}")

    def _known_seed(self, seed: object) -> int:
        if type(seed) is not int:
            raise TypeError("seed must be an integer")
        if seed not in self.seeds:
            raise ValueError(f"unknown seed {seed}")
        return seed


@dataclass(frozen=True, kw_only=True)
class LoadCase:
    """One rate, one seed and the scenario every configuration must share."""

    level: LoadLevel
    seed: int
    scenario: Scenario

    def __post_init__(self) -> None:
        if not isinstance(self.level, LoadLevel):
            raise TypeError("level must be a LoadLevel")
        seed = _as_int("seed", self.seed)
        if seed < 0:
            raise ValueError("seed must be nonnegative")
        if not isinstance(self.scenario, Scenario):
            raise TypeError("scenario must be a Scenario")
        stream = self.scenario.stream
        if not isinstance(stream, StreamSpec):
            raise ValueError("scenario must be generated from a StreamSpec")
        if stream.seed != seed:
            raise ValueError("scenario seed does not match the load case")
        if stream.intensity_per_hour != self.level.intensity_per_hour:
            raise ValueError("scenario rate does not match the load level")
        object.__setattr__(self, "seed", seed)

    def configurations(
        self,
        *,
        weights: CostWeights = CostWeights(),
        time_limit_sec: float = DEFAULT_TIME_LIMIT_SEC,
    ) -> tuple[BoundConfiguration, ...]:
        """Bind all four solvers to this case's scenario.

        Greedy ignores weights. Hungarian and both CP-SAT solvers receive the
        same weights. Both CP-SAT solvers receive the same time limit. Pair
        routes are enabled only for ``cp_sat_pairs``. Pass each result's
        scenario and dispatcher together to ``simulate``.
        """

        if not isinstance(weights, CostWeights):
            raise TypeError("weights must be CostWeights")
        scenario = self.scenario
        dispatchers: dict[str, Dispatcher] = {
            "greedy": greedy_dispatch,
            "hungarian": make_hungarian_dispatcher(scenario, weights=weights),
            "cp_sat_singles": make_cp_sat_dispatcher(
                scenario,
                weights=weights,
                allow_pairs=False,
                time_limit_sec=time_limit_sec,
            ),
            "cp_sat_pairs": make_cp_sat_dispatcher(
                scenario,
                weights=weights,
                allow_pairs=True,
                time_limit_sec=time_limit_sec,
            ),
        }
        return tuple(
            BoundConfiguration(name=name, scenario=scenario, dispatcher=dispatchers[name])
            for name in CONFIGURATION_NAMES
        )


@dataclass(frozen=True, kw_only=True)
class BoundConfiguration:
    """A named dispatcher closed over one shared scenario."""

    name: str
    scenario: Scenario
    dispatcher: Dispatcher

    def __post_init__(self) -> None:
        if self.name not in CONFIGURATION_NAMES:
            raise ValueError(f"unknown configuration {self.name!r}")
        if not isinstance(self.scenario, Scenario):
            raise TypeError("scenario must be a Scenario")
        if not callable(self.dispatcher):
            raise TypeError("dispatcher must be callable")


def default_load_grid() -> LoadGrid:
    """Return rates 20, 30, 40, 50 and 60 orders per hour on the fixed defaults.

    Single-trip capacity for this fleet is about 39.2 orders per hour.
    ``normal`` and ``moderate`` are below that estimate. ``near_capacity``
    is 40, just above it, then ``high`` and ``peak``. Nothing here is calibrated
    to a measured city.
    """

    return LoadGrid(
        levels=(
            LoadLevel(name="normal", intensity_per_hour=20.0),
            LoadLevel(name="moderate", intensity_per_hour=30.0),
            LoadLevel(name="near_capacity", intensity_per_hour=40.0),
            LoadLevel(name="high", intensity_per_hour=50.0),
            LoadLevel(name="peak", intensity_per_hour=60.0),
        ),
        seeds=(1, 2, 3),
        courier_count=4,
        horizon_min=60.0,
        area_half_side_km=2.0,
        speed_km_per_min=0.5,
        deadline_slack_min=30.0,
    )


def _levels(value: object) -> tuple[LoadLevel, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("levels must be a sequence of LoadLevel")
    levels = tuple(value)
    if not levels:
        raise ValueError("levels must not be empty")
    names: list[str] = []
    previous: float | None = None
    for level in levels:
        if not isinstance(level, LoadLevel):
            raise TypeError("levels must be a sequence of LoadLevel")
        names.append(level.name)
        if previous is not None and level.intensity_per_hour <= previous:
            raise ValueError("levels must have strictly increasing rates")
        previous = level.intensity_per_hour
    if len(set(names)) != len(names):
        raise ValueError("level names must be unique")
    return levels


def _seeds(value: object) -> tuple[int, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("seeds must be a sequence of integers")
    seeds = tuple(value)
    if not seeds:
        raise ValueError("seeds must not be empty")
    normalized: list[int] = []
    for seed in seeds:
        number = _as_int("seed", seed)
        if number < 0:
            raise ValueError("seed must be nonnegative")
        normalized.append(number)
    if len(set(normalized)) != len(normalized):
        raise ValueError("seeds must be unique")
    return tuple(normalized)
