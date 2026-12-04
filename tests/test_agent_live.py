"""Live smoke test of the agent harness (calls the Claude API; costs money).

Skipped unless NVH_LIVE=1 (see conftest). Runs a short dry-run study
(surrogate only, no FE) and checks that the session connects to the MCP
servers, returns a structured final answer and is logged.
"""

import asyncio
import os

import pytest

from nvh_agent.agent.config import AuthError, StudyConfig, auth_env


@pytest.mark.live
def test_live_dry_run_study(tmp_path) -> None:
    from nvh_agent.agent.harness import run_study

    auth = os.environ.get("NVH_LIVE_AUTH", "login")  # login (default) or api-key
    try:
        auth_env(auth)
    except AuthError as exc:
        pytest.skip(str(exc))
    cfg = StudyConfig(
        auth=auth,request="raise f1 to at least 350 Hz with at most 15% added mass, "
                              "packaging envelope fixed", dry_run=True, max_turns=8,
                      max_cost_usd=2.0, effort="low")  # fmt: skip
    res = asyncio.run(run_study(cfg, studies_dir=tmp_path, db_path=tmp_path / "s.duckdb"))
    assert res.error is None, res.error
    assert res.answer is not None and res.verified_status == "dry_run"
    assert res.solver_runs == 0 and res.tool_calls >= 1 and res.cost_usd is not None
