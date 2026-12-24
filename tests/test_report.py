"""Load-comparison report: charts, paired CP-SAT differences and weight sensitivity."""

import json
import math
from pathlib import Path

import pytest

from courier_batching.costs import CostWeights
from courier_batching.load import CONFIGURATION_NAMES, LoadGrid, LoadLevel, default_load_grid
from courier_batching.report import (
    SAVINGS_ABS_TOL_KM,
    CP_SAT_CONFIGURATIONS,
    SeedDifference,
    first_consistent_savings,
    horizontal_offsets,
    main,
    plot_metric,
    run_weight_sensitivity,
    scale_waiting_and_lateness,
    write_report,
)
from courier_batching.report import _overlap_paragraph


def test_coincident_series_are_offset_and_a_unique_series_stays_on_the_load():
    """Three identical distances move apart. The pair series, which differs, does not."""

    intensities = [20.0, 30.0]
    series = {name: [3.0, 3.0] for name in CONFIGURATION_NAMES}
    series["cp_sat_pairs"] = [2.0, 2.5]

    offsets = horizontal_offsets(intensities, series)

    assert offsets["cp_sat_pairs"] == [0.0, 0.0]
    spread = [offsets[name][0] for name in ("greedy", "hungarian", "cp_sat_singles")]
    assert len(set(spread)) == 3
    assert sum(spread) == pytest.approx(0.0)
    assert spread == sorted(spread)
    assert max(abs(value) for value in spread) < 5


def test_plot_uses_those_offsets(tmp_path: Path):
    """The drawn x coordinates keep coincident strategies from stacking."""

    intensities = [20.0, 30.0]
    series = {name: [1.0, 1.0] for name in CONFIGURATION_NAMES}
    series["cp_sat_pairs"] = [0.4, 0.4]
    offsets = horizontal_offsets(intensities, series)

    used = plot_metric(
        tmp_path / "km_per_order.png",
        intensities=intensities,
        series=series,
        offsets=offsets,
        ylabel="Kilometers per delivered order",
        title="Kilometers per delivered order versus offered load",
    )

    assert used["greedy"][0] != used["hungarian"][0]
    assert used["cp_sat_pairs"][0] == pytest.approx(20.0)
    assert (tmp_path / "km_per_order.png").read_bytes().startswith(b"\x89PNG")


def test_overlap_note_names_each_load_when_the_groups_change():
    """A shared value at one rate and a different shared value at the next are both named."""

    text = _overlap_paragraph(
        [20.0, 30.0],
        ["normal", "moderate"],
        {
            "greedy": [1.0, 1.0],
            "hungarian": [1.0, 2.0],
            "cp_sat_singles": [1.0, 2.0],
            "cp_sat_pairs": [0.5, 2.0],
        },
        unit="km per order",
        abs_tol=1e-9,
    )

    assert "offset horizontally" in text
    assert "20 orders per hour" in text
    assert "30 orders per hour" in text
    assert "Greedy, Hungarian and CP-SAT singles" in text
    assert "Hungarian, CP-SAT singles and CP-SAT pairs" in text


def test_strict_saving_ignores_float_dust_and_stops_at_the_first_gap():
    """A difference of 1e-6 km is a tie. A later block does not extend the first range."""

    dust = _difference(intensity=20, seed=1, km_pairs=2.0 - 1e-7)
    boundary = _difference(intensity=20, seed=1, km_pairs=2.0 - SAVINGS_ABS_TOL_KM)
    clear = _difference(intensity=20, seed=1, km_pairs=2.0 - 1e-5)
    assert not dust.strict_saving
    assert not boundary.strict_saving
    assert clear.strict_saving

    diffs = []
    for intensity, saving_seeds in ((20.0, {1, 2, 3}), (30.0, {1, 2}), (40.0, {1, 2, 3})):
        for seed in (1, 2, 3):
            km_pairs = 1.0 if seed in saving_seeds else 2.0
            diffs.append(_difference(intensity=intensity, seed=seed, km_pairs=km_pairs))

    finding = first_consistent_savings(diffs)

    assert [load.intensity_per_hour for load in finding.loads] == [20.0]
    assert finding.later_block is True
    assert not first_consistent_savings(
        [_difference(intensity=20, seed=seed, km_pairs=2.0) for seed in (1, 2, 3)]
    ).found


