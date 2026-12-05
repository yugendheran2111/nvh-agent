"""Measure evaluate_design end to end over MCP stdio (default bracket, cold and cached).

Starts the nvh-post server exactly as configured in .mcp.json, in a fresh
workspace (NVH_RUNS_ROOT=<out>, emptied first), and calls evaluate_design({})
twice. "cold" = new workspace, first tool call of the server process
(includes the FreeCAD import); "cached" = the same call again.
    python scripts/bench_mcp.py [--out runs/mcp_bench]
Writes <out>/timing.json.
"""

import argparse
import asyncio
import json
import shutil
import time
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from nvh_agent.agent.config import load_mcp_config

REPO = Path(__file__).resolve().parents[1]


async def bench(out: Path) -> dict:
    """Run the two calls and return client and server timings."""
    cfg = load_mcp_config()["mcpServers"]["nvh-post"]
    params = StdioServerParameters(
        command=cfg["command"], args=cfg["args"], env={"NVH_RUNS_ROOT": str(out)}, cwd=str(out)
    )
    rows = {}
    t_start = time.perf_counter()
    async with Client(params) as client:
        tools = (await client.list_tools()).tools
        rows["server_start_and_list_tools_s"] = round(time.perf_counter() - t_start, 2)
        rows["n_tools_post"] = len(tools)
        for label in ("cold", "cached"):
            t0 = time.perf_counter()
            r = await client.call_tool("evaluate_design", {"params": {}, "name": "default"})
            wall = time.perf_counter() - t0
            if r.is_error:
                raise SystemExit(r.content[0].text)
            data = r.structured_content
            rows[label] = {
                "client_wall_s": round(wall, 2),
                "server_time_s": data["time_s"],
                "cached": data["cached"],
                "run_id": data["run_id"],
                "n_nodes": data["mesh"]["n_nodes"],
                "ccx_wall_time_s": data["solver"]["wall_time_s"],
                "threads": data["solver"]["threads"],
                "f1_hz": data["frequencies_hz"][0],
                "response_bytes": len(json.dumps(data)),
            }
    return rows


def main() -> None:
    """Prepare the workspace, run the benchmark, print and save the timings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "runs" / "mcp_bench")
    out = parser.parse_args().out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rows = asyncio.run(bench(out))
    (out / "timing.json").write_text(json.dumps(rows, indent=2))
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
