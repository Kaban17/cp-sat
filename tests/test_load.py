"""Load-level grid, shared scenarios and a small four-solver run."""

import math

import pytest

from courier_batching import (
    CONFIGURATION_NAMES,
    CostWeights,
    LoadGrid,
    LoadLevel,
    Order,
    default_load_grid,
    make_scenario,
    simulate,
    single_trip_capacity_per_hour,
)
from courier_batching import costs as costs_module
from courier_batching import load as load_module
from courier_batching.cp_sat import CpSatDispatcher


def test_single_trip_capacity_matches_the_mean_round_trip():
    """Four couriers on a 4 km square at 0.5 km/min finish about 39.2 orders per hour."""

    half_side_km = 2.0
    speed_km_per_min = 0.5
    courier_count = 4
    side_km = 2.0 * half_side_km
    mean_one_way_km = side_km * (math.sqrt(2.0) + math.log1p(math.sqrt(2.0))) / 6.0
    minutes_per_trip = (2.0 * mean_one_way_km) / speed_km_per_min

    capacity = single_trip_capacity_per_hour(
        area_half_side_km=half_side_km,
        speed_km_per_min=speed_km_per_min,
        courier_count=courier_count,
    )

    assert capacity == pytest.approx(courier_count * 60.0 / minutes_per_trip)
    assert 39.0 < capacity < 40.0


def test_default_rates_span_single_trip_capacity_with_fixed_inputs():
    """Normal and moderate sit below the estimate. The other three rates sit above it."""

    grid = default_load_grid()
    capacity = single_trip_capacity_per_hour(
        area_half_side_km=grid.area_half_side_km,
        speed_km_per_min=grid.speed_km_per_min,
        courier_count=grid.courier_count,
    )
    rates = [level.intensity_per_hour for level in grid.levels]

    assert default_load_grid() == grid
    assert [level.name for level in grid.levels] == [
        "normal",
        "moderate",
        "near_capacity",
        "high",
        "peak",
    ]
    assert rates == [20.0, 30.0, 40.0, 50.0, 60.0]
    assert grid.seeds == (1, 2, 3)
    assert grid.courier_count == 4
    assert grid.horizon_min == 60.0
    assert grid.area_half_side_km == 2.0
    assert grid.speed_km_per_min == 0.5
    assert grid.deadline_slack_min == 30.0
    assert grid.deadline_slack_max_min is None
    assert rates[0] < rates[1] < capacity < rates[2] < rates[3] < rates[4]


def test_only_rate_and_seed_change_across_the_grid():
    """Every spec keeps the same fleet, square, speed, horizon and deadline rule."""

    grid = default_load_grid()
    specs = [grid.stream_spec(level, seed) for level in grid.levels for seed in grid.seeds]
    fixed = {
        (
            spec.courier_count,
            spec.horizon_min,
            spec.area_half_side_km,
            spec.speed_km_per_min,
            spec.deadline_slack_min,
            spec.deadline_slack_max_min,
            spec.darkstore_x_km,
            spec.darkstore_y_km,
        )
        for spec in specs
    }

    assert len(specs) == len(grid.levels) * len(grid.seeds)
    assert fixed == {
        (
            grid.courier_count,
            grid.horizon_min,
            grid.area_half_side_km,
            grid.speed_km_per_min,
            grid.deadline_slack_min,
            grid.deadline_slack_max_min,
            grid.darkstore_x_km,
            grid.darkstore_y_km,
        )
    }
    assert [(spec.intensity_per_hour, spec.seed) for spec in specs] == [
        (level.intensity_per_hour, seed) for level in grid.levels for seed in grid.seeds
    ]


def test_same_rate_and_seed_reproduce_the_scenario():
    """Two draws with the same inputs are equal and keep every order inside the horizon."""

    grid = default_load_grid()
    level = grid.levels[0]
    seed = grid.seeds[0]

    first = grid.case(level, seed)
    second = grid.case(level, seed)

    assert first.scenario == second.scenario
    assert first.scenario is not second.scenario
    assert first.scenario.stream == grid.stream_spec(level, seed)
    assert first.scenario.orders
    assert all(order.ready_min < grid.horizon_min for order in first.scenario.orders)
    assert all(
        order.deadline_min == pytest.approx(order.ready_min + grid.deadline_slack_min)
        for order in first.scenario.orders
    )
    assert grid.case(grid.levels[-1], seed).scenario != first.scenario
    assert grid.case(level, grid.seeds[1]).scenario != first.scenario


def test_cases_draw_orders_without_building_travel_matrices(monkeypatch):
    """Walking the default grid allocates no distance matrix."""

    calls: list[object] = []
    real = costs_module.distance_matrix_km

    def spy(scenario):
        calls.append(scenario)
        return real(scenario)

    monkeypatch.setattr(costs_module, "distance_matrix_km", spy)
    grid = default_load_grid()
    cases = list(grid.cases())

    assert calls == []
    assert len(cases) == len(grid.levels) * len(grid.seeds)
    assert len({id(case.scenario) for case in cases}) == len(cases)