def test_report_tables_charts_and_states_when_the_range_shifts(tmp_path: Path):
    """Means, within-seed savings and a heavier-penalty shift are written in English."""

    payload = _payload()
    source = tmp_path / "main.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    destination = write_report(
        source,
        tmp_path / "out",
        sensitivity_runs=_sensitivity(payload, pair_km=3.0),
    )
    text = destination.read_text(encoding="utf-8")

    assert destination.name == "report.md"
    assert "![Kilometers per delivered order versus offered load](km_per_order.png)" in text
    assert "![Late delivery rate versus offered load](late_delivery_rate.png)" in text
    assert (tmp_path / "out" / "km_per_order.png").read_bytes().startswith(b"\x89PNG")
    assert (tmp_path / "out" / "late_delivery_rate.png").read_bytes().startswith(b"\x89PNG")
    assert "Greedy, Hungarian and CP-SAT singles" in text
    assert "offset horizontally" in text
    assert "| 20 | normal | CP-SAT singles | 3.0000 | 13.33 | 5.00 | 0.200 |" in text
    assert "| 20 | 1 | 11 | 3.0000 | 2.4000 | 0.6000 | 20.00 | 10.00 | 10.00 | +0.00 |" in text
    assert "| 20 | 20.00 | 34.44 | 50.00 | -10.00 | -5.00 | +0.00 | yes |" in text
    assert "The first measured range of consistent savings is 20 to 60 orders per hour" in text
    assert "percentage points" in text
    assert "Three seeds" in text
    assert "One hour" in text
    assert "no extrapolated threshold" in text
    assert "run_grid" in text
    assert (
        "The first measured range shifts from 20 to 60 orders per hour under the frozen weights "
        "to none under the heavier waiting and lateness penalties."
    ) in text
    with pytest.raises(ValueError, match="default load grid"):
        write_report(
            _write(tmp_path / "short.json", {**payload, "runs": payload["runs"][:4]}),
            tmp_path / "rejected",
            sensitivity_runs=(),
        )


def test_report_states_when_heavier_penalties_do_not_move_the_range(tmp_path: Path):
    """The same every-seed block under both weight sets is reported as no shift."""

    payload = _payload()
    source = _write(tmp_path / "main.json", payload)

    text = write_report(
        source,
        tmp_path / "out",
        sensitivity_runs=_sensitivity(payload, pair_km=None),
    ).read_text(encoding="utf-8")

    assert (
        "The first measured range does not shift. It remains 20 to 60 orders per hour "
        "under the heavier waiting and lateness penalties."
    ) in text


def test_weight_sensitivity_reruns_only_cp_sat_with_heavier_penalties():
    """run_grid sees the scaled waiting and lateness weights on the requested streams."""

    base = CostWeights(distance=5, lateness=10, waiting_age=1, deadline_pressure=1)
    grid = LoadGrid(
        levels=(LoadLevel(name="short", intensity_per_hour=60.0),),
        seeds=(1,),
        courier_count=2,
        horizon_min=5.0,
        area_half_side_km=1.0,
        speed_km_per_min=0.5,
        deadline_slack_min=30.0,
    )

    scaled = scale_waiting_and_lateness(base, 5)
    records = run_weight_sensitivity(base, factor=5, grid=grid, time_limit_sec=math.inf)

    assert scaled == CostWeights(distance=5, lateness=50, waiting_age=5, deadline_pressure=5)
    assert [record["configuration"] for record in records] == list(CP_SAT_CONFIGURATIONS)
    assert {record["phase"] for record in records} == {"sensitivity"}
    assert {record["seed"] for record in records} == {1}
    assert all(record["weights"] == scaled.__dict__ for record in records)
    assert all(record["time_limit_sec"] is None for record in records)
    with pytest.raises(ValueError, match="factor"):
        scale_waiting_and_lateness(base, 1)


