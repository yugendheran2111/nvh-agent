"""Agent harness: one NVH design study with the Claude Agent SDK.

Flow of :func:`run_study`:

1. Parse targets and the packaging envelope from the request (deterministic,
   :mod:`nvh_agent.agent.request`); CLI overrides win.
2. Start one Claude Agent SDK session (``ClaudeSDKClient``). The bundled
   Claude Code CLI starts the five nvh MCP stdio servers once for the session
   (nvh-surrogate loads its model first, about 13 s). Built-in tools are off;
   only the nvh tools exist. Every call passes the :class:`StudyGuard`
   PreToolUse hook (solver budget, envelope, approval, dry run).
3. Record the message stream (transcript events, FE run ids, usage, cost).
4. Parse the structured final answer, verify it against the registry
   (:mod:`nvh_agent.agent.verify`), copy the HTML report, write
   ``transcript.md``, ``report.md`` and ``study.json`` to
   ``runs/studies/<study_id>/`` and log the study to DuckDB.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from nvh_agent.agent import config as cfgmod
from nvh_agent.agent.config import BASELINE_RUN_ID, StudyConfig
from nvh_agent.agent.guards import Approver, StudyGuard, registry_lookups
from nvh_agent.agent.output import FINAL_SCHEMA, FinalAnswer, FinalAnswerError, parse_final
from nvh_agent.agent.prompt import build_system_prompt, study_context, user_prompt
from nvh_agent.agent.request import parse_request
from nvh_agent.agent.transcript import render, result_json
from nvh_agent.agent.verify import Verification, baseline_info, registry_access, verify_claim

#: Callable that builds the SDK client from options (tests pass a fake).
ClientFactory = Callable[[Any], Any]
Echo = Callable[[str], None]
SERVER_START_TIMEOUT_S = 120.0


@dataclass
class StudyResult:
    """Outcome of one study (also written to study.json and the studies table)."""

    study_id: str
    study_dir: str
    status: str
    verified_status: str
    answer: dict[str, Any] | None
    verification: dict[str, Any]
    targets: dict[str, Any]
    fixed: dict[str, float]
    turns: int | None = None
    tool_calls: int = 0
    denied_calls: int = 0
    solver_runs: int = 0
    new_solves: int = 0
    study_runs: list[str] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    wall_time_s: float = 0.0
    error: str | None = None
    report_path: str | None = None


def new_study_id() -> str:
    """``study-YYYYmmdd-HHMMSS-<4 hex>``."""
    return f"study-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def _sdk_options(
    cfg: StudyConfig, system_prompt: str, guard: StudyGuard, env: dict, stderr_path: Path
) -> Any:  # noqa: ANN401 - ClaudeAgentOptions
    """ClaudeAgentOptions for a study."""
    from claude_agent_sdk import (
        ClaudeAgentOptions,
        HookMatcher,
        PermissionResultAllow,
        PermissionResultDeny,
    )

    async def can_use_tool(name: str, args: dict, ctx: Any) -> Any:  # noqa: ANN401
        # The PreToolUse hook already decided (and counted); this only answers
        # permission prompts the CLI might still raise for allowed nvh tools.
        if name.startswith("mcp__nvh-") or not name.startswith("mcp__"):
            return PermissionResultAllow()
        return PermissionResultDeny(message=f"{name} is not available in this study")

    def on_stderr(line: str) -> None:
        with stderr_path.open("a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")

    return ClaudeAgentOptions(
        model=cfg.model,
        effort=cfg.effort,
        system_prompt=system_prompt,
        tools=[],  # no built-in tools (no shell, no file access)
        mcp_servers=cfgmod.mcp_servers(),
        strict_mcp_config=True,
        setting_sources=[],  # ignore user / project settings, hooks and CLAUDE.md
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[guard.pre_tool_use])]},
        can_use_tool=can_use_tool,
        max_turns=cfg.max_turns,
        max_budget_usd=cfg.max_cost_usd,
        output_format={"type": "json_schema", "schema": FINAL_SCHEMA},
        cwd=str(cfgmod.REPO_ROOT),
        env={**env, "MCP_TIMEOUT": cfgmod.MCP_TIMEOUT_MS},
        stderr=on_stderr,
    )


class ServerStartError(RuntimeError):
    """An MCP server did not connect; the study is stopped before any model call."""


async def wait_for_servers(client: Any, timeout_s: float = SERVER_START_TIMEOUT_S) -> float:  # noqa: ANN401
    """Wait until no MCP server is pending (the CLI connects them in the background).

    The prompt is sent only afterwards, so the first model turn already sees all
    15 tools (nvh-surrogate needs ~13 s to load its model).

    Returns:
        Seconds waited.

    Raises:
        ServerStartError: A server failed, or one is still pending after the timeout.

    """
    t0 = time.perf_counter()
    while True:
        servers = (await client.get_mcp_status()).get("mcpServers", [])
        states = {s.get("name"): s.get("status") for s in servers}
        missing = [n for n in cfgmod.SERVER_NAMES if n not in states]
        bad = {n: s for n, s in states.items() if s not in ("connected", "pending")}
        if missing or bad:
            raise ServerStartError(f"MCP servers not available: missing {missing}, {bad}")
        if all(s == "connected" for s in states.values()):
            return time.perf_counter() - t0
        if time.perf_counter() - t0 > timeout_s:
            raise ServerStartError(f"MCP servers still pending after {timeout_s:.0f} s: {states}")
        await asyncio.sleep(0.5)


def _default_client(options: Any) -> Any:  # noqa: ANN401
    """The real SDK client."""
    from claude_agent_sdk import ClaudeSDKClient

    return ClaudeSDKClient(options=options)


class _Recorder:
    """Collects transcript events, FE runs and the result from the SDK stream."""

    def __init__(self, guard: StudyGuard, echo: Echo) -> None:
        self.events: list[dict[str, Any]] = []
        self.names: dict[str, str] = {}
        self.study_runs: list[str] = []
        self.new_solves = 0
        self.tool_calls = 0
        self.report_paths: list[str] = []
        self.result: dict[str, Any] | None = None
        self.structured: Any = None
        self.rate_limits: list[dict[str, Any]] = []
        self.guard = guard
        self.echo = echo
        self.t0 = time.perf_counter()

    def _t(self) -> str:
        return f"[{time.perf_counter() - self.t0:6.1f} s]"

    def handle(self, msg: Any) -> None:  # noqa: ANN401 - SDK message
        from claude_agent_sdk import (
            AssistantMessage,
            RateLimitEvent,
            ResultMessage,
            SystemMessage,
            TextBlock,
            ThinkingBlock,
            ToolResultBlock,
            ToolUseBlock,
            UserMessage,
        )

        if isinstance(msg, RateLimitEvent):
            info = msg.rate_limit_info
            entry = {"status": info.status, "type": info.rate_limit_type,
                     "utilization": info.utilization, "resets_at": info.resets_at}  # fmt: skip
            self.rate_limits.append(entry)
            self.events.append({"kind": "system", "text": f"rate limit event: {entry}"})
            if info.status != "allowed":
                self.echo(f"{self._t()} plan usage limit: {entry}")
        elif isinstance(msg, SystemMessage) and msg.subtype == "init":
            servers = msg.data.get("mcp_servers") or []
            status = ", ".join(f"{s.get('name')}: {s.get('status')}" for s in servers)
            self.events.append({"kind": "system", "text": f"MCP servers: {status}"})
            self.echo(f"{self._t()} session started; MCP servers: {status}")
        elif isinstance(msg, AssistantMessage):
            for b in msg.content:
                if isinstance(b, TextBlock) and b.text.strip():
                    self.events.append({"kind": "text", "text": b.text})
                    first = b.text.strip().splitlines()[0][:110]
                    self.echo(f"{self._t()} agent: {first}")
                elif isinstance(b, ThinkingBlock):
                    self.events.append({"kind": "thinking", "text": b.thinking})
                elif isinstance(b, ToolUseBlock):
                    self.names[b.id] = b.name
                    self.events.append({"kind": "tool_use", "id": b.id, "name": b.name,
                                        "input": b.input})  # fmt: skip
                    if b.name.startswith("mcp__"):
                        self.tool_calls += 1
                        self.echo(f"{self._t()} tool: {b.name.removeprefix('mcp__')}")
        elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for b in msg.content:
                if isinstance(b, ToolResultBlock):
                    self._tool_result(b)
        elif isinstance(msg, ResultMessage):
            self.structured = msg.structured_output
            self.result = {
                "subtype": msg.subtype, "is_error": msg.is_error, "num_turns": msg.num_turns,
                "duration_ms": msg.duration_ms, "duration_api_ms": msg.duration_api_ms,
                "total_cost_usd": msg.total_cost_usd, "usage": msg.usage,
                "model_usage": msg.model_usage, "stop_reason": msg.stop_reason,
                "terminal_reason": msg.terminal_reason, "errors": msg.errors,
                "session_id": msg.session_id, "api_error_status": msg.api_error_status,
                "permission_denials": len(msg.permission_denials or []),
            }  # fmt: skip
            self.events.append({"kind": "result", **self.result})

    def _tool_result(self, b: Any) -> None:  # noqa: ANN401 - ToolResultBlock
        name = self.names.get(b.tool_use_id, "")
        self.events.append({"kind": "tool_result", "id": b.tool_use_id, "name": name,
                            "content": b.content, "is_error": bool(b.is_error)})  # fmt: skip
        if b.is_error:
            text = str(b.content)[:160].replace("\n", " ")
            self.echo(f"{self._t()}   -> error: {text}")
            return
        data = result_json(b.content)
        if not isinstance(data, dict):
            return
        short = name.removeprefix("mcp__")
        if short in ("nvh-post__evaluate_design", "nvh-solver__run_modal") and data.get("run_id"):
            self.study_runs.append(data["run_id"])
            cached = (data.get("cached") or {}).get("run") if short.endswith("design") \
                else data.get("cached")  # fmt: skip
            if not cached:
                self.new_solves += 1
            f = data.get("frequencies_hz") or []
            self.echo(f"{self._t()}   -> {data['run_id']} f1 = "
                      f"{f[0] if f else '?'} Hz, passed = {data.get('passed')}")  # fmt: skip
        if short == "nvh-post__generate_report":
            self.report_paths += [r.get("path") for r in data.get("reports", []) if r.get("path")]


def _usage_totals(result: dict[str, Any] | None) -> dict[str, int]:
    """Token totals from the ResultMessage usage."""
    u = (result or {}).get("usage") or {}
    return {
        "input_tokens": int(u.get("input_tokens") or 0),
        "output_tokens": int(u.get("output_tokens") or 0),
        "cache_read_tokens": int(u.get("cache_read_input_tokens") or 0),
        "cache_creation_tokens": int(u.get("cache_creation_input_tokens") or 0),
    }


def _side_effects(baseline: str, run_id: str) -> list[str]:
    """Markdown table of modes 1-6 tracked by MAC, computed by the harness."""
    from nvh_agent.agent.verify import open_study_workspace
    from nvh_agent.pipeline import compare_runs

    cmp = compare_runs(baseline, run_id, 6, ws=open_study_workspace())
    rows = ["| baseline mode | label | Hz | new mode | label | Hz | shift % | MAC | flag |",
            "|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for p in cmp["pairs"]:
        flags = []
        if p["good"] and p["shift_pct"] is not None and p["shift_pct"] < -10:
            flags.append("drop > 10 %")
        if p["switched"]:
            flags.append("order switched")
        if not p["good"]:
            flags.append("no good match (MAC < 0.7)")
        rows.append(f"| {p['baseline_mode']} | {p['baseline_label']} | {p['baseline_hz']} | "
                    f"{p['mode']} | {p['label']} | {p['hz']} | {p['shift_pct']:+.1f} | "
                    f"{p['mac']:.3f} | {', '.join(flags) or '-'} |")  # fmt: skip
    return rows


def harness_section(v: Verification, chosen: str | None, baseline: str) -> str:
    """The harness-computed part of report.md (verification, criteria, MAC side effects)."""
    out = [
        "", "---", "", "## Harness verification (independent of the agent's text)", "",
        f"Verified status: **{v.status}** (targets from the {v.targets_source}: "
        f"`{json.dumps(v.targets)}`)",
        "", "| check | ok | detail |", "|---|---|---|",
    ]  # fmt: skip
    for c in v.checks:
        out.append(f"| {c['check']} | {'yes' if c['ok'] else 'NO'} | {c['detail']} |")
    if v.chosen_evaluation:
        out += ["", f"Target evaluation of {chosen} from the registry:", "",
                "| criterion | value | limit | status | margin |",
                "|---|---|---|---|---|"]  # fmt: skip
        for c in v.chosen_evaluation.get("criteria", []):
            out.append(f"| {c['name']} | {c['value']} {c['unit']} | {c['limit']} | "
                       f"{c['status']} | {c['margin']} |")  # fmt: skip
    if chosen and chosen != baseline:
        try:
            out += ["", f"Modes 1-6, {baseline} -> {chosen}, tracked by MAC:", "",
                    *_side_effects(baseline, chosen)]  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - the report must still be written
            out += ["", f"(MAC side-effect table not available: {exc})"]
    return "\n".join(out) + "\n"


async def run_study(
    cfg: StudyConfig,
    client_factory: ClientFactory | None = None,
    approver: Approver | None = None,
    echo: Echo = print,
    studies_dir: Path | None = None,
    db_path: Path | None = None,
    log: bool = True,
    lookups: tuple[Any, Any] | None = None,
    access: tuple[Any, Any, Any] | None = None,
    env: dict[str, str] | None = None,
) -> StudyResult:
    """Run one study end to end (see module docstring).

    Args:
        cfg: Study configuration.
        client_factory: Builds the SDK client from options (default: ClaudeSDKClient).
        approver: Console approval for FE calls beyond ``cfg.approve_above``.
        echo: Progress output.
        studies_dir: Parent of the study folder (default runs/studies).
        db_path: DuckDB file for the studies table (default: registry database).
        log: Write the studies row.
        lookups: (design lookup, mesh lookup) for the envelope guard (default: registry).
        access: (get_run, evaluate, get_params) for verification (default: registry).
        env: Auth environment for the CLI (default: from ``cfg.auth``).

    Returns:
        The study result.

    """
    t_start = time.perf_counter()
    study_id = cfg.study_id or new_study_id()
    out_dir = (studies_dir or cfgmod.STUDIES_DIR) / study_id
    out_dir.mkdir(parents=True, exist_ok=True)

    base_id = cfg.baseline_run_id or BASELINE_RUN_ID
    base_info = baseline_info(base_id)
    parsed = parse_request(cfg.request, base_info.get("params"))
    targets = dict(cfg.targets) if cfg.targets is not None else parsed.targets
    fixed = {**parsed.fixed, **cfg.fixed}
    min_wall = cfg.min_wall_mm if cfg.min_wall_mm is not None else parsed.min_wall_mm
    from nvh_agent.surrogate.search import ENVELOPE_FIXED

    design_lookup, mesh_lookup = lookups or registry_lookups()
    guard = StudyGuard(fixed=fixed, budget=0 if cfg.dry_run else cfg.solver_budget,
                       approve_above=cfg.approve_above, dry_run=cfg.dry_run, approver=approver,
                       design_lookup=design_lookup, mesh_lookup=mesh_lookup,
                       search_default_fixed=dict(ENVELOPE_FIXED),
                       min_wall_mm=min_wall)  # fmt: skip
    context = study_context(study_id, cfg.request, targets, fixed, guard.budget,
                            cfg.approve_above, cfg.dry_run, base_info, min_wall)  # fmt: skip
    system_prompt = build_system_prompt(context)
    (out_dir / "system_prompt.md").write_text(system_prompt, encoding="utf-8")
    header = {"study_id": study_id, "request": cfg.request, "model": cfg.model,
              "effort": cfg.effort, "targets": targets, "fixed_params": fixed,
              "parse_notes": parsed.notes, "solver_budget": guard.budget,
              "dry_run": cfg.dry_run, "auth": cfg.auth, "baseline_run_id": base_id,
              "min_wall_mm": min_wall}  # fmt: skip
    echo(f"study {study_id}: targets {json.dumps(targets)}, fixed {json.dumps(fixed)}, "
         f"solver budget {guard.budget}")  # fmt: skip

    rec = _Recorder(guard, echo)
    error = None
    try:
        auth = env if env is not None else cfgmod.auth_env(cfg.auth)
        options = _sdk_options(cfg, system_prompt, guard, auth, out_dir / "cli_stderr.log")
        echo(f"starting 5 MCP servers ({', '.join(cfgmod.SERVER_NAMES)}); nvh-surrogate loads "
             "its model first, about 13 s ...")  # fmt: skip
        with cfgmod.scrubbed_environ(cfg.auth) as removed:
            note = (f"auth {cfg.auth}: removed {len(removed)} variable(s) from the CLI "
                    f"environment: {', '.join(removed) or 'none'}")  # fmt: skip
            rec.events.append({"kind": "system", "text": note})
            header["scrubbed_env_vars"] = removed
            async with (client_factory or _default_client)(options) as client:
                ready = await wait_for_servers(client)
                echo(f"MCP servers ready after {ready:.1f} s")
                rec.events.append({"kind": "system",
                                   "text": f"MCP servers ready after {ready:.1f} s"})  # fmt: skip
                await client.query(user_prompt(cfg.request))
                async for msg in client.receive_response():
                    rec.handle(msg)
    except Exception as exc:  # noqa: BLE001 - record any failure in the study log
        error = f"{type(exc).__name__}: {exc}"
        echo(f"study failed: {error}")
        rec.events.append({"kind": "system", "text": f"harness error: {error}"})

    rejected = [r for r in rec.rate_limits if r["status"] == "rejected"]
    if rejected or (rec.result or {}).get("api_error_status") == 429:
        limit = f"plan usage / rate limit reached: {rejected[-1] if rejected else 'HTTP 429'}"
        error = f"{limit}; {error}" if error else limit
        echo(f"study stopped: {limit} (not retried)")

    answer: FinalAnswer | None = None
    try:
        answer = parse_final(rec.structured)
    except FinalAnswerError as exc:
        error = error or str(exc)
        rec.events.append({"kind": "system", "text": f"final answer: {exc}"})

    if cfg.dry_run:
        v = Verification("dry_run", targets=targets,
                         checks=[{"check": "dry_run", "ok": True,
                                  "detail": "no FE runs; nothing to verify"}])  # fmt: skip
    else:
        try:
            get_run, evaluate, get_params = access or registry_access()
            v = verify_claim(
                answer, targets, fixed, base_id, rec.study_runs,
                guard.fe_calls, guard.budget, get_run, evaluate, get_params,
                min_wall_mm=min_wall,
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - verification failure is a result too
            v = Verification(
                "unverifiable",
                targets=targets,
                checks=[
                    {"check": "verification", "ok": False, "detail": f"{type(exc).__name__}: {exc}"}
                ],
            )

    report_path = None
    src = (answer.report_path if answer else None) or (rec.report_paths[-1]
                                                       if rec.report_paths else None)  # fmt: skip
    if src and Path(src).is_file():
        report_path = str(out_dir / "report.html")
        shutil.copyfile(src, report_path)

    status = answer.status if answer else "error"
    summary = answer.summary_markdown if answer else f"No final answer ({error})."
    chosen = answer.chosen_run_id if answer else None
    (out_dir / "report.md").write_text(
        f"# {study_id}\n\n**Request:** {cfg.request}\n\n{summary.strip()}\n"
        + harness_section(v, chosen, base_id),
        encoding="utf-8",
    )
    transcript_path = out_dir / "transcript.md"
    transcript_path.write_text(render(rec.events, header), encoding="utf-8")

    usage = _usage_totals(rec.result)
    result = StudyResult(
        study_id=study_id, study_dir=str(out_dir), status=status, verified_status=v.status,
        answer=answer.to_dict() if answer else None, verification=v.to_dict(),
        targets=targets, fixed=fixed, turns=(rec.result or {}).get("num_turns"),
        tool_calls=rec.tool_calls, denied_calls=guard.denied, solver_runs=guard.fe_calls,
        new_solves=rec.new_solves, study_runs=list(dict.fromkeys(rec.study_runs)),
        usage={**usage, "model_usage": (rec.result or {}).get("model_usage")},
        cost_usd=(rec.result or {}).get("total_cost_usd"),
        wall_time_s=round(time.perf_counter() - t_start, 1), error=error,
        report_path=report_path,
    )  # fmt: skip
    (out_dir / "study.json").write_text(
        json.dumps({**asdict(result), "header": header, "session": rec.result,
                    "guard_log": guard.log, "rate_limits": rec.rate_limits},
                   indent=1, default=str),
        encoding="utf-8",
    )  # fmt: skip
    if log:
        from nvh_agent.agent.studylog import log_study
        from nvh_agent.data.duckdb_registry import git_commit

        log_study({
            "study_id": study_id, "git_commit": git_commit(), "request": cfg.request,
            "model": cfg.model, "effort": cfg.effort, "auth": cfg.auth, "dry_run": cfg.dry_run,
            "solver_budget": guard.budget, "status": status, "verified_status": v.status,
            "turns": result.turns, "tool_calls": result.tool_calls,
            "denied_calls": result.denied_calls, "solver_runs": result.solver_runs,
            "new_solves": result.new_solves, **usage, "cost_usd": result.cost_usd,
            "wall_time_s": result.wall_time_s, "chosen_run_id": chosen,
            "baseline_run_id": base_id, "targets": targets, "fixed_params": fixed,
            "model_usage": (rec.result or {}).get("model_usage"),
            "claim": result.answer, "verification": result.verification,
            "study_dir": str(out_dir), "transcript_path": str(transcript_path),
            "report_path": report_path, "error": error,
        }, db_path)  # fmt: skip
    echo(f"study {study_id}: status {status}, verified {v.status}, FE {guard.fe_calls}/"
         f"{guard.budget}, turns {result.turns}, cost {result.cost_usd} USD, "
         f"{result.wall_time_s} s -> {out_dir}")  # fmt: skip
    return result
