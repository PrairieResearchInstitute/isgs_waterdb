# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = ["isgs_dagster", "matplotlib>=3.8"]
#
# [tool.uv.sources]
# isgs_dagster = { path = "..", editable = true }
# ///
"""Load a BaroTROLL barologger CSV, run quality checks and plot diagnostics.

For developing and validating barometric correction algorithms against local
files. The ``BaroCorrectedLevels`` asset reads the same format from S3 with
``isgs_dagster.baro.read_baro_csv``, so what you validate here is what runs in
production.

Command line (from anywhere; uv builds the environment on first run)::

    uv run isgs_dagster/scripts/read_baro.py "data/IllinoisBeach Example/INS_2_BAROLT_BARO_20260421.csv"

This prints the log metadata and a table of quality checks, and writes
``diagnostics.png`` to ``<csv name>_diagnostics/`` (change with ``--out-dir``,
or add ``--show`` to open the plots in a window).

To try a depth compensation algorithm, add a level logger export, and
optionally WinSitu's own baro-merged export of it to compare against::

    uv run isgs_dagster/scripts/read_baro.py \\
        data/BaroMerge/INS_98_BAR98_BARO_20260225.csv \\
        data/BaroMerge/INS_98_A_SW_20260225_RAW.csv \\
        --expected data/BaroMerge/INS_98_A_SW_20260225_BAROMERGED.csv

Every level reading goes through ``isgs_dagster.baro.compensate_depths``, which
calls ``isgs_dagster.baro.compensate_depth`` (the function to implement) with
the logger's depth and temperature and the barologger's pressure and
temperature at that instant: the same code the ``BaroCorrectedLevels`` asset
will run. Results go to ``compensated.csv`` and ``compensation.png``.

From your own scripts or notebooks, install the package editable and import the
reader directly::

    uv run --with-editable ./isgs_dagster jupyter lab      # from the repo root

    from pathlib import Path
    from isgs_dagster.baro import read_baro_file

    baro_log = read_baro_file(Path("INS_2_BAROLT_BARO_20260421.csv"))
    baro_log.device, baro_log.serial_number, baro_log.time_zone
    for reading in baro_log.readings:
        reading.utc_ms, reading.barometric_pressure_psi, reading.temperature_c
    baro_log.pressure_spline(1761937200000)      # PSI at any UTC epoch ms in range
    baro_log.temperature_spline(1761937200000)   # °C (None if the log has no temperatures)

``reading.timestamp`` is the logger's own naive clock time; ``reading.utc_ms``
is the same instant in UTC epoch milliseconds. Both splines are scipy
``PchipInterpolator`` objects over ``utc_ms`` (shape-preserving: they never
overshoot between readings) and return NaN outside the logged range.
"""

import argparse
import csv
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib
import numpy as np
from scipy.interpolate import PchipInterpolator

from isgs_dagster.baro import (
    BaroLog,
    CompensatedDepth,
    compensate_depths,
    make_interpolator,
    read_baro_file,
)
from isgs_dagster.level import LevelLog, LevelReading, read_level_file

# Quality-check thresholds. These are starting points for review, not agreed
# ISGS standards; adjust them as the correction method is validated.
PLAUSIBLE_PSI = (13.5, 15.2)  # station pressure range treated as physically plausible
PLAUSIBLE_C = (-40.0, 60.0)  # logger temperature range treated as plausible
MAX_RATE_PSI_PER_HOUR = 0.1  # faster change than this is flagged as a spike
GAP_FACTOR = 1.5  # an interval longer than this x the usual interval is a gap
CLOCK_TOLERANCE_S = 2.0  # allowed disagreement between timestamps and elapsed seconds
HOLDOUT_WARN_PSI = 0.01  # max pressure hold-out interpolation error before warning
SPLINE_VS_LINEAR_WARN_PSI = 0.005  # max pressure midpoint spline/linear gap before warning
TEMP_HOLDOUT_WARN_C = 1.0  # max temperature hold-out interpolation error before warning
TEMP_SPLINE_VS_LINEAR_WARN_C = 0.5  # max temperature midpoint spline/linear gap before warning
# Comparison against WinSitu's baro-merged export, which rounds to 3 decimals.
EXPECTED_BARO_TOLERANCE_PSI = 0.0015  # our interpolated baro vs the merged file's
EXPECTED_DEPTH_TOLERANCE_M = 0.0015  # our compensated depth vs the merged file's

