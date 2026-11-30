"""Reader for In-Situ BaroTROLL WinSitu CSV exports.

Deliberately free of Dagster, boto3 and psycopg2 imports: the
``BaroCorrectedLevels`` asset and the standalone ``scripts/read_baro.py`` used
by scientists to develop correction algorithms share this exact reader.
"""

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# WinSitu writes its exports in a Windows code page, not UTF-8.
WINSITU_ENCODING = "latin-1"
WINSITU_TIMESTAMP_FORMAT = "%m/%d/%Y %I:%M:%S %p"

TIMESTAMP_COLUMN = "Date and Time"
ELAPSED_SECONDS_COLUMN = "Seconds"
TEMPERATURE_COLUMN = "Temperature (C)"
BARO_PRESSURE_COLUMN = "Barometric Pressure (PSI)"

# Preamble rows of the form `<key>,<value>` that we keep as log metadata.
_PREAMBLE_KEYS = {"Device", "Site", "Serial Number", "Record Count"}
_TIME_ZONE_PREFIX = "Time Zone:"


@dataclass(frozen=True)
class BaroReading:
    timestamp: datetime  # naive, in the log's `time_zone`
    elapsed_seconds: float | None
    temperature_c: float | None
    barometric_pressure_psi: float | None


@dataclass(frozen=True)
class BaroLog:
    device: str | None
    site: str | None
    serial_number: str | None
    time_zone: str | None
    record_count: int | None  # as declared in the file's "Log Data" section
    readings: list[BaroReading]


def _parse_float(value: str) -> float | None:
    value = value.strip()
    if not value:
        return None
    return float(value)


def _is_data_header(row: list[str]) -> bool:
    # The "Log Notes" section also has a `Date and Time,Note` header; the real
    # data header is distinguished by the elapsed "Seconds" column.
    return (
        len(row) >= 2
        and row[0].strip() == TIMESTAMP_COLUMN
        and row[1].strip() == ELAPSED_SECONDS_COLUMN
    )


def read_baro_file(path: Path) -> BaroLog:
    """Read a BaroTROLL WinSitu CSV export from a local file."""
    return read_baro_csv(path.read_text(encoding=WINSITU_ENCODING))


def read_baro_csv(content: str) -> BaroLog:
    """Read an In-Situ BaroTROLL WinSitu CSV export.

    The export is a metadata preamble (report, device and log properties, log
    notes) followed by a "Log Data" section whose header row is ``Date and
    Time, Seconds, Temperature (C), Barometric Pressure (PSI)``. Cells are space
    padded and every row ends with a trailing comma. Columns are located by
    header name rather than position. Timestamps are returned naive; the zone
    they are recorded in is reported as ``time_zone``.
    """
    preamble: dict[str, str] = {}
    time_zone: str | None = None
    columns: dict[str, int] | None = None
    readings: list[BaroReading] = []

    for row in csv.reader(io.StringIO(content)):
        if columns is None:
            if _is_data_header(row):
                columns = {name.strip(): i for i, name in enumerate(row) if name.strip()}
                missing = {TIMESTAMP_COLUMN, BARO_PRESSURE_COLUMN} - columns.keys()
                if missing:
                    raise ValueError(f"Baro CSV data header is missing columns: {sorted(missing)}")
                continue
            if row and row[0].startswith(_TIME_ZONE_PREFIX):
                time_zone = row[0].removeprefix(_TIME_ZONE_PREFIX).strip()
            elif len(row) >= 2 and row[0].strip() in _PREAMBLE_KEYS:
                preamble.setdefault(row[0].strip(), row[1].strip())
            continue

        if not row or not row[0].strip():
            continue
        readings.append(_parse_reading(row, columns))

    if columns is None:
        raise ValueError("Baro CSV has no `Date and Time,Seconds,...` data header")

    record_count = preamble.get("Record Count")
    return BaroLog(
        device=preamble.get("Device") or None,
        site=preamble.get("Site") or None,
        serial_number=preamble.get("Serial Number") or None,
        time_zone=time_zone,
        record_count=int(record_count) if record_count else None,
        readings=readings,
    )


def _parse_reading(row: list[str], columns: dict[str, int]) -> BaroReading:
    def cell(name: str) -> str:
        index = columns.get(name)
        if index is None or index >= len(row):
            return ""
        return row[index]

    return BaroReading(
        timestamp=datetime.strptime(cell(TIMESTAMP_COLUMN).strip(), WINSITU_TIMESTAMP_FORMAT),
        elapsed_seconds=_parse_float(cell(ELAPSED_SECONDS_COLUMN)),
        temperature_c=_parse_float(cell(TEMPERATURE_COLUMN)),
        barometric_pressure_psi=_parse_float(cell(BARO_PRESSURE_COLUMN)),
    )
