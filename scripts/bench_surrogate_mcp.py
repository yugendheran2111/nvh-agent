"""Latency of the nvh-surrogate MCP tools over stdio (as configured in .mcp.json).

    python scripts/bench_surrogate_mcp.py

Starts the server, lists its tools, then times (client round trip):
predict, suggest_designs in the packaging envelope (twice), suggest_designs
over the whole space (new candidate set), pareto_front (envelope, cached)
and model_info. Writes runs/surrogate/bench_mcp.json.
"""

import asyncio
import json
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "surrogate"


async def bench() -> dict:
    """Run the timed calls."""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    from nvh_agent.agent.config import load_mcp_config
    from nvh_agent.surrogate.search import ENVELOPE_FIXED

    cfg = load_mcp_config()["mcpServers"]["nvh-surrogate"]
    params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env=cfg["env"])
    targets = {"f1_min_hz": 450, "mass_increase_max_pct": 0}
    calls = [
        ("predict", {"params": {"base_thickness": 5.9, "web_thickness": 2.2}}),
        ("suggest_designs", {"targets": targets, "fixed_params": ENVELOPE_FIXED}),
        ("suggest_designs", {"targets": targets, "fixed_params": ENVELOPE_FIXED, "n": 3}),
        ("suggest_designs", {"targets": {"f1_min_hz": 320, "mass_increase_max_pct": 15}}),
        ("pareto_front", {"objective": "f1"}),
        ("model_info", {}),
    ]
    out: dict = {"calls": []}
    t0 = time.perf_counter()
    async with Client(params) as client:
        await client.list_tools()
        out["start_and_list_tools_s"] = round(time.perf_counter() - t0, 2)
        for tool, args in calls:
            t = time.perf_counter()
            r = await client.call_tool(tool, args)
            dt = time.perf_counter() - t
            data = r.structured_content or {}
            out["calls"].append({
                "tool": tool, "args": args, "wall_s": round(dt, 2), "error": r.is_error,
                "feasible": data.get("feasible"), "n_safe": data.get("n_safe"),
                "bytes": len(r.content[0].text) if r.content else 0,
            })  # fmt: skip
    return out


def main() -> None:
    """Run and save."""
    import nvh_agent  # noqa: F401 - conda dirs on PATH

    res = asyncio.run(bench())
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "bench_mcp.json").write_text(json.dumps(res, indent=1))
    print(f"start + list_tools {res['start_and_list_tools_s']} s")
    for c in res["calls"]:
        print(f"{c['tool']:<16} {c['wall_s']:>6.2f} s  error={c['error']}  feasible={c['feasible']}"
              f"  n_safe={c['n_safe']}  {c['bytes']} bytes")  # fmt: skip


if __name__ == "__main__":
    main()
