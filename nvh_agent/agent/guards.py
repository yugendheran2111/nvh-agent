"""Harness-side guard rails: solver budget, packaging envelope, approval, dry run.

Every tool call of the agent passes :meth:`StudyGuard.pre_tool_use`, which is
registered as a ``PreToolUse`` hook of the Claude Agent SDK. A PreToolUse hook
runs for every tool call regardless of permission rules, so the limits hold
even if the prompt is ignored. A denied call returns a reason the agent can
act on (budget used, which fixed parameter it tried to change, ...).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from nvh_agent.cad.params import BracketParams

#: Tools that run the FE solver (one unit of the solver budget each).
FE_TOOLS = frozenset({"mcp__nvh-post__evaluate_design", "mcp__nvh-solver__run_modal"})
NVH_PREFIX = "mcp__nvh-"
REL_TOL = 1e-9

#: (design id) -> parameter dict, or None if unknown.
DesignLookup = Callable[[str], "dict[str, Any] | None"]
#: (mesh id) -> design id, or None if unknown.
MeshLookup = Callable[[str], "str | None"]
#: (prompt) -> True to approve.
Approver = Callable[[str], bool]


def default_params() -> dict[str, Any]:
    """Default bracket parameters (what a missing parameter becomes)."""
    return BracketParams().to_dict()


def envelope_violations(params: Mapping[str, Any] | None, fixed: Mapping[str, float]) -> list[str]:
    """Fixed parameters a full design would change.

    Args:
        params: Partial parameter dict as passed to a tool (missing = default).
        fixed: Fixed parameter values.

    Returns:
        One message per violated parameter (empty if the design respects them).

    """
    params = dict(params or {})
    defaults = default_params()
    out = []
    for k, v in fixed.items():
        eff = params.get(k, defaults.get(k))
        try:
            same = abs(float(eff) - float(v)) <= REL_TOL * max(1.0, abs(float(v)))
        except (TypeError, ValueError):
            same = False
        if not same:
            src = "given" if k in params else "default"
            out.append(f"{k}={eff!r} ({src}) but it is fixed at {v:g}")
    return out


def search_violations(fixed_arg: Mapping[str, Any] | None, fixed: Mapping[str, float],
                      default_fixed: Mapping[str, float] | None = None) -> list[str]:  # fmt: skip
    """Fixed parameters a surrogate search would vary or move.

    Args:
        fixed_arg: ``fixed_params`` passed to suggest_designs / pareto_front.
        fixed: Fixed parameter values of the study.
        default_fixed: What the tool uses when fixed_arg is None.

    Returns:
        One message per parameter that is free or held at another value.

    """
    held = dict(default_fixed or {}) if fixed_arg is None else dict(fixed_arg)
    out = []
    for k, v in fixed.items():
        if k not in held:
            out.append(f"{k} would be varied but it is fixed at {v:g}")
            continue
        try:
            same = abs(float(held[k]) - float(v)) <= REL_TOL * max(1.0, abs(float(v)))
        except (TypeError, ValueError):
            same = False
        if not same:
            out.append(f"{k}={held[k]!r} but it is fixed at {v:g}")
    return out


@dataclass
class GuardDecision:
    """Outcome of one tool-call check."""

    allow: bool
    reason: str = ""
    fe_call: bool = False


@dataclass
class StudyGuard:
    """Counts FE calls and enforces the envelope for one study.

    Attributes:
        fixed: Fixed parameters (the packaging envelope).
        budget: Allowed FE calls.
        approve_above: Ask the approver before FE call N+1 (None: never).
        dry_run: Deny every FE call (and CAD / mesh builds).
        approver: Called with a prompt for approval (default: console).
        design_lookup: Design id -> params (for mesh_design).
        mesh_lookup: Mesh id -> design id (for run_modal).
        search_default_fixed: What pareto_front holds when fixed_params is None.
        fe_calls: FE calls allowed so far.
        log: Every decision (tool, input, allow, reason).
    """

    fixed: dict[str, float]
    budget: int
    approve_above: int | None = None
    dry_run: bool = False
    approver: Approver | None = None
    design_lookup: DesignLookup | None = None
    mesh_lookup: MeshLookup | None = None
    search_default_fixed: dict[str, float] | None = None
    fe_calls: int = 0
    log: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Lock for concurrent hook calls (parallel tool use)."""
        self._lock = asyncio.Lock()

    @property
    def denied(self) -> int:
        """Number of denied calls."""
        return sum(1 for e in self.log if not e["allow"])

    def _design_violations(self, design_id: str) -> list[str]:
        """Envelope violations of a registered design (unknown designs pass to the tool)."""
        params = self.design_lookup(design_id) if self.design_lookup else None
        return envelope_violations(params, self.fixed) if params is not None else []

    def _mesh_violations(self, mesh_id: str) -> list[str]:
        """Envelope violations of the design behind a registered mesh."""
        did = self.mesh_lookup(mesh_id) if self.mesh_lookup else None
        return self._design_violations(did) if did else []

    def check(self, tool: str, args: Mapping[str, Any]) -> GuardDecision:
        """Decide one call without side effects on the FE count (see :meth:`decide`)."""
        if not tool.startswith("mcp__"):
            return GuardDecision(True)  # internal SDK tools (e.g. structured output)
        if not tool.startswith(NVH_PREFIX):
            return GuardDecision(False, f"{tool} is not available in this study; "
                                        "use the nvh-* tools")  # fmt: skip
        name = tool.split("__")[-1]
        fe = tool in FE_TOOLS
        if self.dry_run and (fe or name in ("build_design", "mesh_design")):
            return GuardDecision(False, "dry run: FE (and CAD / mesh builds) are disabled; "
                                        "work with nvh-surrogate only and report predictions "
                                        "as predictions", fe)  # fmt: skip
        problems: list[str] = []
        if name in ("evaluate_design", "build_design"):
            problems = envelope_violations(args.get("params"), self.fixed)
        elif name == "mesh_design":
            problems = self._design_violations(str(args.get("design_id", "")))
        elif name == "run_modal":
            problems = self._mesh_violations(str(args.get("mesh_id", "")))
        elif name in ("suggest_designs", "pareto_front"):
            default = self.search_default_fixed if name == "pareto_front" else None
            problems = search_violations(args.get("fixed_params"), self.fixed, default)
        if problems:
            fixed = ", ".join(f'"{k}": {v:g}' for k, v in self.fixed.items())
            arg = "fixed_params" if name in ("suggest_designs", "pareto_front") else "params"
            return GuardDecision(
                False,
                f"denied by the harness: the packaging envelope is fixed ({'; '.join(problems)})."
                f" Pass {{{fixed}}} in {arg} and change only the free parameters.",
                fe,
            )
        if fe and self.fe_calls >= self.budget:
            return GuardDecision(
                False,
                f"denied by the harness: solver budget used ({self.fe_calls} of {self.budget} "
                "FE calls). Do not call evaluate_design or run_modal again. Stop and give the "
                "final answer with the best FE-verified design so far (status "
                "budget_exhausted unless a run already passed).",
                fe,
            )
        return GuardDecision(True, "", fe)

    async def decide(self, tool: str, args: Mapping[str, Any]) -> GuardDecision:
        """Check a call, ask for approval if needed, count allowed FE calls, log it."""
        async with self._lock:
            d = self.check(tool, args)
            if d.allow and d.fe_call and self.approve_above is not None:
                if self.fe_calls >= self.approve_above:
                    prompt = (f"FE call {self.fe_calls + 1} of budget {self.budget}: {tool} "
                              f"{dict(args)}. Approve? [y/N] ")  # fmt: skip
                    ok = await asyncio.to_thread(self.approver or console_approver, prompt)
                    if not ok:
                        d = GuardDecision(False, "denied by the engineer at the approval "
                                                 "prompt; do not run more FE. Give the final "
                                                 "answer with what you have.", True)  # fmt: skip
            if d.allow and d.fe_call:
                self.fe_calls += 1
            self.log.append({"tool": tool, "input": dict(args), "allow": d.allow,
                             "reason": d.reason, "fe_call": d.fe_call})  # fmt: skip
            return d

    async def pre_tool_use(
        self,
        hook_input: Mapping[str, Any],
        tool_use_id: str | None,
        context: Any,  # noqa: ANN401 - SDK HookContext
    ) -> dict[str, Any]:
        """PreToolUse hook callback (Claude Agent SDK signature)."""
        d = await self.decide(hook_input.get("tool_name", ""), hook_input.get("tool_input") or {})
        out: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if d.allow else "deny",
        }
        if d.reason:
            out["permissionDecisionReason"] = d.reason
        return {"hookSpecificOutput": out}


def console_approver(prompt: str) -> bool:
    """Ask on the console; anything but y / yes denies."""
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def registry_lookups() -> tuple[DesignLookup, MeshLookup]:
    """Design and mesh lookups on the study workspace (DuckDB registry)."""
    from nvh_agent.agent.verify import open_study_workspace

    ws = open_study_workspace()

    def design(did: str) -> dict[str, Any] | None:
        try:
            return ws.registry.get("design", did).get("params")
        except KeyError:
            return None

    def mesh(mid: str) -> str | None:
        try:
            return ws.registry.get("mesh", mid).get("design_id")
        except KeyError:
            return None

    return design, mesh