def test_configurations_share_one_scenario_and_build_its_matrix_once_each(monkeypatch):
    """Greedy, Hungarian and both CP-SAT solvers receive the same scenario object."""

    calls: list[object] = []
    real = costs_module.distance_matrix_km

    def spy(scenario):
        calls.append(scenario)
        return real(scenario)

    monkeypatch.setattr(costs_module, "distance_matrix_km", spy)
    draws = {"count": 0}
    real_generate = load_module.generate_scenario

    def spy_generate(spec):
        draws["count"] += 1
        return real_generate(spec)

    monkeypatch.setattr(load_module, "generate_scenario", spy_generate)
    grid = default_load_grid()
    level = grid.levels[0]
    seed = grid.seeds[0]
    list(grid.stream_spec(item, item_seed) for item in grid.levels for item_seed in grid.seeds)
    assert draws["count"] == 0

    case = grid.case(level, seed)
    assert draws["count"] == 1
    assert calls == []

    bound = case.configurations()
    singles = bound[2].dispatcher
    pairs = bound[3].dispatcher

    assert draws["count"] == 1
    assert tuple(item.name for item in bound) == CONFIGURATION_NAMES
    assert all(item.scenario is case.scenario for item in bound)
    assert calls == [case.scenario, case.scenario, case.scenario]
    assert isinstance(singles, CpSatDispatcher)
    assert isinstance(pairs, CpSatDispatcher)
    assert singles._allow_pairs is False
    assert pairs._allow_pairs is True
    assert bound[0].dispatcher is load_module.greedy_dispatch


def test_four_configurations_deliver_the_same_small_scenario():
    """A five-minute stream is solved four times from one order tuple."""

    grid = LoadGrid(
        levels=(LoadLevel(name="short", intensity_per_hour=60.0),),
        seeds=(7,),
        courier_count=2,
        horizon_min=5.0,
        area_half_side_km=1.0,
        speed_km_per_min=0.5,
        deadline_slack_min=30.0,
    )
    case = grid.case(grid.levels[0], 7)
    orders = case.scenario.orders
    expected_ids = {order.order_id for order in orders}

    assert expected_ids

    for configuration in case.configurations():
        result = simulate(configuration.scenario, configuration.dispatcher)
        delivered = {delivery.order_id for delivery in result.deliveries}
        assert configuration.scenario is case.scenario
        assert delivered == expected_ids
        assert len(result.deliveries) == len(orders)

    assert case.scenario.orders is orders


def test_configurations_share_weights_and_the_cp_sat_time_limit():
    """Cost-based solvers on one case use one weight object and one time limit."""

    case = _small_grid().case(LoadLevel(name="normal", intensity_per_hour=10.0), 1)
    weights = CostWeights(distance=2, lateness=3, waiting_age=4, deadline_pressure=5)
    bound = case.configurations(weights=weights, time_limit_sec=2.5)
    singles = bound[2].dispatcher
    pairs = bound[3].dispatcher

    assert singles._time_limit_sec == 2.5
    assert pairs._time_limit_sec == 2.5
    assert _closed_over(singles._price, weights)
    assert _closed_over(pairs._price, weights)
    assert _closed_over(bound[1].dispatcher, weights)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": ""},
        {"name": 1},
        {"intensity_per_hour": 0.0},
        {"intensity_per_hour": -5.0},
        {"intensity_per_hour": True},
    ],
)
def test_load_level_rejects_bad_values(kwargs):
    fields = {"name": "normal", "intensity_per_hour": 10.0}
    fields.update(kwargs)

    with pytest.raises((TypeError, ValueError)):
        LoadLevel(**fields)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"levels": ()},
        {
            "levels": (
                LoadLevel(name="peak", intensity_per_hour=20.0),
                LoadLevel(name="normal", intensity_per_hour=10.0),
            )
        },
        {
            "levels": (
                LoadLevel(name="same", intensity_per_hour=10.0),
                LoadLevel(name="same", intensity_per_hour=20.0),
            )
        },
        {"seeds": ()},
        {"seeds": (1, 1)},
        {"seeds": (-1,)},
        {"seeds": (True,)},
        {"courier_count": 0},
        {"horizon_min": 0.0},
        {"speed_km_per_min": 0.0},
        {"area_half_side_km": -1.0},
        {"deadline_slack_min": -1.0},
        {"deadline_slack_max_min": 1.0},
    ],
)
def test_load_grid_rejects_bad_values(kwargs):
    with pytest.raises((TypeError, ValueError)):
        _small_grid(**kwargs)


def test_case_rejects_a_scenario_from_another_seed():
    grid = _small_grid()
    other = grid.case(grid.levels[0], 2)

    with pytest.raises(ValueError):
        load_module.LoadCase(level=grid.levels[0], seed=1, scenario=other.scenario)
    with pytest.raises(ValueError):
        grid.case(grid.levels[0], 9)
    with pytest.raises(ValueError):
        grid.case(LoadLevel(name="other", intensity_per_hour=10.0), 1)
    with pytest.raises(TypeError):
        other.configurations(weights=object())


def test_manual_scenario_cannot_pose_as_a_load_case():
    scenario = make_scenario(
        darkstore_x_km=0.0,
        darkstore_y_km=0.0,
        orders=(Order(order_id=1, x_km=1.0, y_km=0.0, ready_min=0.0, deadline_min=10.0),),
        courier_count=1,
        speed_km_per_min=0.5,
    )

    with pytest.raises(ValueError):
        load_module.LoadCase(
            level=LoadLevel(name="normal", intensity_per_hour=10.0),
            seed=1,
            scenario=scenario,
        )


def _small_grid(**overrides) -> LoadGrid:
    fields = dict(
        levels=(
            LoadLevel(name="normal", intensity_per_hour=10.0),
            LoadLevel(name="peak", intensity_per_hour=20.0),
        ),
        seeds=(1, 2),
        courier_count=2,
        horizon_min=10.0,
        area_half_side_km=1.0,
        speed_km_per_min=0.5,
        deadline_slack_min=30.0,
    )
    fields.update(overrides)
    return LoadGrid(**fields)


def _closed_over(function, weights: CostWeights) -> bool:
    for cell in function.__closure__ or ():
        value = cell.cell_contents
        if value is weights:
            return True
        nested = getattr(value, "__closure__", None)
        if nested and _closed_over(value, weights):
            return True
    return False
