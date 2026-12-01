"""Reader for In-Situ level logger (Level TROLL / Aqua TROLL) WinSitu CSV exports.

Reads both the raw export (``Temperature (C), Pressure (PSI), Depth (m)``) and
WinSitu's baro-merged export, which adds a ``Barometric Pressure (PSI)``
column and replaces pressure and depth with their corrected values.

Deliberately free of Dagster, boto3 and psycopg2 imports.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from isgs_dagster.baro import BARO_PRESSURE_COLUMN, TEMPERATURE_COLUMN, DepthReading
from isgs_dagster.winsitu import ELAPSED_SECONDS_COLUMN, WINSITU_ENCODING, read_winsitu_csv

PRESSURE_COLUMN = "Pressure (PSI)"
DEPTH_COLUMN = "Depth (m)"
SPECIFIC_GRAVITY_PROPERTY = "Specific Gravity"


@dataclass(frozen=True)
class LevelReading:
    timestamp: datetime  # naive, as printed by the logger in the log's `time_zone`
    utc_ms: int  # the same instant as UTC epoch milliseconds
    elapsed_seconds: float | None
    temperature_c: float | None  # the logger's own (water) temperature
    pressure_psi: float | None  # absolute in a raw export; baro-corrected if merged
    depth_m: float | None  # uncompensated in a raw export; corrected if merged
    barometric_pressure_psi: float | None  # only present in baro-merged exports


@dataclass(frozen=True)
class LevelLog:
    device: str | None
    site: str | None
    serial_number: str | None
    time_zone: str
    record_count: int | None  # as declared in the file's "Log Data" section
    specific_gravity: float | None  # "Level Reference Settings" used for depth
    readings: list[LevelReading]

    def depth_readings(self) -> list[DepthReading]:
        """The readings in the form ``isgs_dagster.baro.compensate_depths`` takes."""
        return [
            DepthReading(utc_ms=r.utc_ms, depth_m=r.depth_m, temperature_c=r.temperature_c)
            for r in self.readings
        ]


def _leading_float(value: str | None) -> float | None:
    """`"0.999"` or `"10.3106 (m)"` -> the number; None if absent or not numeric."""
    if not value:
        return None
    token = value.split()[0]
    try:
        return float(token)
    except ValueError:
        return None


def read_level_file(path: Path) -> LevelLog:
    """Read a level logger WinSitu CSV export from a local file."""
    return read_level_csv(path.read_text(encoding=WINSITU_ENCODING))


def read_level_csv(content: str) -> LevelLog:
    """Read a level logger WinSitu CSV export (raw or baro-merged)."""
    log = read_winsitu_csv(content, {DEPTH_COLUMN})
    return LevelLog(
        device=log.device,
        site=log.site,
        serial_number=log.serial_number,
        time_zone=log.time_zone,
        record_count=log.record_count,
        specific_gravity=_leading_float(log.properties.get(SPECIFIC_GRAVITY_PROPERTY)),
        readings=[
            LevelReading(
                timestamp=row.timestamp,
                utc_ms=row.utc_ms,
                elapsed_seconds=row.values.get(ELAPSED_SECONDS_COLUMN),
                temperature_c=row.values.get(TEMPERATURE_COLUMN),
                pressure_psi=row.values.get(PRESSURE_COLUMN),
                depth_m=row.values.get(DEPTH_COLUMN),
                barometric_pressure_psi=row.values.get(BARO_PRESSURE_COLUMN),
            )
            for row in log.rows
        ],
    )
