# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = ["isgs_dagster"]
#
# [tool.uv.sources]
# isgs_dagster = { path = "..", editable = true }
# ///
"""Load a BaroTROLL barologger CSV with the same reader the Dagster asset uses.

For developing and validating barometric correction algorithms against local
files. The ``BaroCorrectedLevels`` asset reads the same format from S3 with
``isgs_dagster.baro.read_baro_csv``, so what you validate here is what runs in
production.

Command line (from anywhere; uv builds the environment on first run)::

    uv run isgs_dagster/scripts/read_baro.py "data/IllinoisBeach Example/INS_2_BAROLT_BARO_20260421.csv"

From your own scripts or notebooks, install the package editable and import the
reader directly::

    uv run --with-editable ./isgs_dagster jupyter lab      # from the repo root

    from pathlib import Path
    from isgs_dagster.baro import read_baro_file

    baro_log = read_baro_file(Path("INS_2_BAROLT_BARO_20260421.csv"))
    baro_log.device, baro_log.serial_number, baro_log.time_zone
    for reading in baro_log.readings:
        reading.timestamp, reading.barometric_pressure_psi, reading.temperature_c

Timestamps are naive datetimes in the logger's own clock; the zone WinSitu
reports (e.g. "Central Standard Time") is in ``baro_log.time_zone``.
"""

import argparse
import sys
from pathlib import Path

from isgs_dagster.baro import BaroLog, read_baro_file

PREVIEW_ROWS = 5


def load_baro_log(path: str | Path) -> BaroLog:
    """Read a barologger CSV into the asset's ``BaroLog`` (metadata + readings)."""
    return read_baro_file(Path(path))


def _print_summary(path: Path, baro_log: BaroLog) -> None:
    readings = baro_log.readings
    print(f"File:          {path}")
    print(f"Device:        {baro_log.device}")
    print(f"Site:          {baro_log.site}")
    print(f"Serial number: {baro_log.serial_number}")
    print(f"Time zone:     {baro_log.time_zone}")
    print(f"Records:       {len(readings)} read, {baro_log.record_count} declared")
    if baro_log.record_count is not None and baro_log.record_count != len(readings):
        print("WARNING: read count does not match the file's declared Record Count")
    if not readings:
        return
    print(f"Range:         {readings[0].timestamp} -> {readings[-1].timestamp}")
    print()
    print(f"{'timestamp':<20} {'elapsed_s':>12} {'temp_c':>8} {'baro_psi':>9}")
    for reading in readings[:PREVIEW_ROWS]:
        print(
            f"{reading.timestamp!s:<20} {reading.elapsed_seconds!s:>12} "
            f"{reading.temperature_c!s:>8} {reading.barometric_pressure_psi!s:>9}"
        )
    if len(readings) > PREVIEW_ROWS:
        print(f"... {len(readings) - PREVIEW_ROWS} more")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv", type=Path, help="BaroTROLL WinSitu CSV export")
    args = parser.parse_args()

    if not args.csv.is_file():
        print(f"error: no such file: {args.csv}", file=sys.stderr)
        return 1
    try:
        baro_log = load_baro_log(args.csv)
    except ValueError as exc:
        print(f"error: {args.csv} is not a readable baro CSV: {exc}", file=sys.stderr)
        return 1

    _print_summary(args.csv, baro_log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
