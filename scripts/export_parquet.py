"""Export the DuckDB registry to Parquet, one file per table.

python scripts/export_parquet.py [--db runs/nvh.duckdb] [--out data/exports]
"""

import argparse
import json
from pathlib import Path

from nvh_agent.data.duckdb_registry import default_db_path
from nvh_agent.data.export import export_parquet
from nvh_agent.registry import default_root

REPO = Path(__file__).resolve().parents[1]


def main() -> None:
    """Parse arguments, export and print the row counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=default_db_path(default_root()))
    parser.add_argument("--out", type=Path, default=REPO / "data" / "exports")
    args = parser.parse_args()
    counts = export_parquet(args.db, args.out, strip_root=REPO)  # no machine paths in git
    print(json.dumps({"db": str(args.db), "out": str(args.out), "rows": counts}, indent=2))


if __name__ == "__main__":
    main()
