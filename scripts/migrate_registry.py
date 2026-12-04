"""Migrate a workspace's JSON registry into the DuckDB backend.

    python scripts/migrate_registry.py [--root runs/mcp] [--db runs/nvh.duckdb]

Safe to repeat: records are merged by id, the audit trail is copied only
into an empty tool_calls table.
"""

import argparse
import json
from pathlib import Path

from nvh_agent.data.duckdb_registry import default_db_path, migrate_json
from nvh_agent.registry import default_root


def main() -> None:
    """Parse arguments, migrate and print the counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root())
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args()
    db = args.db or default_db_path(args.root)
    counts = migrate_json(args.root, db)
    print(json.dumps({"root": str(args.root), "db": str(db), "migrated": counts}, indent=2))


if __name__ == "__main__":
    main()
