"""Write ``.mcp.json`` for this checkout (machine-specific, not committed).

    python scripts/write_mcp_config.py            # servers run with this interpreter
    python scripts/write_mcp_config.py --python /path/to/env/bin/python

Run it with the conda env's interpreter (``E:/conda/envs/nvh-agent/python.exe``
on the dev machine, ``$CONDA_PREFIX/bin/python`` on Linux). Claude Code
(``claude mcp list``) and the agent harness then start the five nvh servers
with that interpreter. ``.mcp.json.example`` shows the layout.
"""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def main() -> None:
    """Write the config and print its path."""
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--python", default=sys.executable, help="interpreter of the conda env")
    p.add_argument("--out", type=Path, default=REPO / ".mcp.json")
    args = p.parse_args()

    from nvh_agent.agent.config import default_mcp_config

    cfg = default_mcp_config(args.python, REPO)
    args.out.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({len(cfg['mcpServers'])} servers, python {args.python})")


if __name__ == "__main__":
    main()
