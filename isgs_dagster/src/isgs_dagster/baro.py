"""Barologger (In-Situ BaroTROLL) readings, interpolation and depth compensation.

Deliberately free of Dagster, boto3 and psycopg2 imports: the
``BaroCorrectedLevels`` asset and the standalone ``scripts/read_baro.py`` used
by scientists to develop correction algorithms share this exact code.

The compensation entry point is ``compensate_depths``: given a baro log and a
level logger's depth readings, it looks up the barometric pressure and
temperature at each reading's time and calls ``compensate_depth``, the function
ISGS scientists implement.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator

from isgs_dagster.winsitu import (
    ELAPSED_SECONDS_COLUMN,
    WINSITU_ENCODING,
    read_winsitu_csv,
    to_utc_ms,
)

__all__ = [
    "BARO_PRESSURE_COLUMN",
    "TEMPERATURE_COLUMN",
    "WINSITU_ENCODING",
    "BaroLog",
    "BaroReading",
    "CompensatedDepth",
    "DepthReading",
    "compensate_depth",
    "compensate_depths",
    "fit_pressure_spline",
    "fit_temperature_spline",
    "make_interpolator",
    "read_baro_csv",
    "read_baro_file",
    "to_utc_ms",
]

TEMPERATURE_COLUMN = "Temperature (C)"
BARO_PRESSURE_COLUMN = "Barometric Pressure (PSI)"


@dataclass(frozen=True)
class BaroReading:
    timestamp: datetime  # naive, as printed by the logger in the log's `time_zone`
    utc_ms: int  # the same instant as UTC epoch milliseconds
    elapsed_seconds: float | None
    temperature_c: float | None
    barometric_pressure_psi: float | None


@dataclass(frozen=True)
class BaroLog:
    device: str | None
    site: str | None
    serial_number: str | None
    time_zone: str
    record_count: int | None  # as declared in the file's "Log Data" section
    readings: list[BaroReading]
    # Interpolators over UTC epoch milliseconds: `pressure_spline(utc_ms)` gives
    # PSI and `temperature_spline(utc_ms)` gives °C, for a scalar or an array.
    # Both return NaN outside the first..last logged reading rather than
    # extrapolating. `temperature_spline` is None when the log has fewer than
    # two temperature values (the temperature column is optional).
    pressure_spline: PchipInterpolator = field(compare=False, repr=False)
    temperature_spline: PchipInterpolator | None = field(compare=False, repr=False)


def make_interpolator(x: np.ndarray, y: np.ndarray) -> PchipInterpolator:
    """The interpolator used for every baro channel.

    PCHIP (piecewise cubic Hermite) passes through every sample and, unlike a
    plain cubic spline, never overshoots: between two readings it stays within
    their range, so it cannot invent peaks or dips. Hold-out tests on three
    barologger logs found it as accurate as a cubic spline for temperature and
    as accurate as linear interpolation for pressure. It does not extrapolate
    (NaN outside the first..last sample).
    """
    return PchipInterpolator(x, y, extrapolate=False)


def _fit_spline(
    readings: list[BaroReading], value: Callable[[BaroReading], float | None], label: str
) -> PchipInterpolator | None:
    """PCHIP interpolator of `value` over UTC epoch ms.

    Readings whose value is None are skipped; returns None when fewer than two
    remain.
    """
    points = [(r.utc_ms, v) for r in readings if (v := value(r)) is not None]
    if len(points) < 2:
        return None
    x = np.array([p[0] for p in points], dtype=np.float64)
    y = np.array([p[1] for p in points], dtype=np.float64)
    out_of_order = np.flatnonzero(np.diff(x) <= 0)
    if out_of_order.size:
        bad = datetime.fromtimestamp(x[out_of_order[0] + 1] / 1000, tz=timezone.utc)
        raise ValueError(
            f"Baro {label} timestamps must be strictly increasing; "
            f"{out_of_order.size} are not, first at {bad.isoformat()}"
        )
    return make_interpolator(x, y)


def fit_pressure_spline(readings: list[BaroReading]) -> PchipInterpolator:
    """Fit a PCHIP interpolator of pressure (PSI) over UTC epoch ms."""
    spline = _fit_spline(readings, lambda r: r.barometric_pressure_psi, "pressure")
    if spline is None:
        count = sum(r.barometric_pressure_psi is not None for r in readings)
        raise ValueError(
            f"Need at least 2 barometric pressure readings to fit a spline, got {count}"
        )
    return spline


def fit_temperature_spline(readings: list[BaroReading]) -> PchipInterpolator | None:
    """Fit a PCHIP interpolator of temperature (°C) over UTC epoch ms.

    Returns None when fewer than two readings have a temperature.
    """
    return _fit_spline(readings, lambda r: r.temperature_c, "temperature")


def read_baro_file(path: Path) -> BaroLog:
    """Read a BaroTROLL WinSitu CSV export from a local file."""
    return read_baro_csv(path.read_text(encoding=WINSITU_ENCODING))


def read_baro_csv(content: str) -> BaroLog:
    """Read an In-Situ BaroTROLL WinSitu CSV export.

    The data header is ``Date and Time, Seconds, Temperature (C), Barometric
    Pressure (PSI)``; see ``isgs_dagster.winsitu`` for the format. Each reading
    keeps the logger's naive timestamp and also carries it as UTC epoch
    milliseconds, using the fixed offset of the file's time zone. The returned
    log includes PCHIP interpolators of pressure and temperature over those UTC
    timestamps (see `make_interpolator`).
    """
    log = read_winsitu_csv(content, {BARO_PRESSURE_COLUMN})
    readings = [
        BaroReading(
            timestamp=row.timestamp,
            utc_ms=row.utc_ms,
            elapsed_seconds=row.values.get(ELAPSED_SECONDS_COLUMN),
            temperature_c=row.values.get(TEMPERATURE_COLUMN),
            barometric_pressure_psi=row.values.get(BARO_PRESSURE_COLUMN),
        )
        for row in log.rows
    ]
    return BaroLog(
        device=log.device,
        site=log.site,
        serial_number=log.serial_number,
        time_zone=log.time_zone,
        record_count=log.record_count,
        readings=readings,
        pressure_spline=fit_pressure_spline(readings),
        temperature_spline=fit_temperature_spline(readings),
    )


# --- Depth compensation -----------------------------------------------------


@dataclass(frozen=True)
class DepthReading:
    """One level-logger sample to be compensated.

    The shape the asset can build from a `pressure_temperature_depth` row, and
    that `isgs_dagster.level.LevelLog.depth_readings()` builds from a file.
    """

    utc_ms: int  # UTC epoch milliseconds
    depth_m: float | None  # the logger's uncompensated depth
    temperature_c: float | None  # the level logger's own (water) temperature


@dataclass(frozen=True)
class CompensatedDepth:
    utc_ms: int
    depth_m: float | None  # as logged, uncompensated
    logger_temperature_c: float | None
    baro_pressure_psi: float | None  # None outside the baro log's time range
    baro_temperature_c: float | None
    compensated_depth_m: float | None  # None when depth or baro pressure is missing


def compensate_depth(
    depth_m: float,
    logger_temperature_c: float | None,
    baro_pressure_psi: float,
    baro_temperature_c: float | None,
) -> float:
    """Barometrically compensate one level-logger depth reading.

    TODO(ISGS): implement the compensation algorithm. This placeholder returns
    ``depth_m`` unchanged so the surrounding pipeline and the comparison in
    ``scripts/read_baro.py`` can run end to end.

    Arguments, all for the same instant:

    - ``depth_m``: the level logger's uncompensated depth (m), as logged.
    - ``logger_temperature_c``: the level logger's own temperature (°C), or
      None if it did not record one.
    - ``baro_pressure_psi``: barometric pressure (PSI) from the barologger,
      interpolated to this reading's time (``BaroLog.pressure_spline``).
    - ``baro_temperature_c``: air temperature (°C) at the barologger,
      interpolated the same way (``BaroLog.temperature_spline``), or None if
      the baro log has no temperature.

    Returns the compensated depth in metres.
    """
    return depth_m


def compensate_depths(
    baro_log: BaroLog, readings: Iterable[DepthReading]
) -> list[CompensatedDepth]:
    """Compensate a series of level-logger depths with a barologger log.

    Looks up the baro pressure and temperature at each reading's time and
    calls ``compensate_depth``. Readings with no depth, or outside the baro
    log's time range (no extrapolation), get ``compensated_depth_m = None``;
    WinSitu's own baro merge drops such readings too.
    """
    readings = list(readings)
    times = np.array([r.utc_ms for r in readings], dtype=np.float64)
    baro_pressure = baro_log.pressure_spline(times)
    baro_temperature = (
        baro_log.temperature_spline(times)
        if baro_log.temperature_spline is not None
        else np.full(times.shape, np.nan)
    )

    results: list[CompensatedDepth] = []
    for reading, pressure, temperature in zip(readings, baro_pressure, baro_temperature):
        baro_p = None if np.isnan(pressure) else float(pressure)
        baro_t = None if np.isnan(temperature) else float(temperature)
        compensated = None
        if reading.depth_m is not None and baro_p is not None:
            compensated = compensate_depth(
                reading.depth_m, reading.temperature_c, baro_p, baro_t
            )
        results.append(
            CompensatedDepth(
                utc_ms=reading.utc_ms,
                depth_m=reading.depth_m,
                logger_temperature_c=reading.temperature_c,
                baro_pressure_psi=baro_p,
                baro_temperature_c=baro_t,
                compensated_depth_m=compensated,
            )
        )
    return results