PREVIEW_ROWS = 5
MS_PER_HOUR = 3_600_000
ZOOM_HALF_WIDTH_MS = 36 * MS_PER_HOUR


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # PASS | WARN | FAIL
    detail: str


@dataclass(frozen=True)
class Series:
    """The log as numpy arrays; each measured channel drops its blank readings."""

    t_ms: np.ndarray  # every reading, UTC epoch ms
    elapsed_s: np.ndarray  # NaN where blank
    pressure_t_ms: np.ndarray  # readings that have a pressure
    pressure_psi: np.ndarray
    temperature_t_ms: np.ndarray  # readings that have a temperature
    temperature_c: np.ndarray


def load_baro_log(path: str | Path) -> BaroLog:
    """Read a barologger CSV into the asset's ``BaroLog`` (metadata, readings, splines)."""
    return read_baro_file(Path(path))


def _nan_if_none(values: list[float | None]) -> np.ndarray:
    return np.array([np.nan if v is None else v for v in values], dtype=np.float64)


def to_series(baro_log: BaroLog) -> Series:
    readings = baro_log.readings
    t_ms = np.array([r.utc_ms for r in readings], dtype=np.int64)
    pressure = _nan_if_none([r.barometric_pressure_psi for r in readings])
    temperature = _nan_if_none([r.temperature_c for r in readings])
    has_pressure, has_temperature = ~np.isnan(pressure), ~np.isnan(temperature)
    return Series(
        t_ms=t_ms,
        elapsed_s=_nan_if_none([r.elapsed_seconds for r in readings]),
        pressure_t_ms=t_ms[has_pressure],
        pressure_psi=pressure[has_pressure],
        temperature_t_ms=t_ms[has_temperature],
        temperature_c=temperature[has_temperature],
    )


def _utc(t_ms: float) -> str:
    return str(np.datetime64(int(t_ms), "ms").astype("datetime64[m]")) + "Z"


def _gaps(series: Series) -> tuple[float, np.ndarray]:
    """Usual sampling interval (ms) and the indices i where t[i] -> t[i+1] is a gap."""
    intervals = np.diff(series.t_ms)
    usual = float(np.median(intervals))
    return usual, np.flatnonzero(intervals > GAP_FACTOR * usual)


def _spikes(series: Series) -> tuple[np.ndarray, np.ndarray]:
    """Rate of change (PSI/h) between consecutive pressures, and indices over the limit."""
    rate = np.diff(series.pressure_psi) / (np.diff(series.pressure_t_ms) / MS_PER_HOUR)
    return rate, np.flatnonzero(np.abs(rate) > MAX_RATE_PSI_PER_HOUR)


