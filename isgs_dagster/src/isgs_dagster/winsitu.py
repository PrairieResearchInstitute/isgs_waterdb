"""Generic reader for In-Situ WinSitu CSV exports (BaroTROLL, Level TROLL, ...).

Every WinSitu export is a metadata preamble (report, device and log
properties, log notes, a ``Time Zone:`` line) followed by a "Log Data" section
whose header row starts ``Date and Time, Seconds, ...``. Cells are space
padded and rows end with a trailing comma. Device-specific readers
(``isgs_dagster.baro``, ``isgs_dagster.level``) pick the columns they need from
the generic rows produced here.

Deliberately free of Dagster, boto3 and psycopg2 imports.
"""

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# WinSitu writes its exports in a Windows code page, not UTF-8.
WINSITU_ENCODING = "latin-1"
WINSITU_TIMESTAMP_FORMAT = "%m/%d/%Y %I:%M:%S %p"

# The `Time Zone:` label WinSitu writes above the data, mapped to its UTC
# offset. The logger clock does not observe daylight saving time: across the
# Nov 2025 and Mar 2026 transitions a "Central Standard Time" log has no
# repeated or skipped hour and its elapsed seconds stay evenly spaced, so each
# label is a fixed offset year-round.
WINSITU_UTC_OFFSETS = {
    "Coordinated Universal Time": timedelta(0),
    "UTC": timedelta(0),
    "Eastern Standard Time": timedelta(hours=-5),
    "Central Standard Time": timedelta(hours=-6),
    "Mountain Standard Time": timedelta(hours=-7),
    "Pacific Standard Time": timedelta(hours=-8),
}

TIMESTAMP_COLUMN = "Date and Time"
ELAPSED_SECONDS_COLUMN = "Seconds"

# Preamble rows of the form `<key>,<value>` that we keep as log metadata.
_PREAMBLE_KEYS = {"Device", "Site", "Serial Number", "Record Count"}
_TIME_ZONE_PREFIX = "Time Zone:"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MS = timedelta(milliseconds=1)


@dataclass(frozen=True)
class WinSituRow:
    timestamp: datetime  # naive, as printed by the logger in the log's `time_zone`
    utc_ms: int  # the same instant as UTC epoch milliseconds
    values: dict[str, float | None]  # every other column, keyed by stripped header


@dataclass(frozen=True)
class WinSituLog:
    device: str | None
    site: str | None
    serial_number: str | None
    time_zone: str
    record_count: int | None  # as declared in the file's "Log Data" section
    # Indented `,<key>,<value>` preamble rows, e.g. "Specific Gravity" -> "0.999"
    # or "Level Measurement Mode" -> "Depth". First occurrence wins.
    properties: dict[str, str]
    columns: list[str]  # data columns in file order, excluding the timestamp
    rows: list[WinSituRow]


def to_utc_ms(timestamp: datetime, utc_offset: timedelta) -> int:
    """Convert a naive logger timestamp at a fixed UTC offset to epoch ms."""
    return (timestamp.replace(tzinfo=timezone(utc_offset)) - _EPOCH) // _ONE_MS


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


def read_winsitu_csv(content: str, required_columns: set[str]) -> WinSituLog:
    """Read a WinSitu CSV export into generic rows.

    Columns are located by header name. Raises ValueError when the data
    header, a required column, or a recognised `Time Zone:` line is missing.
    """
    preamble: dict[str, str] = {}
    properties: dict[str, str] = {}
    time_zone: str | None = None
    utc_offset: timedelta | None = None
    columns: dict[str, int] | None = None
    rows: list[WinSituRow] = []

    for row in csv.reader(io.StringIO(content)):
        if columns is None:
            if _is_data_header(row):
                columns = {name.strip(): i for i, name in enumerate(row) if name.strip()}
                missing = (required_columns | {TIMESTAMP_COLUMN}) - columns.keys()
                if missing:
                    raise ValueError(
                        f"WinSitu CSV data header is missing columns: {sorted(missing)}"
                    )
                if time_zone is None:
                    raise ValueError("WinSitu CSV has no `Time Zone:` line before its data")
                if time_zone not in WINSITU_UTC_OFFSETS:
                    raise ValueError(
                        f"Unrecognised WinSitu CSV time zone {time_zone!r}; "
                        f"known: {sorted(WINSITU_UTC_OFFSETS)}"
                    )
                utc_offset = WINSITU_UTC_OFFSETS[time_zone]
                continue
            if row and row[0].startswith(_TIME_ZONE_PREFIX):
                time_zone = row[0].removeprefix(_TIME_ZONE_PREFIX).strip()
            elif len(row) >= 2 and row[0].strip() in _PREAMBLE_KEYS:
                preamble.setdefault(row[0].strip(), row[1].strip())
            elif len(row) >= 3 and not row[0].strip() and row[1].strip():
                properties.setdefault(row[1].strip(), row[2].strip())
            continue

        if not row or not row[0].strip():
            continue
        rows.append(_parse_row(row, columns, utc_offset))

    if columns is None or time_zone is None:
        raise ValueError("WinSitu CSV has no `Date and Time,Seconds,...` data header")

    record_count = preamble.get("Record Count")
    return WinSituLog(
        device=preamble.get("Device") or None,
        site=preamble.get("Site") or None,
        serial_number=preamble.get("Serial Number") or None,
        time_zone=time_zone,
        record_count=int(record_count) if record_count else None,
        properties=properties,
        columns=[name for name in columns if name != TIMESTAMP_COLUMN],
        rows=rows,
    )


def _parse_row(row: list[str], columns: dict[str, int], utc_offset: timedelta) -> WinSituRow:
    def cell(index: int) -> str:
        return row[index] if index < len(row) else ""

    timestamp = datetime.strptime(
        cell(columns[TIMESTAMP_COLUMN]).strip(), WINSITU_TIMESTAMP_FORMAT
    )
    return WinSituRow(
        timestamp=timestamp,
        utc_ms=to_utc_ms(timestamp, utc_offset),
        values={
            name: _parse_float(cell(index))
            for name, index in columns.items()
            if name != TIMESTAMP_COLUMN
        },
    )