def test_cli_writes_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The module CLI passes the frozen weights into the sensitivity rerun."""

    payload = _payload()
    source = _write(tmp_path / "main.json", payload)
    seen = {}

    def fake(weights, *, factor, grid, time_limit_sec):
        seen["weights"] = weights
        seen["factor"] = factor
        seen["grid"] = grid
        seen["time_limit_sec"] = time_limit_sec
        return tuple(_sensitivity(payload, pair_km=None))

    monkeypatch.setattr("courier_batching.report.run_weight_sensitivity", fake)

    main(["--input", str(source), "--output", str(tmp_path / "cli")])

    assert seen["weights"] == CostWeights(distance=5, lateness=10, waiting_age=1, deadline_pressure=1)
    assert seen["factor"] == 5
    assert seen["grid"] is None
    assert seen["time_limit_sec"] == 1.0
    assert (tmp_path / "cli" / "report.md").exists()


def _payload() -> dict:
    grid = default_load_grid()
    weights = {"distance": 5, "lateness": 10, "waiting_age": 1, "deadline_pressure": 1}
    pair_km = {1: 2.4, 2: 2.0, 3: 1.5}
    pair_late = {1: 0.10, 2: 0.05, 3: 0.10}
    single_late = {1: 0.10, 2: 0.10, 3: 0.20}
    decision = {"greedy": 0.0, "hungarian": 0.00001, "cp_sat_singles": 0.0002, "cp_sat_pairs": 0.0004}
    runs = []
    for level in grid.levels:
        for seed in grid.seeds:
            for name in CONFIGURATION_NAMES:
                runs.append(
                    {
                        "level": level.name,
                        "intensity_per_hour": level.intensity_per_hour,
                        "seed": seed,
                        "configuration": name,
                        "order_count": 10 + seed,
                        "weights": dict(weights),
                        "km_per_delivered_order": pair_km[seed] if name == "cp_sat_pairs" else 3.0,
                        "late_fraction": pair_late[seed] if name == "cp_sat_pairs" else single_late[seed],
                        "mean_ready_to_delivery_min": 5.0,
                        "mean_decision_sec": decision[name],
                    }
                )
    return {
        "schema": "courier-batching-main-v1",
        "weights": weights,
        "time_limit_sec": 1.0,
        "seeds": list(grid.seeds),
        "case_count": len(grid.levels) * len(grid.seeds),
        "configurations": list(CONFIGURATION_NAMES),
        "runs": runs,
    }


def _sensitivity(payload: dict, *, pair_km: float | None) -> list[dict]:
    heavier = {"distance": 5, "lateness": 50, "waiting_age": 5, "deadline_pressure": 5}
    rows = []
    for run in payload["runs"]:
        if run["configuration"] not in CP_SAT_CONFIGURATIONS:
            continue
        row = dict(run)
        row["weights"] = dict(heavier)
        row["phase"] = "sensitivity"
        if pair_km is not None and run["configuration"] == "cp_sat_pairs":
            row["km_per_delivered_order"] = pair_km
        rows.append(row)
    return rows


def _difference(*, intensity: float, seed: int, km_pairs: float) -> SeedDifference:
    return SeedDifference(
        level="normal" if intensity == 20 else f"load-{intensity:g}",
        intensity_per_hour=intensity,
        seed=seed,
        order_count=10,
        km_singles=2.0,
        km_pairs=km_pairs,
        late_singles=0.0,
        late_pairs=0.0,
    )


def _write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path