def _holdout(t_ms: np.ndarray, values: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fit on even-indexed samples, predict the odd ones.

    Returns the held-out times and the spline and linear interpolation errors
    there; a proxy for how well each method fills in between real samples.
    Empty when there are too few samples to hold any out.
    """
    t = t_ms.astype(np.float64)
    train_t, train_v = t[::2], values[::2]
    test_t, test_v = t[1::2], values[1::2]
    if train_t.size < 2:
        empty = np.array([], dtype=np.float64)
        return empty, empty, empty
    inside = test_t < train_t[-1]
    test_t, test_v = test_t[inside], test_v[inside]
    spline_err = make_interpolator(train_t, train_v)(test_t) - test_v
    linear_err = np.interp(test_t, train_t, train_v) - test_v
    return test_t, spline_err, linear_err


def _midpoint_disagreement(
    spline: PchipInterpolator, t_ms: np.ndarray, values: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Spline minus straight-line value halfway between each pair of samples."""
    t = t_ms.astype(np.float64)
    mid_t = (t[:-1] + t[1:]) / 2
    return mid_t, spline(mid_t) - (values[:-1] + values[1:]) / 2


def _interpolation_checks(
    label: str,
    unit: str,
    spline: PchipInterpolator,
    t_ms: np.ndarray,
    values: np.ndarray,
    holdout_warn: float,
    midpoint_warn: float,
) -> list[Check]:
    """Hold-out error and spline-vs-linear checks for one channel."""
    checks: list[Check] = []
    _, spline_err, linear_err = _holdout(t_ms, values)
    if spline_err.size:
        spline_max = float(np.nanmax(np.abs(spline_err)))
        linear_max = float(np.nanmax(np.abs(linear_err)))
        checks.append(
            Check(
                f"{label} hold-out error",
                "WARN" if spline_max > holdout_warn else "PASS",
                f"spline RMS {np.sqrt(np.nanmean(spline_err**2)):.4f} / max {spline_max:.4f} "
                f"{unit}; linear RMS {np.sqrt(np.nanmean(linear_err**2)):.4f} / max "
                f"{linear_max:.4f} {unit}",
            )
        )
    else:
        checks.append(Check(f"{label} hold-out error", "WARN", "too few readings to hold out"))

    mid_t, disagreement = _midpoint_disagreement(spline, t_ms, values)
    worst = int(np.argmax(np.abs(disagreement)))
    checks.append(
        Check(
            f"{label} spline vs linear",
            "WARN" if abs(disagreement[worst]) > midpoint_warn else "PASS",
            f"midpoints differ by at most {abs(disagreement[worst]):.4f} {unit}, "
            f"at {_utc(mid_t[worst])}",
        )
    )
    return checks


def _range_check(label: str, unit: str, values: np.ndarray, bounds: tuple[float, float]) -> Check:
    low, high = bounds
    outside = int(np.count_nonzero((values < low) | (values > high)))
    return Check(
        f"{label} range",
        "FAIL" if outside else "PASS",
        f"{values.min():.3f}-{values.max():.3f} {unit}; {outside} outside {low}-{high}",
    )


def _blank_check(label: str, blank: int, note: str) -> Check:
    return Check(f"blank {label}s", "WARN" if blank else "PASS", f"{blank} reading(s) {note}")


def quality_checks(baro_log: BaroLog, series: Series) -> list[Check]:
    checks: list[Check] = []
    n = len(series.t_ms)

    if baro_log.record_count is None:
        checks.append(Check("record count", "WARN", f"{n} read; file declares no Record Count"))
    elif baro_log.record_count != n:
        checks.append(
            Check("record count", "FAIL", f"{n} read but file declares {baro_log.record_count}")
        )
    else:
        checks.append(Check("record count", "PASS", f"{n} read, matches declared"))

    usual, gaps = _gaps(series)
    if gaps.size:
        widest = gaps[np.argmax(np.diff(series.t_ms)[gaps])]
        hours = (series.t_ms[widest + 1] - series.t_ms[widest]) / MS_PER_HOUR
        detail = (
            f"{gaps.size} gap(s) > {GAP_FACTOR}x the {usual / 60000:g} min interval; "
            f"widest {hours:g} h from {_utc(series.t_ms[widest])}"
        )
        checks.append(Check("sampling gaps", "WARN", detail))
    else:
        checks.append(Check("sampling gaps", "PASS", f"steady {usual / 60000:g} min interval"))

    if np.isnan(series.elapsed_s).any():
        checks.append(Check("clock vs elapsed", "WARN", "some readings have no elapsed seconds"))
    else:
        drift = (series.t_ms - series.t_ms[0]) / 1000 - (series.elapsed_s - series.elapsed_s[0])
        worst = float(np.max(np.abs(drift)))
        checks.append(
            Check(
                "clock vs elapsed",
                "WARN" if worst > CLOCK_TOLERANCE_S else "PASS",
                f"timestamps and elapsed seconds differ by at most {worst:.3f} s",
            )
        )

    # Pressure
    checks.append(
        _blank_check("pressure", n - len(series.pressure_psi), "with no pressure (skipped)")
    )
    checks.append(_range_check("pressure", "PSI", series.pressure_psi, PLAUSIBLE_PSI))
    rate, spikes = _spikes(series)
    worst = int(np.argmax(np.abs(rate)))
    checks.append(
        Check(
            "pressure spikes",
            "WARN" if spikes.size else "PASS",
            f"{spikes.size} step(s) faster than {MAX_RATE_PSI_PER_HOUR} PSI/h; fastest "
            f"{rate[worst]:+.3f} PSI/h at {_utc(series.pressure_t_ms[worst])}",
        )
    )
    checks += _interpolation_checks(
        "pressure",
        "PSI",
        baro_log.pressure_spline,
        series.pressure_t_ms,
        series.pressure_psi,
        HOLDOUT_WARN_PSI,
        SPLINE_VS_LINEAR_WARN_PSI,
    )

    # Temperature
    checks.append(
        _blank_check("temperature", n - len(series.temperature_c), "with no temperature (skipped)")
    )
    if baro_log.temperature_spline is None:
        checks.append(
            Check("temperature spline", "WARN", "fewer than 2 temperature readings; no spline")
        )
        return checks
    checks.append(_range_check("temperature", "°C", series.temperature_c, PLAUSIBLE_C))
    checks += _interpolation_checks(
        "temperature",
        "°C",
        baro_log.temperature_spline,
        series.temperature_t_ms,
        series.temperature_c,
        TEMP_HOLDOUT_WARN_C,
        TEMP_SPLINE_VS_LINEAR_WARN_C,
    )
    return checks


def _as_dt(t_ms: np.ndarray) -> np.ndarray:
    return np.asarray(t_ms, dtype=np.int64).astype("datetime64[ms]")


def _plot_zoom(
    ax, spline: PchipInterpolator, t_ms: np.ndarray, values: np.ndarray, label: str
) -> None:
    """72 h around where the spline and straight-line interpolation disagree most."""
    mid_t, disagreement = _midpoint_disagreement(spline, t_ms, values)
    centre = mid_t[np.argmax(np.abs(disagreement))]
    window = (t_ms >= centre - ZOOM_HALF_WIDTH_MS) & (t_ms <= centre + ZOOM_HALF_WIDTH_MS)
    zoom_t = np.linspace(t_ms[window][0], t_ms[window][-1], 2_000)
    ax.plot(_as_dt(zoom_t), spline(zoom_t), label="PCHIP")
    ax.plot(_as_dt(zoom_t), np.interp(zoom_t, t_ms, values), "--", color="grey", label="linear")
    ax.plot(_as_dt(t_ms[window]), values[window], "o", ms=3, color="black", label="readings")
    ax.set_ylabel(label)
    ax.legend()
    ax.tick_params(axis="x", labelrotation=30)


def _plot_holdout(ax, t_ms: np.ndarray, values: np.ndarray, unit: str) -> None:
    test_t, spline_err, linear_err = _holdout(t_ms, values)
    ax.plot(_as_dt(test_t), linear_err, ".", ms=2, color="grey", label="linear")
    ax.plot(_as_dt(test_t), spline_err, ".", ms=2, label="PCHIP")
    ax.axhline(0, color="black", lw=0.5)
    ax.set_ylabel(f"Predicted - actual ({unit})")
    ax.legend()
    ax.tick_params(axis="x", labelrotation=30)


def _no_spline(ax, title: str) -> None:
    ax.set_title(title)
    ax.text(0.5, 0.5, "no temperature spline", ha="center", va="center", transform=ax.transAxes)
    ax.set_axis_off()


def plot_diagnostics(baro_log: BaroLog, series: Series, out_path: Path | None) -> None:
    import matplotlib.pyplot as plt

    t, p = series.pressure_t_ms, series.pressure_psi
    temp_t, temp = series.temperature_t_ms, series.temperature_c
    temperature_spline = baro_log.temperature_spline

    fig, axes = plt.subplot_mosaic(
        [
            ["series", "series"],
            ["temp", "temp"],
            ["p_zoom", "p_holdout"],
            ["t_zoom", "t_holdout"],
            ["rate", "interval"],
        ],
        figsize=(14, 19),
        layout="constrained",
    )
    fig.suptitle(
        f"{baro_log.device} {baro_log.serial_number} at {baro_log.site} "
        f"({len(series.t_ms)} readings; times in UTC)"
    )

    usual, gaps = _gaps(series)
    rate, spikes = _spikes(series)

    ax = axes["series"]
    dense_t = np.linspace(t[0], t[-1], 20_000)
    ax.plot(_as_dt(dense_t), baro_log.pressure_spline(dense_t), lw=0.8, label="PCHIP")
    ax.plot(_as_dt(t), p, ".", ms=1.5, color="black", label="readings")
    for i in gaps:
        ax.axvspan(_as_dt(series.t_ms[i]), _as_dt(series.t_ms[i + 1]), color="orange", alpha=0.3)
    if spikes.size:
        ax.plot(_as_dt(t[spikes + 1]), p[spikes + 1], "x", color="red", label="spike")
    ax.axhspan(*PLAUSIBLE_PSI, color="green", alpha=0.05, label="plausible range")
    ax.set_ylim(p.min() - 0.05, p.max() + 0.05)
    ax.set_ylabel("Barometric pressure (PSI)")
    ax.set_title("Pressure and spline (orange = sampling gap)")
    ax.legend(loc="upper right")

    ax = axes["temp"]
    if temperature_spline is None:
        _no_spline(ax, "Logger temperature")
    else:
        dense_t = np.linspace(temp_t[0], temp_t[-1], 20_000)
        ax.plot(
            _as_dt(dense_t), temperature_spline(dense_t), lw=0.8, color="tab:red",
            label="PCHIP",
        )
        ax.plot(_as_dt(temp_t), temp, ".", ms=1.5, color="black", label="readings")
        ax.set_ylabel("Temperature (°C)")
        ax.set_title("Logger temperature and spline")
        ax.legend(loc="upper right")

    _plot_zoom(axes["p_zoom"], baro_log.pressure_spline, t, p, "PSI")
    axes["p_zoom"].set_title("Pressure: where spline and linear disagree most (72 h)")
    _plot_holdout(axes["p_holdout"], t, p, "PSI")
    axes["p_holdout"].set_title("Pressure hold-out error (fit on even readings, predict odd)")

    if temperature_spline is None:
        _no_spline(axes["t_zoom"], "Temperature: spline vs linear")
        _no_spline(axes["t_holdout"], "Temperature hold-out error")
    else:
        _plot_zoom(axes["t_zoom"], temperature_spline, temp_t, temp, "°C")
        axes["t_zoom"].set_title("Temperature: where spline and linear disagree most (72 h)")
        _plot_holdout(axes["t_holdout"], temp_t, temp, "°C")
        axes["t_holdout"].set_title("Temperature hold-out error (fit on even, predict odd)")

    ax = axes["rate"]
    ax.hist(rate, bins=100, log=True)
    for limit in (-MAX_RATE_PSI_PER_HOUR, MAX_RATE_PSI_PER_HOUR):
        ax.axvline(limit, color="red", ls="--")
    ax.set_xlabel("Pressure change between readings (PSI/h)")
    ax.set_ylabel("Count")
    ax.set_title("Pressure rate of change (red = spike threshold)")

    ax = axes["interval"]
    ax.hist(np.diff(series.t_ms) / 60_000, bins=50, log=True)
    ax.axvline(GAP_FACTOR * usual / 60_000, color="red", ls="--")
    ax.set_xlabel("Minutes between readings")
    ax.set_ylabel("Count")
    ax.set_title("Sampling intervals (red = gap threshold)")

    if out_path is None:
        plt.show()
    else:
        fig.savefig(out_path, dpi=120)
        plt.close(fig)


def _print_summary(path: Path, baro_log: BaroLog) -> None:
    readings = baro_log.readings
    print(f"File:          {path}")
    print(f"Device:        {baro_log.device}")
    print(f"Site:          {baro_log.site}")
    print(f"Serial number: {baro_log.serial_number}")
    print(f"Time zone:     {baro_log.time_zone}")
    print(f"Records:       {len(readings)} read, {baro_log.record_count} declared")
    print(f"Range (UTC):   {_utc(readings[0].utc_ms)} -> {_utc(readings[-1].utc_ms)}")
    print()
    print(f"{'logger time':<20} {'utc_ms':>14} {'elapsed_s':>12} {'temp_c':>8} {'baro_psi':>9}")
    for reading in readings[:PREVIEW_ROWS]:
        print(
            f"{reading.timestamp!s:<20} {reading.utc_ms:>14} {reading.elapsed_seconds!s:>12} "
            f"{reading.temperature_c!s:>8} {reading.barometric_pressure_psi!s:>9}"
        )
    if len(readings) > PREVIEW_ROWS:
        print(f"... {len(readings) - PREVIEW_ROWS} more")


def _print_checks(checks: list[Check], title: str = "Quality checks") -> None:
    print()
    print(title)
    width = max(len(c.name) for c in checks)
    for check in checks:
        print(f"  {check.status:<4}  {check.name:<{width}}  {check.detail}")


# --- Depth compensation -----------------------------------------------------


def _print_level_summary(path: Path, level_log: LevelLog) -> None:
    readings = level_log.readings
    print()
    print(f"Level file:    {path}")
    print(f"Device:        {level_log.device}")
    print(f"Site:          {level_log.site}")
    print(f"Serial number: {level_log.serial_number}")
    print(f"Time zone:     {level_log.time_zone}")
    print(f"Records:       {len(readings)} read, {level_log.record_count} declared")
    print(f"Spec. gravity: {level_log.specific_gravity}")
    if readings:
        print(f"Range (UTC):   {_utc(readings[0].utc_ms)} -> {_utc(readings[-1].utc_ms)}")


def level_checks(
    baro_log: BaroLog, level_log: LevelLog, results: list[CompensatedDepth]
) -> list[Check]:
    checks: list[Check] = []
    n = len(results)

    if level_log.time_zone == baro_log.time_zone:
        checks.append(Check("time zones", "PASS", f"both {level_log.time_zone}"))
    else:
        checks.append(
            Check(
                "time zones",
                "WARN",
                f"level log is {level_log.time_zone}, baro log is {baro_log.time_zone}; "
                "each is converted to UTC with its own offset",
            )
        )

    if level_log.record_count is not None and level_log.record_count != n:
        checks.append(
            Check("level record count", "FAIL", f"{n} read but declares {level_log.record_count}")
        )
    else:
        checks.append(Check("level record count", "PASS", f"{n} read"))

    missing_depth = sum(r.depth_m is None for r in results)
    checks.append(
        Check(
            "blank depths",
            "WARN" if missing_depth else "PASS",
            f"{missing_depth} reading(s) with no depth (not compensated)",
        )
    )

    uncovered = [r for r in results if r.baro_pressure_psi is None]
    if uncovered:
        checks.append(
            Check(
                "baro coverage",
                "WARN",
                f"{len(uncovered)} of {n} level readings fall outside the baro log "
                f"(first {_utc(uncovered[0].utc_ms)}) and are not compensated",
            )
        )
    else:
        checks.append(Check("baro coverage", "PASS", f"all {n} level readings covered"))

    baro_times = {r.utc_ms for r in baro_log.readings}
    covered = n - len(uncovered)
    aligned = sum(r.utc_ms in baro_times for r in results if r.baro_pressure_psi is not None)
    checks.append(
        Check(
            "timestamp alignment",
            "PASS",
            f"{aligned} of {covered} covered level readings coincide with a baro reading; "
            f"{covered - aligned} use interpolated baro values",
        )
    )
    return checks


def expected_checks(
    results: list[CompensatedDepth], expected_by_time: dict[int, LevelReading]
) -> list[Check]:
    """Compare our compensation with WinSitu's baro-merged export of the same log."""
    checks: list[Check] = []
    ours = {r.utc_ms: r for r in results}
    matched = [(r, expected_by_time[t]) for t, r in ours.items() if t in expected_by_time]
    only_expected = len(expected_by_time.keys() - ours.keys())
    not_compensated = sum(r.compensated_depth_m is None for r, _ in matched)
    only_ours = sum(
        r.compensated_depth_m is not None for t, r in ours.items() if t not in expected_by_time
    )
    status = "PASS" if not (only_expected or not_compensated or only_ours) else "WARN"
    checks.append(
        Check(
            "rows vs WinSitu",
            status,
            f"{len(matched)} matched; {only_ours} compensated here but absent from expected; "
            f"{not_compensated} in expected but not compensated here; "
            f"{only_expected} in expected but not in the level file",
        )
    )

    baro_diff = np.array(
        [
            r.baro_pressure_psi - e.barometric_pressure_psi
            for r, e in matched
            if r.baro_pressure_psi is not None and e.barometric_pressure_psi is not None
        ]
    )
    if baro_diff.size:
        worst = float(np.max(np.abs(baro_diff)))
        checks.append(
            Check(
                "baro vs WinSitu",
                "PASS" if worst <= EXPECTED_BARO_TOLERANCE_PSI else "WARN",
                f"our interpolated baro - WinSitu's: RMS {np.sqrt(np.mean(baro_diff**2)):.4f}, "
                f"max {worst:.4f} PSI over {baro_diff.size} rows",
            )
        )
    else:
        checks.append(Check("baro vs WinSitu", "WARN", "expected file has no baro pressures"))

    depth_diff = np.array(
        [
            r.compensated_depth_m - e.depth_m
            for r, e in matched
            if r.compensated_depth_m is not None and e.depth_m is not None
        ]
    )
    if depth_diff.size:
        worst = float(np.max(np.abs(depth_diff)))
        checks.append(
            Check(
                "depth vs WinSitu",
                "PASS" if worst <= EXPECTED_DEPTH_TOLERANCE_M else "FAIL",
                f"compensated - WinSitu: mean {np.mean(depth_diff):+.4f}, "
                f"RMS {np.sqrt(np.mean(depth_diff**2)):.4f}, max {worst:.4f} m "
                f"over {depth_diff.size} rows",
            )
        )
    else:
        checks.append(Check("depth vs WinSitu", "WARN", "no rows to compare"))
    return checks


def _csv_value(value: object) -> object:
    return "" if value is None else value


def write_compensated_csv(
    path: Path,
    level_log: LevelLog,
    results: list[CompensatedDepth],
    expected_by_time: dict[int, LevelReading] | None,
) -> None:
    fields = [
        "logger_time",
        "utc",
        "utc_ms",
        "depth_m",
        "logger_temperature_c",
        "baro_pressure_psi",
        "baro_temperature_c",
        "compensated_depth_m",
    ]
    if expected_by_time is not None:
        fields += ["expected_depth_m", "expected_baro_pressure_psi", "difference_m"]
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(fields)
        for reading, result in zip(level_log.readings, results):
            row = [
                reading.timestamp.isoformat(sep=" "),
                _utc(result.utc_ms),
                result.utc_ms,
                result.depth_m,
                result.logger_temperature_c,
                result.baro_pressure_psi,
                result.baro_temperature_c,
                result.compensated_depth_m,
            ]
            if expected_by_time is not None:
                expected = expected_by_time.get(result.utc_ms)
                expected_depth = expected.depth_m if expected else None
                difference = (
                    result.compensated_depth_m - expected_depth
                    if result.compensated_depth_m is not None and expected_depth is not None
                    else None
                )
                row += [
                    expected_depth,
                    expected.barometric_pressure_psi if expected else None,
                    difference,
                ]
            writer.writerow([_csv_value(v) for v in row])


def _column(results: list[CompensatedDepth], name: str) -> np.ndarray:
    return _nan_if_none([getattr(r, name) for r in results])


def plot_compensation(
    level_log: LevelLog,
    results: list[CompensatedDepth],
    expected_by_time: dict[int, LevelReading] | None,
    out_path: Path | None,
) -> None:
    import matplotlib.pyplot as plt

    t = _as_dt(np.array([r.utc_ms for r in results], dtype=np.int64))
    depth = _column(results, "depth_m")
    compensated = _column(results, "compensated_depth_m")
    baro_p = _column(results, "baro_pressure_psi")
    baro_t = _column(results, "baro_temperature_c")
    layout = [["raw", "raw"], ["comp", "comp"], ["baro", "baro"]]
    if expected_by_time is not None:
        expected = [expected_by_time.get(r.utc_ms) for r in results]
        expected_depth = _nan_if_none([e.depth_m if e else None for e in expected])
        expected_baro = _nan_if_none([e.barometric_pressure_psi if e else None for e in expected])
        layout.append(["ddiff", "bdiff"])

    fig, axes = plt.subplot_mosaic(layout, figsize=(14, 4 * len(layout)), layout="constrained")
    fig.suptitle(
        f"{level_log.device} {level_log.serial_number} at {level_log.site}: "
        f"barometric compensation ({len(results)} readings; times in UTC)"
    )

    ax = axes["raw"]
    ax.plot(t, depth, lw=0.8, color="black")
    ax.set_ylabel("Depth (m)")
    ax.set_title("Logged depth (uncompensated)")

    ax = axes["comp"]
    ax.plot(t, compensated, lw=0.8, label="compensate_depth")
    if expected_by_time is not None:
        ax.plot(t, expected_depth, lw=0.8, ls="--", color="tab:green", label="WinSitu baro merge")
        ax.legend(loc="upper right")
    ax.set_ylabel("Depth (m)")
    ax.set_title("Compensated depth")

    ax = axes["baro"]
    ax.plot(t, baro_p, lw=0.8, label="baro pressure (PCHIP)")
    if expected_by_time is not None:
        ax.plot(t, expected_baro, ".", ms=1.5, color="tab:green", label="WinSitu baro")
    ax.set_ylabel("PSI")
    ax.legend(loc="upper left")
    twin = ax.twinx()
    twin.plot(t, baro_t, lw=0.6, color="tab:red", alpha=0.5)
    twin.set_ylabel("Baro temperature (°C)", color="tab:red")
    ax.set_title("Barometric pressure and temperature at the level logger's times")

    if expected_by_time is not None:
        ax = axes["ddiff"]
        ax.plot(t, compensated - expected_depth, ".", ms=1.5)
        ax.axhline(0, color="black", lw=0.5)
        ax.set_ylabel("m")
        ax.set_title("Compensated depth - WinSitu")
        ax.tick_params(axis="x", labelrotation=30)
        ax = axes["bdiff"]
        ax.plot(t, baro_p - expected_baro, ".", ms=1.5)
        ax.axhline(0, color="black", lw=0.5)
        ax.set_ylabel("PSI")
        ax.set_title("Interpolated baro - WinSitu baro")
        ax.tick_params(axis="x", labelrotation=30)

    if out_path is None:
        plt.show()
    else:
        fig.savefig(out_path, dpi=120)
        plt.close(fig)


def _read(path: Path, reader, kind: str):
    """Run `reader` on `path`, printing an error and returning None on failure."""
    if not path.is_file():
        print(f"error: no such file: {path}", file=sys.stderr)
        return None
    try:
        return reader(path)
    except ValueError as exc:
        print(f"error: {path} is not a readable {kind} CSV: {exc}", file=sys.stderr)
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv", type=Path, help="BaroTROLL WinSitu CSV export")
    parser.add_argument(
        "level_csv",
        type=Path,
        nargs="?",
        help="optional level logger WinSitu CSV export to compensate with the baro log",
    )
    parser.add_argument(
        "--expected",
        type=Path,
        help="WinSitu baro-merged export of LEVEL_CSV to compare the compensation against",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="where to write plots and compensated.csv (default: ./<csv name>_diagnostics)",
    )
    parser.add_argument("--show", action="store_true", help="open the plots instead of saving")
    args = parser.parse_args()
    if args.expected and not args.level_csv:
        parser.error("--expected needs a LEVEL_CSV to compare")

    baro_log = _read(args.csv, load_baro_log, "baro")
    level_log = _read(args.level_csv, read_level_file, "level") if args.level_csv else None
    expected_log = _read(args.expected, read_level_file, "level") if args.expected else None
    if baro_log is None or (args.level_csv and level_log is None):
        return 1
    if args.expected and expected_log is None:
        return 1

    if not args.show:
        matplotlib.use("Agg")
    out_dir = args.out_dir or Path.cwd() / f"{args.csv.stem}_diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)

    series = to_series(baro_log)
    _print_summary(args.csv, baro_log)
    _print_checks(quality_checks(baro_log, series))
    written = []
    diagnostics_path = None if args.show else out_dir / "diagnostics.png"
    plot_diagnostics(baro_log, series, diagnostics_path)
    if diagnostics_path:
        written.append(diagnostics_path)

    if level_log is not None:
        results = compensate_depths(baro_log, level_log.depth_readings())
        expected_by_time = (
            {r.utc_ms: r for r in expected_log.readings} if expected_log is not None else None
        )
        _print_level_summary(args.level_csv, level_log)
        checks = level_checks(baro_log, level_log, results)
        if expected_by_time is not None:
            checks += expected_checks(results, expected_by_time)
        _print_checks(checks, "Compensation checks")

        compensated = [r for r in results if r.compensated_depth_m is not None]
        if compensated and all(r.compensated_depth_m == r.depth_m for r in compensated):
            print()
            print(
                "NOTE: compensate_depth returned every depth unchanged; it is still the "
                "placeholder in isgs_dagster/src/isgs_dagster/baro.py."
            )

        csv_path = out_dir / "compensated.csv"
        write_compensated_csv(csv_path, level_log, results, expected_by_time)
        written.append(csv_path)
        compensation_path = None if args.show else out_dir / "compensation.png"
        plot_compensation(level_log, results, expected_by_time, compensation_path)
        if compensation_path:
            written.append(compensation_path)

    print()
    for path in written:
        print(f"Wrote: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
