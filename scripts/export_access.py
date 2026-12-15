"""Export the Access tables that `web/scripts/ingest.ts` reads as NDJSON files in data/db_IDOT/.

Writes one <Table>.json per table (one JSON object per line, as `mdb-json` prints it) plus
Elevation_Reads.json, the SO/MPE/MPO/WL/LSE read tables joined on (VisitID, StationID) by
export_elevation_reads.py. Imports.json keeps only the columns the ingest needs.

Requires mdbtools (`mdb-json`) on PATH. Uses only the standard library.

Usage:
    python scripts/export_access.py \
        [--db Wetlands_IDOT_BE.accdb] [--out-dir data/db_IDOT] [--tables Visits Stations ...]
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from export_elevation_reads import build_rows

REPO_ROOT = Path(__file__).resolve().parent.parent

# Output name -> (Access table, columns to keep or None for all).
PLAIN_TABLES: dict[str, tuple[str, tuple[str, ...] | None]] = {
    "Projects": ("Projects", None),
    "Stations": ("Stations", None),
    "Visits": ("Visits", None),
    "SO_Read": ("SO_Read", None),
    "DL_Read": ("DL_Read", None),
    "ST_Read": ("ST_Read", None),
    "Imports": ("Imports", ("ID", "VisitID", "StationID")),
}
ELEVATION_READS = "Elevation_Reads"
ALL_TABLES = [*PLAIN_TABLES, ELEVATION_READS]


def export_table(db: Path, table: str, columns: tuple[str, ...] | None, out: Path) -> int:
    """Stream `mdb-json` output for one table into `out`, returning the row count."""
    count = 0
    with (
        subprocess.Popen(
            ["mdb-json", str(db), table], stdout=subprocess.PIPE, text=True
        ) as proc,
        out.open("w") as f,
    ):
        assert proc.stdout is not None
        for line in proc.stdout:
            if not line.strip():
                continue
            if columns is not None:
                row = json.loads(line)
                line = json.dumps({c: row[c] for c in columns if c in row}) + "\n"
            f.write(line)
            count += 1
    if proc.returncode != 0:
        raise RuntimeError(f"mdb-json failed for {table!r} (exit {proc.returncode})")
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=REPO_ROOT / "Wetlands_IDOT_BE.accdb")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "data" / "db_IDOT")
    parser.add_argument(
        "--tables",
        nargs="+",
        choices=ALL_TABLES,
        default=ALL_TABLES,
        help="Outputs to write (default: all)",
    )
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    for name in args.tables:
        out = args.out_dir / f"{name}.json"
        if name == ELEVATION_READS:
            rows = build_rows(args.db)
            with out.open("w") as f:
                for row in rows:
                    f.write(json.dumps(row) + "\n")
            count = len(rows)
        else:
            table, columns = PLAIN_TABLES[name]
            count = export_table(args.db, table, columns, out)
        print(f"Wrote {count} rows to {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
