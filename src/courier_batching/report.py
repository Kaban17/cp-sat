"""Write the English load-comparison report from a main-grid JSON file.

The charts are kilometers per delivered order and late delivery rate against
offered load, one series per strategy. Series that share a plotted value are
shifted horizontally so each marker stays visible. The vertical position is
the measured value. The shift is not a change in offered load.

Paired differences compare CP-SAT pairs with CP-SAT singles on the same seed
and rate. A load has consistent savings only when pairs use strictly fewer
kilometers per order on every seed. Differences of at most ``1e-6`` km are
treated as ties, so floating-point dust is not a saving. The reported range
is the first contiguous block of such loads. Nothing between or outside the
measured rates is filled in.

The weight check calls ``run_grid`` again on the default streams. Lateness,
waiting age and deadline pressure are multiplied by ``SENSITIVITY_FACTOR``.
The distance weight stays at the frozen value. The section states whether
that first range shifts.

Run ``python -m courier_batching.report --input main.json --output DIR``.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg", force=True)
import matplotlib.pyplot as plt

from courier_batching.costs import CostWeights
from courier_batching.cp_sat import DEFAULT_TIME_LIMIT_SEC
from courier_batching.load import (
    CONFIGURATION_NAMES,
    LoadGrid,
    default_load_grid,
    single_trip_capacity_per_hour,
)
from courier_batching.runs import run_grid

SAVINGS_ABS_TOL_KM = 1e-6
OVERLAP_ABS_TOL = 1e-9
SENSITIVITY_FACTOR = 5
CP_SAT_CONFIGURATIONS = ("cp_sat_singles", "cp_sat_pairs")
_WEIGHT_FIELDS = ("distance", "lateness", "waiting_age", "deadline_pressure")
_WAITING_FIELDS = ("lateness", "waiting_age", "deadline_pressure")
_METRIC_FIELDS = (
    "km_per_delivered_order",
    "late_fraction",
    "mean_ready_to_delivery_min",
    "mean_decision_sec",
)
_RUN_FIELDS = (
    "level",
    "intensity_per_hour",
    "seed",
    "configuration",
    "order_count",
    "weights",
    *_METRIC_FIELDS,
)

STRATEGY_LABELS = {
    "greedy": "Greedy",
    "hungarian": "Hungarian",
    "cp_sat_singles": "CP-SAT singles",
    "cp_sat_pairs": "CP-SAT pairs",
}
_MARKERS = {
    "greedy": "o",
    "hungarian": "s",
    "cp_sat_singles": "^",
    "cp_sat_pairs": "D",
}
_LINESTYLES = {
    "greedy": "-",
    "hungarian": "--",
    "cp_sat_singles": ":",
    "cp_sat_pairs": "-.",
}
_COLORS = {
    "greedy": "#0072B2",
    "hungarian": "#E69F00",
    "cp_sat_singles": "#009E73",
    "cp_sat_pairs": "#D55E00",
}


@dataclass(frozen=True, kw_only=True)
class MeasuredLoad:
    """One offered rate, in grid order."""

    name: str
    intensity_per_hour: float


@dataclass(frozen=True, kw_only=True)
class SeedDifference:
    """CP-SAT pairs minus the single-order CP-SAT run on one shared stream."""

    level: str
    intensity_per_hour: float
    seed: int
    order_count: int
    km_singles: float
    km_pairs: float
    late_singles: float
    late_pairs: float

    @property
    def km_saved(self) -> float:
        return self.km_singles - self.km_pairs

    @property
    def percent_saved(self) -> float | None:
        if self.km_singles <= SAVINGS_ABS_TOL_KM:
            return None
        return 100.0 * self.km_saved / self.km_singles

    @property
    def late_change_pp(self) -> float:
        """Late-rate change in percentage points. Negative means pairs are less late."""

        return 100.0 * (self.late_pairs - self.late_singles)

    @property
    def strict_saving(self) -> bool:
        return self.km_saved > SAVINGS_ABS_TOL_KM


@dataclass(frozen=True, kw_only=True)
class SavingsFinding:
    """First contiguous block of loads where every seed has a strict distance saving."""

    loads: tuple[MeasuredLoad, ...]
    later_block: bool

    @property
    def found(self) -> bool:
        return bool(self.loads)


def scale_waiting_and_lateness(weights: CostWeights, factor: int) -> CostWeights:
    """Multiply lateness and both waiting penalties. Leave distance unchanged."""

    factor = _factor(factor)
    if not isinstance(weights, CostWeights):
        raise TypeError("weights must be CostWeights")
    return CostWeights(
        distance=weights.distance,
        lateness=weights.lateness * factor,
        waiting_age=weights.waiting_age * factor,
        deadline_pressure=weights.deadline_pressure * factor,
    )


def run_weight_sensitivity(
    weights: CostWeights,
    *,
    factor: int = SENSITIVITY_FACTOR,
    grid: LoadGrid | None = None,
    time_limit_sec: float = DEFAULT_TIME_LIMIT_SEC,
) -> tuple[dict, ...]:
    """Rerun both CP-SAT configurations with heavier waiting and lateness penalties.

    ``grid`` defaults to ``default_load_grid``, the same rates and seeds as the
    frozen main comparison. Only the two CP-SAT configurations are simulated.
    """

    heavier = scale_waiting_and_lateness(weights, factor)
    used = default_load_grid() if grid is None else grid
    if not isinstance(used, LoadGrid):
        raise TypeError("grid must be a LoadGrid")
    return run_grid(
        used,
        heavier,
        phase="sensitivity",
        configurations=CP_SAT_CONFIGURATIONS,
        time_limit_sec=time_limit_sec,
    )


def horizontal_offsets(
    intensities: Sequence[float],
    series: Mapping[str, Sequence[float]],
    *,
    names: Sequence[str] = CONFIGURATION_NAMES,
    abs_tol: float = OVERLAP_ABS_TOL,
) -> dict[str, list[float]]:
    """Spread strategies that share a y value at one load.

    A strategy whose value is unique at that load stays on the load. A cluster
    is centered on the load. The step is a fraction of the gap between loads,
    so neighboring loads do not trade markers. Names follow ``names`` from
    left to right inside a cluster.
    """

    loads = _increasing(intensities)
    ordered = tuple(names)
    if not ordered or len(set(ordered)) != len(ordered):
        raise ValueError("strategy names must be unique and non-empty")
    width = len(loads)
    for name in ordered:
        values = series.get(name)
        if values is None or len(values) != width:
            raise ValueError(f"{name} must have one value per offered load")
    gap = _neighbor_gap(loads)
    step = 0.12 * gap
    rank = {name: index for index, name in enumerate(ordered)}
    offsets = {name: [0.0] * width for name in ordered}
    for index in range(width):
        clusters = _value_clusters(
            ordered,
            [float(series[name][index]) for name in ordered],
            abs_tol,
        )
        for cluster in clusters:
            if len(cluster) == 1:
                continue
            left_to_right = sorted(cluster, key=lambda name: rank[name])
            mid = (len(left_to_right) - 1) / 2.0
            for place, name in enumerate(left_to_right):
                offsets[name][index] = (place - mid) * step
    return offsets


def seed_differences(runs: Sequence[Mapping]) -> tuple[SeedDifference, ...]:
    """Pair CP-SAT singles and CP-SAT pairs on each level and seed."""

    singles: dict[tuple, Mapping] = {}
    pairs: dict[tuple, Mapping] = {}
    for run in runs:
        name = run.get("configuration")
        if name not in CP_SAT_CONFIGURATIONS:
            continue
        key = (_level_name(run), _intensity(run), _seed(run))
        target = singles if name == "cp_sat_singles" else pairs
        if key in target:
            raise ValueError(f"duplicate {name} run for {key[0]} seed {key[2]}")
        target[key] = run
    if set(singles) != set(pairs):
        raise ValueError("CP-SAT singles and CP-SAT pairs must cover the same streams")
    if not singles:
        raise ValueError("CP-SAT runs are missing")
    differences = []
    for key in sorted(singles, key=lambda item: (item[1], item[2], item[0])):
        single = singles[key]
        pair = pairs[key]
        order_count = _order_count(single)
        if _order_count(pair) != order_count:
            raise ValueError("paired CP-SAT runs must deliver the same orders")
        differences.append(
            SeedDifference(
                level=key[0],
                intensity_per_hour=key[1],
                seed=key[2],
                order_count=order_count,
                km_singles=_metric(single, "km_per_delivered_order"),
                km_pairs=_metric(pair, "km_per_delivered_order"),
                late_singles=_metric(single, "late_fraction"),
                late_pairs=_metric(pair, "late_fraction"),
            )
        )
    return tuple(differences)


def first_consistent_savings(diffs: Sequence[SeedDifference]) -> SavingsFinding:
    """Return the earliest measured block with a strict saving on every seed.

    Loads stay in increasing offered-load order. A later block does not extend
    the first one when a measured load in between fails the every-seed rule.
    ``later_block`` records that a separate later block exists.
    """

    groups = _loads_in_order(diffs)
    flags = [all(item.strict_saving for item in group) for group in groups]
    if True not in flags:
        return SavingsFinding(loads=(), later_block=False)
    start = flags.index(True)
    end = start
    while end + 1 < len(flags) and flags[end + 1]:
        end += 1
    loads = tuple(
        MeasuredLoad(name=group[0].level, intensity_per_hour=group[0].intensity_per_hour)
        for group in groups[start : end + 1]
    )
    return SavingsFinding(loads=loads, later_block=any(flags[end + 1 :]))


def plot_metric(
    path: Path,
    *,
    intensities: Sequence[float],
    series: Mapping[str, Sequence[float]],
    offsets: Mapping[str, Sequence[float]],
    ylabel: str,
    title: str,
    names: Sequence[str] = CONFIGURATION_NAMES,
) -> dict[str, list[float]]:
    """Draw one strategy series per name and return the x coordinates used."""

    loads = [float(value) for value in intensities]
    fig, ax = plt.subplots(figsize=(8.2, 4.6), layout="constrained")
    used: dict[str, list[float]] = {}
    ymax = 0.0
    separated = False
    for name in names:
        xs = [loads[index] + float(offsets[name][index]) for index in range(len(loads))]
        ys = [float(value) for value in series[name]]
        used[name] = xs
        separated = separated or any(abs(x - load) > 0 for x, load in zip(xs, loads))
        ymax = max(ymax, max(ys, default=0.0))
        # Keep the curves at their true loads. Only separate overlapping markers.
        ax.plot(loads, ys, color=_COLORS[name], linestyle=_LINESTYLES[name], linewidth=1.8)
        ax.plot(xs, ys, color=_COLORS[name], marker=_MARKERS[name], linestyle="none", zorder=3)
        ax.plot(
            [], [],
            color=_COLORS[name],
            marker=_MARKERS[name],
            linestyle=_LINESTYLES[name],
            linewidth=1.8,
            markersize=7,
            label=STRATEGY_LABELS[name],
        )
    xlabel = "Offered load (orders per hour)"
    if separated:
        xlabel += (
            "\nOverlapping markers are offset horizontally. "
            "The vertical position is the measured value."
        )
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    ax.set_xticks(loads)
    ys = [float(value) for values in series.values() for value in values]
    ymin = min(ys)
    if ymax == 0:
        ax.set_ylim(-0.05, 1)
    elif ymin >= 0 and (ymax - ymin) < 0.5 * ymax:
        pad = max((ymax - ymin) * 0.25, ymax * 0.05)
        ax.set_ylim(ymin - pad, ymax + pad)
    else:
        ax.set_ylim(-0.05 * ymax, ymax * 1.15)
        ax.set_yticks([tick for tick in ax.get_yticks() if 0 <= tick <= ymax * 1.15])
    ax.grid(True, axis="y", alpha=0.35)
    ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(1.02, 1.0))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return used


def write_report(
    source: Path,
    output: Path,
    *,
    sensitivity_runs: Sequence[Mapping] | None = None,
    sensitivity_factor: int = SENSITIVITY_FACTOR,
) -> Path:
    """Write ``report.md`` plus the two PNG charts into ``output``.

    When ``sensitivity_runs`` is omitted, both CP-SAT configurations are
    simulated again on the default grid with heavier waiting and lateness
    penalties.
    """

    payload = json.loads(Path(source).read_text(encoding="utf-8"))
    grid, runs = load_main_runs(payload)
    base = _weights_from_mapping(payload["weights"])
    factor = _factor(sensitivity_factor)
    if sensitivity_runs is None:
        limit = payload.get("time_limit_sec", DEFAULT_TIME_LIMIT_SEC)
        if limit is None:
            limit = math.inf
        produced = run_weight_sensitivity(
            base,
            factor=factor,
            grid=None,
            time_limit_sec=limit,
        )
        sensitivity = produced
    else:
        sensitivity = tuple(sensitivity_runs)
    _require_same_cp_sat_streams(runs, sensitivity)
    heavier = _shared_weights(sensitivity, configurations=CP_SAT_CONFIGURATIONS)
    _require_scaled(base, heavier, factor)
    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)
    chart_names = _write_charts(output_dir, runs)
    text = render_report(
        grid=grid,
        runs=runs,
        base=base,
        time_limit_sec=payload.get("time_limit_sec", DEFAULT_TIME_LIMIT_SEC),
        sensitivity=sensitivity,
        heavier=heavier,
        factor=factor,
        charts=chart_names,
    )
    destination = output_dir / "report.md"
    destination.write_text(text, encoding="utf-8")
    return destination


def load_main_runs(payload: Mapping) -> tuple[LoadGrid, tuple[dict, ...]]:
    """Accept the default main grid and reject any other set of streams."""

    if not isinstance(payload, Mapping):
        raise TypeError("main results must be a JSON object")
    if payload.get("schema") != "courier-batching-main-v1":
        raise ValueError("expected schema courier-batching-main-v1")
    grid = default_load_grid()
    runs = payload.get("runs")
    if not isinstance(runs, list) or isinstance(runs, (str, bytes)):
        raise TypeError("runs must be a list")
    expected = {
        (level.name, float(level.intensity_per_hour), seed, name)
        for level in grid.levels
        for seed in grid.seeds
        for name in CONFIGURATION_NAMES
    }
    seen: list[tuple] = []
    normalized: list[dict] = []
    for run in runs:
        if not isinstance(run, Mapping):
            raise TypeError("each run must be an object")
        missing = [field for field in _RUN_FIELDS if field not in run]
        if missing:
            raise ValueError(f"run is missing {missing[0]}")
        key = (_level_name(run), _intensity(run), _seed(run), _configuration(run))
        seen.append(key)
        normalized.append(dict(run))
        _order_count(run)
        for field in _METRIC_FIELDS:
            _metric(run, field)
        _weights_from_mapping(run["weights"])
    if len(seen) != len(set(seen)):
        raise ValueError("duplicate runs")
    if set(seen) != expected:
        raise ValueError("runs must be the default load grid for every strategy")
    if payload.get("case_count") != len(grid.levels) * len(grid.seeds):
        raise ValueError("case_count does not match the default load grid")
    if list(payload.get("seeds", [])) != list(grid.seeds):
        raise ValueError("seeds do not match the default load grid")
    if list(payload.get("configurations", [])) != list(CONFIGURATION_NAMES):
        raise ValueError("configurations do not match the four strategies")
    base = _weights_from_mapping(payload.get("weights"))
    for run in normalized:
        if _weights_from_mapping(run["weights"]) != base:
            raise ValueError("every main run must use the frozen weights")
        _require_shared_order_count(normalized, run)
    return grid, tuple(normalized)


def render_report(
    *,
    grid: LoadGrid,
    runs: Sequence[Mapping],
    base: CostWeights,
    time_limit_sec: float | None,
    sensitivity: Sequence[Mapping],
    heavier: CostWeights,
    factor: int,
    charts: Mapping[str, str],
) -> str:
    """Return the Markdown report. Chart names are paths relative to the file."""

    differences = seed_differences(runs)
    finding = first_consistent_savings(differences)
    sensitive = first_consistent_savings(seed_differences(sensitivity))
    capacity = single_trip_capacity_per_hour(
        area_half_side_km=grid.area_half_side_km,
        speed_km_per_min=grid.speed_km_per_min,
        courier_count=grid.courier_count,
    )
    peak = _loads_in_order(differences)[-1]
    changes = [item.late_change_pp for item in peak]
    sections = [
        "# Courier batching report",
        "",
        f"At {_load_text(peak[0].intensity_per_hour)} orders per hour, allowing pairs "
        f"changed the late delivery rate by {_mean(changes):+.2f} percentage points "
        f"on average compared with single-order CP-SAT. The individual changes were "
        + _join_names([f"{change:+.2f}" for change in changes])
        + " percentage points in seed order.",
        "",
        _range_paragraph(differences, finding),
        "",
        _setup_section(grid, base, time_limit_sec, capacity),
        "",
        _chart_section(
            runs,
            field="km_per_delivered_order",
            scale=1.0,
            filename=charts["km_per_delivered_order"],
            heading="Kilometers per order",
            alt="Kilometers per delivered order versus offered load",
            unit="km per order",
            tol=OVERLAP_ABS_TOL,
        ),
        "",
        _chart_section(
            runs,
            field="late_fraction",
            scale=100.0,
            filename=charts["late_fraction"],
            heading="Late delivery rate",
            alt="Late delivery rate versus offered load",
            unit="percent late",
            tol=OVERLAP_ABS_TOL * 100.0,
        ),
        "",
        "## Four metrics",
        "",
        "Each cell is the unweighted mean across seeds. Decision time is the mean of the per-run mean decision time, converted to milliseconds. Late rate is shown as a percent.",
        "",
        _metrics_table(runs),
        "",
        "## CP-SAT pairs versus CP-SAT singles",
        "",
        "Each row is one seed. Both configurations saw that seed's orders. Kilometers saved are singles minus pairs, so a positive number means pairs traveled less. Saved % is that difference divided by the singles distance. The late change is pairs minus singles, in percentage points. A negative late change means pairs delivered a smaller share late.",
        "",
        _difference_table(differences),
        "",
        _variability_table(differences),
        "",

        "## Limits",
        "",
        _limits_text(seed_count=len(grid.seeds), horizon_min=grid.horizon_min),
        "",
        "## Weight sensitivity",
        "",
        _sensitivity_section(
            differences,
            seed_differences(sensitivity),
            finding,
            sensitive,
            base=base,
            heavier=heavier,
            factor=factor,
            time_limit_sec=time_limit_sec,
        ),
        "",
    ]
    return "\n".join(sections)


def main(argv: Sequence[str] | None = None) -> None:
    """Write the report for one main-grid JSON file."""

    parser = argparse.ArgumentParser(
        description="Write the English load-comparison report from main-grid JSON."
    )
    parser.add_argument("--input", required=True, type=Path, help="Path to main.json")
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Directory for report.md and the PNG charts",
    )
    parser.add_argument(
        "--sensitivity-factor",
        type=int,
        default=SENSITIVITY_FACTOR,
        help="Multiplier for lateness, waiting age and deadline pressure",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    destination = write_report(
        args.input,
        args.output,
        sensitivity_factor=args.sensitivity_factor,
    )
    print(destination)


def _write_charts(output: Path, runs: Sequence[Mapping]) -> dict[str, str]:
    specs = (
        (
            "km_per_delivered_order",
            "km_per_order.png",
            1.0,
            "Kilometers per delivered order",
            "Kilometers per delivered order versus offered load",
            OVERLAP_ABS_TOL,
        ),
        (
            "late_fraction",
            "late_delivery_rate.png",
            100.0,
            "Late delivery rate (%)",
            "Late delivery rate versus offered load",
            OVERLAP_ABS_TOL * 100.0,
        ),
    )
    names: dict[str, str] = {}
    for field, filename, scale, ylabel, title, tol in specs:
        intensities, series = _mean_series(runs, field, scale)
        offsets = horizontal_offsets(intensities, series, abs_tol=tol)
        plot_metric(
            output / filename,
            intensities=intensities,
            series=series,
            offsets=offsets,
            ylabel=ylabel,
            title=title,
        )
        names[field] = filename
    return names


def _setup_section(
    grid: LoadGrid,
    base: CostWeights,
    time_limit_sec: float | None,
    capacity: float,
) -> str:
    rates = ", ".join(_load_text(level.intensity_per_hour) for level in grid.levels)
    names = ", ".join(level.name.replace("_", " ") for level in grid.levels)
    seeds = ", ".join(str(seed) for seed in grid.seeds)
    limit = "no time limit" if time_limit_sec is None else f"{time_limit_sec:g} s"
    return "\n".join(
        [
            "## Setup",
            "",
            (
                f"The frozen main comparison uses seeds {seeds} at {rates} orders per hour "
                f"({names}). The fleet has {grid.courier_count} couriers on a square of half-side "
                f"{grid.area_half_side_km:g} km, moving at {grid.speed_km_per_min:g} km per minute. "
                f"Each order is due {grid.deadline_slack_min:g} minutes after it is ready. "
                f"Arrivals run for {grid.horizon_min:g} minutes. The single-trip capacity estimate "
                f"for this fleet is {capacity:.1f} orders per hour."
            ),
            "",
            (
                f"Frozen weights are distance {base.distance}, lateness {base.lateness}, "
                f"waiting age {base.waiting_age} and deadline pressure {base.deadline_pressure}. "
                f"CP-SAT time limit on these runs: {limit}. Greedy ignores the weights. "
                "Hungarian and both CP-SAT configurations use them."
            ),
        ]
    )


def _chart_section(
    runs: Sequence[Mapping],
    *,
    field: str,
    scale: float,
    filename: str,
    heading: str,
    alt: str,
    unit: str,
    tol: float,
) -> str:
    intensities, series = _mean_series(runs, field, scale)
    labels = _load_labels(runs)
    note = _overlap_paragraph(intensities, labels, series, unit=unit, abs_tol=tol)
    return "\n".join(
        [
            f"## {heading}",
            "",
            f"![{alt}]({filename})",
            "",
            note,
        ]
    )


def _overlap_paragraph(
    intensities: Sequence[float],
    labels: Sequence[str],
    series: Mapping[str, Sequence[float]],
    *,
    unit: str,
    abs_tol: float,
) -> str:
    groups = []
    names = CONFIGURATION_NAMES
    for index, intensity in enumerate(intensities):
        clusters = [
            cluster
            for cluster in _value_clusters(
                names,
                [float(series[name][index]) for name in names],
                abs_tol,
            )
            if len(cluster) > 1
        ]
        signature = tuple(tuple(cluster) for cluster in clusters)
        groups.append((float(intensity), labels[index], signature))
    if all(not signature for _, _, signature in groups):
        return (
            "No strategy means coincide at the plotted tolerance, so every marker sits on its offered load. "
            "Line style and marker still identify the strategy when curves lie close together."
        )
    same = len({signature for _, _, signature in groups}) == 1
    if same:
        where = _join_loads(groups)
        named = _name_clusters(groups[0][2])
        return (
            f"At {where}, {named} coincide in {unit}. "
            "Those markers are offset horizontally so each series stays visible. "
            "The vertical position is the measured value, and the offered load is unchanged. "
            "Line style and marker identify the strategy."
        )
    lines = [
        "Some means coincide. Those markers are offset horizontally. The vertical position is the measured value, and the offered load is unchanged."
    ]
    for intensity, _label, signature in groups:
        if not signature:
            continue
        lines.append(
            f"At {_load_text(intensity)} orders per hour, {_name_clusters(signature)} coincide in {unit}."
        )
    return " ".join(lines)


def _metrics_table(runs: Sequence[Mapping]) -> str:
    header = (
        "| Load (orders/h) | Level | Strategy | km/order | Late rate (%) | "
        "Ready to delivery (min) | Decision (ms) |"
    )
    rule = "| --- | --- | --- | ---: | ---: | ---: | ---: |"
    rows = [header, rule]
    seen = []
    for run in runs:
        load = (_level_name(run), _intensity(run))
        if load not in seen:
            seen.append(load)
    seen.sort(key=lambda item: item[1])
    for level, intensity in seen:
        for name in CONFIGURATION_NAMES:
            matched = [
                item
                for item in runs
                if _level_name(item) == level
                and _intensity(item) == intensity
                and item["configuration"] == name
            ]
            rows.append(
                "| "
                + " | ".join(
                    [
                        _load_text(intensity),
                        level.replace("_", " "),
                        STRATEGY_LABELS[name],
                        f"{_mean([_metric(item, 'km_per_delivered_order') for item in matched]):.4f}",
                        f"{100.0 * _mean([_metric(item, 'late_fraction') for item in matched]):.2f}",
                        f"{_mean([_metric(item, 'mean_ready_to_delivery_min') for item in matched]):.2f}",
                        f"{1000.0 * _mean([_metric(item, 'mean_decision_sec') for item in matched]):.3f}",
                    ]
                )
                + " |"
            )
    return "\n".join(rows)


def _difference_table(diffs: Sequence[SeedDifference]) -> str:
    header = (
        "| Load (orders/h) | Seed | Orders | km singles | km pairs | km saved | "
        "Saved (%) | Late singles (%) | Late pairs (%) | Late change (pp) |"
    )
    rule = "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    rows = [header, rule]
    for item in diffs:
        saved = "n/a" if item.percent_saved is None else f"{item.percent_saved:.2f}"
        rows.append(
            "| "
            + " | ".join(
                [
                    _load_text(item.intensity_per_hour),
                    str(item.seed),
                    str(item.order_count),
                    f"{item.km_singles:.4f}",
                    f"{item.km_pairs:.4f}",
                    f"{item.km_saved:.4f}",
                    saved,
                    f"{100.0 * item.late_singles:.2f}",
                    f"{100.0 * item.late_pairs:.2f}",
                    f"{item.late_change_pp:+.2f}",
                ]
            )
            + " |"
        )
    return "\n".join(rows)


def _variability_table(diffs: Sequence[SeedDifference]) -> str:
    header = (
        "| Load (orders/h) | Saved % min | Saved % mean | Saved % max | "
        "Late change min (pp) | Late change mean (pp) | Late change max (pp) | Every seed saves |"
    )
    rule = "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    rows = [
        "Across seeds, percent savings and the late-rate change vary as follows. A load is marked yes only when every seed has a strict distance saving.",
        "",
        header,
        rule,
    ]
    for group in _loads_in_order(diffs):
        percents = [item.percent_saved for item in group]
        late = [item.late_change_pp for item in group]
        if any(value is None for value in percents):
            percent_cells = ("n/a", "n/a", "n/a")
        else:
            numbers = [float(value) for value in percents]
            percent_cells = (
                f"{min(numbers):.2f}",
                f"{_mean(numbers):.2f}",
                f"{max(numbers):.2f}",
            )
        rows.append(
            "| "
            + " | ".join(
                [
                    _load_text(group[0].intensity_per_hour),
                    *percent_cells,
                    f"{min(late):+.2f}",
                    f"{_mean(late):+.2f}",
                    f"{max(late):+.2f}",
                    "yes" if all(item.strict_saving for item in group) else "no",
                ]
            )
            + " |"
        )
    return "\n".join(rows)


def _range_paragraph(diffs: Sequence[SeedDifference], finding: SavingsFinding) -> str:
    rule = (
        f"A measured load counts only when CP-SAT pairs use fewer kilometers per order than "
        f"CP-SAT singles on every seed, by more than {SAVINGS_ABS_TOL_KM:g} km. "
        "A smaller difference is treated as a tie."
    )
    if not finding.found:
        return (
            f"{rule} No measured rate meets that rule. "
            "There is no first measured range of consistent savings."
        )
    start = finding.loads[0]
    end = finding.loads[-1]
    if start.intensity_per_hour == end.intensity_per_hour:
        span = (
            f"{_load_text(start.intensity_per_hour)} orders per hour "
            f"({start.name.replace('_', ' ')})"
        )
    else:
        span = (
            f"{_load_text(start.intensity_per_hour)} to {_load_text(end.intensity_per_hour)} "
            f"orders per hour ({start.name.replace('_', ' ')} through {end.name.replace('_', ' ')})"
        )
    inside = [
        item
        for item in diffs
        if any(item.intensity_per_hour == load.intensity_per_hour for load in finding.loads)
    ]
    late = [item.late_change_pp for item in inside]
    percents = [item.percent_saved for item in inside]
    percent_text = "Percent savings are undefined because a singles distance is not positive."
    if all(value is not None for value in percents):
        numbers = [float(value) for value in percents]
        percent_text = (
            f"Within this range, percent distance savings across seeds run from {min(numbers):.2f}% "
            f"to {max(numbers):.2f}% (unweighted mean {_mean(numbers):.2f}%)."
        )
    later = ""
    if finding.later_block:
        later = (
            " Later measured rates also save on every seed, but a measured rate between the blocks "
            "does not, so they are not part of this first range."
        )
    lowest = _loads_in_order(diffs)[0][0].intensity_per_hour
    if start.intensity_per_hour == lowest:
        edge = " This block starts at the lowest measured rate."
    else:
        edge = " Measured rates below this block do not show consistent savings."
    return (
        f"{rule} The first measured range of consistent savings is {span}.{edge}{later} "
        f"{percent_text} The change in late delivery rate inside the range runs from "
        f"{min(late):+.2f} to {max(late):+.2f} percentage points across seeds "
        f"(unweighted mean {_mean(late):+.2f} percentage points)."
    )


def _limits_text(*, seed_count: int, horizon_min: float) -> str:
    sentences = [
        f"The measured comparison uses {seed_count} seeds and {horizon_min:g} minutes of arrivals.",
    ]
    if seed_count == 3 and horizon_min == 60:
        sentences.append(
            "Three seeds can show that a saving appears in every measured stream, and they are too few to estimate how often that would happen on other streams."
        )
        sentences.append(
            "One hour is the arrival horizon. It does not show that the same offered load stays sustainable after arrivals stop, even though deliveries after the horizon stay in the metrics."
        )
    sentences.append(
        "There is no extrapolated threshold. The range, if any, is only a block of measured rates. Rates between those points, below the lowest measured rate, and above the highest measured rate are not inferred."
    )
    return " ".join(sentences)


def _sensitivity_section(
    baseline: Sequence[SeedDifference],
    heavier_diffs: Sequence[SeedDifference],
    baseline_finding: SavingsFinding,
    heavier_finding: SavingsFinding,
    *,
    base: CostWeights,
    heavier: CostWeights,
    factor: int,
    time_limit_sec: float | None,
) -> str:
    limit = "no time limit" if time_limit_sec is None else f"{time_limit_sec:g} s"
    intro = (
        f"The check calls run_grid on the same default streams, seeds and rates as the frozen comparison. "
        f"Only CP-SAT singles and CP-SAT pairs are repeated. Lateness, waiting age and deadline pressure "
        f"are multiplied by {factor}: lateness {base.lateness} to {heavier.lateness}, "
        f"waiting age {base.waiting_age} to {heavier.waiting_age}, "
        f"deadline pressure {base.deadline_pressure} to {heavier.deadline_pressure}. "
        f"Distance stays at {base.distance}. The CP-SAT time limit stays {limit}."
    )
    header = (
        "| Load (orders/h) | Frozen saved % mean | Heavier saved % mean | "
        "Frozen every seed | Heavier every seed |"
    )
    rule = "| --- | ---: | ---: | --- | --- |"
    rows = [header, rule]
    by_load = {group[0].intensity_per_hour: group for group in _loads_in_order(heavier_diffs)}
    for group in _loads_in_order(baseline):
        other = by_load[group[0].intensity_per_hour]
        rows.append(
            "| "
            + " | ".join(
                [
                    _load_text(group[0].intensity_per_hour),
                    _percent_mean(group),
                    _percent_mean(other),
                    "yes" if all(item.strict_saving for item in group) else "no",
                    "yes" if all(item.strict_saving for item in other) else "no",
                ]
            )
            + " |"
        )
    return "\n".join(
        [
            intro,
            "",
            "\n".join(rows),
            "",
            _shift_paragraph(baseline_finding, heavier_finding),
        ]
    )


def _shift_paragraph(baseline: SavingsFinding, heavier: SavingsFinding) -> str:
    before = _span_text(baseline)
    after = _span_text(heavier)
    if before == after:
        if baseline.found:
            return (
                f"The first measured range does not shift. It remains {before} "
                "under the heavier waiting and lateness penalties."
            )
        return (
            "Neither weight set has a first measured range of consistent savings, so there is no shift."
        )
    return (
        f"The first measured range shifts from {before} under the frozen weights "
        f"to {after} under the heavier waiting and lateness penalties."
    )


def _span_text(finding: SavingsFinding) -> str:
    if not finding.found:
        return "none"
    start = finding.loads[0]
    end = finding.loads[-1]
    if start.intensity_per_hour == end.intensity_per_hour:
        return f"{_load_text(start.intensity_per_hour)} orders per hour"
    return (
        f"{_load_text(start.intensity_per_hour)} to "
        f"{_load_text(end.intensity_per_hour)} orders per hour"
    )


def _percent_mean(group: Sequence[SeedDifference]) -> str:
    values = [item.percent_saved for item in group]
    if any(value is None for value in values):
        return "n/a"
    return f"{_mean([float(value) for value in values]):.2f}"


def _mean_series(
    runs: Sequence[Mapping],
    field: str,
    scale: float,
) -> tuple[list[float], dict[str, list[float]]]:
    loads: list[tuple[str, float]] = []
    for run in runs:
        key = (_level_name(run), _intensity(run))
        if key not in loads:
            loads.append(key)
    loads.sort(key=lambda item: item[1])
    intensities = [intensity for _, intensity in loads]
    series = {name: [] for name in CONFIGURATION_NAMES}
    for level, intensity in loads:
        for name in CONFIGURATION_NAMES:
            matched = [
                run
                for run in runs
                if _level_name(run) == level
                and _intensity(run) == intensity
                and run["configuration"] == name
            ]
            if not matched:
                raise ValueError(f"missing {name} runs at {level}")
            series[name].append(scale * _mean([_metric(run, field) for run in matched]))
    return intensities, series


def _load_labels(runs: Sequence[Mapping]) -> list[str]:
    loads: list[tuple[str, float]] = []
    for run in runs:
        key = (_level_name(run), _intensity(run))
        if key not in loads:
            loads.append(key)
    loads.sort(key=lambda item: item[1])
    return [name.replace("_", " ") for name, _intensity_value in loads]


def _loads_in_order(diffs: Sequence[SeedDifference]) -> list[list[SeedDifference]]:
    groups: list[list[SeedDifference]] = []
    index: dict[float, list[SeedDifference]] = {}
    for item in diffs:
        group = index.get(item.intensity_per_hour)
        if group is None:
            group = []
            index[item.intensity_per_hour] = group
            groups.append(group)
        group.append(item)
    groups.sort(key=lambda group: group[0].intensity_per_hour)
    for group in groups:
        group.sort(key=lambda item: item.seed)
        if len({item.level for item in group}) != 1:
            raise ValueError("one offered load must have one level name")
    return groups


def _value_clusters(
    names: Sequence[str],
    values: Sequence[float],
    abs_tol: float,
) -> list[list[str]]:
    order = sorted(range(len(names)), key=lambda index: (values[index], names[index]))
    clusters: list[list[str]] = []
    current = [names[order[0]]]
    anchor = values[order[0]]
    for index in order[1:]:
        if abs(values[index] - anchor) <= abs_tol:
            current.append(names[index])
        else:
            clusters.append(current)
            current = [names[index]]
            anchor = values[index]
    clusters.append(current)
    rank = {name: index for index, name in enumerate(CONFIGURATION_NAMES)}
    for cluster in clusters:
        cluster.sort(key=lambda name: rank[name])
    return clusters


def _name_clusters(signature: Sequence[Sequence[str]]) -> str:
    parts = []
    for cluster in signature:
        parts.append(_join_names(tuple(STRATEGY_LABELS[name] for name in cluster)))
    if len(parts) == 1:
        return parts[0]
    return "; ".join(parts)


def _join_names(names: Sequence[str]) -> str:
    items = list(names)
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f" and {items[-1]}"


def _join_loads(groups: Sequence[tuple[float, str, tuple]]) -> str:
    texts = [f"{_load_text(intensity)} orders per hour" for intensity, _, _signature in groups]
    return _join_names(texts)


def _require_same_cp_sat_streams(main_runs: Sequence[Mapping], sensitivity: Sequence[Mapping]) -> None:
    def keys(runs: Sequence[Mapping]) -> set[tuple]:
        found = set()
        for run in runs:
            if run.get("configuration") not in CP_SAT_CONFIGURATIONS:
                continue
            found.add((_level_name(run), _intensity(run), _seed(run), run["configuration"]))
        return found

    if keys(main_runs) != keys(sensitivity):
        raise ValueError("sensitivity runs must repeat the main CP-SAT streams")


def _shared_weights(
    runs: Sequence[Mapping],
    *,
    configurations: Sequence[str],
) -> CostWeights:
    found: list[CostWeights] = []
    for run in runs:
        if run.get("configuration") not in configurations:
            continue
        found.append(_weights_from_mapping(run.get("weights")))
    if not found:
        raise ValueError("weights are missing")
    first = found[0]
    if any(item != first for item in found):
        raise ValueError("sensitivity runs must share one weight set")
    return first


def _require_scaled(base: CostWeights, heavier: CostWeights, factor: int) -> None:
    if heavier.distance != base.distance:
        raise ValueError("sensitivity must keep the distance weight")
    for name in _WAITING_FIELDS:
        if getattr(heavier, name) != getattr(base, name) * factor:
            raise ValueError(f"sensitivity {name} must be {factor} times the frozen weight")


def _require_shared_order_count(runs: Sequence[Mapping], run: Mapping) -> None:
    matches = [
        other["order_count"]
        for other in runs
        if _level_name(other) == _level_name(run) and _seed(other) == _seed(run)
    ]
    if any(count != run["order_count"] for count in matches):
        raise ValueError("strategies on one stream must share the order count")


def _weights_from_mapping(value: object) -> CostWeights:
    if not isinstance(value, Mapping):
        raise TypeError("weights must be an object")
    if set(value) != set(_WEIGHT_FIELDS):
        raise ValueError(
            "weights must contain distance, lateness, waiting_age and deadline_pressure"
        )
    numbers = []
    for name in _WEIGHT_FIELDS:
        item = value[name]
        if type(item) is not int or isinstance(item, bool):
            raise TypeError(f"{name} must be an integer")
        numbers.append(item)
    return CostWeights(
        distance=numbers[0],
        lateness=numbers[1],
        waiting_age=numbers[2],
        deadline_pressure=numbers[3],
    )


def _configuration(run: Mapping) -> str:
    name = run.get("configuration")
    if name not in CONFIGURATION_NAMES:
        raise ValueError(f"unknown configuration {name!r}")
    return str(name)


def _level_name(run: Mapping) -> str:
    name = run.get("level")
    if type(name) is not str or name == "":
        raise ValueError("level must be a non-empty string")
    return name


def _intensity(run: Mapping) -> float:
    return _number(run, "intensity_per_hour")


def _seed(run: Mapping) -> int:
    value = run.get("seed")
    if type(value) is not int or isinstance(value, bool) or value < 0:
        raise ValueError("seed must be a nonnegative integer")
    return value


def _order_count(run: Mapping) -> int:
    value = run.get("order_count")
    if type(value) is not int or isinstance(value, bool) or value < 0:
        raise ValueError("order_count must be a nonnegative integer")
    return value


def _metric(run: Mapping, field: str) -> float:
    return _number(run, field)


def _number(run: Mapping, field: str) -> float:
    value = run.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def _factor(value: int) -> int:
    if type(value) is not int or isinstance(value, bool) or value < 2:
        raise ValueError("factor must be an integer of at least 2")
    return value


def _increasing(intensities: Sequence[float]) -> list[float]:
    loads = [float(value) for value in intensities]
    if not loads:
        raise ValueError("offered loads must not be empty")
    if any(loads[index] >= loads[index + 1] for index in range(len(loads) - 1)):
        raise ValueError("offered loads must be strictly increasing")
    return loads


def _neighbor_gap(intensities: Sequence[float]) -> float:
    if len(intensities) == 1:
        return 1.0
    return min(intensities[index + 1] - intensities[index] for index in range(len(intensities) - 1))


def _load_text(intensity: float) -> str:
    return format(intensity, "g")


def _mean(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("mean of an empty series")
    return sum(values) / len(values)


if __name__ == "__main__":
    main()
