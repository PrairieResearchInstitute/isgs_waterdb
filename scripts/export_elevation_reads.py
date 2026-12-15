"""Export the elevation reading tables from the Access backend as one joined NDJSON file.

Full outer joins SO_Read, MPE_Read, MPO_Read, WL_Read and LSE_Read on
(VisitID, StationID). Each table contributes <PREFIX>_Level, <PREFIX>_StatusID and
<PREFIX>_Note columns (WL_Read also contributes WL_TimeOfWL); a column is null when
that table has no row for the key (or the value itself is null).

Requires mdbtools (`mdb-json`) on PATH. Uses only the standard library.

Usage:
    python scripts/export_elevation_reads.py \
        [--db Wetlands_IDOT_BE.accdb] [--out data/db_IDOT/Elevation_Reads.json]
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

VALUE_FIELDS = ("Level", "StatusID", "Note")

# (column prefix, table name in the Access database, fields to export)
READ_TABLES: list[tuple[str, str, tuple[str, ...]]] = [
    ("SO", "SO_Read", VALUE_FIELDS),
    ("MPE", "MPE_Read", VALUE_FIELDS),
    ("MPO", "MPO_Read", VALUE_FIELDS),
    ("WL", "WL_Read", VALUE_FIELDS + ("TimeOfWL",)),
    ("LSE", "LSE_Read", VALUE_FIELDS),
]

Key = tuple[int, int | None]


def read_table(db: Path, table: str) -> list[dict]:
    result = subprocess.run(
        ["mdb-json", str(db), table], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"mdb-json failed for {table!r}: {result.stderr.strip()}")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def sort_key(key: Key) -> tuple[int, int]:
    visit_id, station_id = key
    return (visit_id, -1 if station_id is None else station_id)


def build_rows(db: Path) -> list[dict]:
    joined: dict[Key, dict] = {}
    for prefix, table, fields in READ_TABLES:
        rows = read_table(db, table)
        seen: set[Key] = set()
        for row in rows:
            key: Key = (row["VisitID"], row.get("StationID"))
            if key in seen:
                raise ValueError(f"{table}: duplicate (VisitID, StationID) {key}")
            seen.add(key)
            out = joined.setdefault(key, {"VisitID": key[0], "StationID": key[1]})
            for field in fields:
                out[f"{prefix}_{field}"] = row.get(field)
        print(f"{table}: {len(rows)} rows", file=sys.stderr)

    columns = ["VisitID", "StationID"] + [
        f"{prefix}_{field}" for prefix, _, fields in READ_TABLES for field in fields
    ]
    return [
        {col: joined[key].get(col) for col in columns}
        for key in sorted(joined, key=sort_key)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=REPO_ROOT / "Wetlands_IDOT_BE.accdb")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data" / "db_IDOT" / "Elevation_Reads.json")
    args = parser.parse_args()

    rows = build_rows(args.db)
    with args.out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    print(f"Wrote {len(rows)} joined rows to {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
