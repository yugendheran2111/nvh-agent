"""Configuration of an agent study: defaults, MCP servers, authentication.

Authentication: the Claude Agent SDK runs the bundled Claude Code CLI as a
subprocess, and the CLI authenticates every model request. Two modes:

- ``login`` (default, personal use): the Claude login stored by ``claude``
  (``~/.claude/.credentials.json``); usage counts against that plan. Every
  API-key / provider variable is removed from the environment the CLI
  inherits (:func:`scrubbed_environ`), so the login is the only credential
  it can use.
- ``api-key``: ``ANTHROPIC_API_KEY`` from the environment or from a
  gitignored ``.env`` file at the repository root. Usage is billed per token
  to the Claude Console organisation of the key.

The key is never written to disk by the harness and never logged.

The SDK passes its whole process environment to the CLI and ``options.env``
can only add variables, so removal has to happen in ``os.environ`` itself,
for the duration of the session (:func:`scrubbed_environ`). The same step
drops the variables of an enclosing Claude Code session (``CLAUDE_*``, e.g.
when the harness is started from a Claude Code terminal), which would
otherwise leak into the study's CLI.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_CONFIG = REPO_ROOT / ".mcp.json"
DOTENV = REPO_ROOT / ".env"
SKILLS_DIR = REPO_ROOT / "skills"
STUDIES_DIR = REPO_ROOT / "runs" / "studies"

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
DEFAULT_SOLVER_BUDGET = 8
DEFAULT_MAX_TURNS = 40
DEFAULT_MAX_COST_USD = 10.0
BASELINE_RUN_ID = "modal-0bb46087782c"  # default bracket, see nvh_agent/data/baseline_default.json
SERVER_NAMES = ("nvh-cad", "nvh-mesh", "nvh-solver", "nvh-post", "nvh-surrogate")
SKILL_NAMES = ("modal-check", "design-change", "report")
AUTH_MODES = ("login", "api-key")
DEFAULT_AUTH = "login"
API_KEY_VAR = "ANTHROPIC_API_KEY"
#: Removed in login mode: every ANTHROPIC_* variable (API key, auth token, base
#: URL, profile, workload-identity federation) plus third-party providers.
LOGIN_SCRUB_PREFIXES = ("ANTHROPIC_",)
LOGIN_SCRUB_VARS = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                    "CLAUDE_CODE_USE_FOUNDRY", "AWS_BEARER_TOKEN_BEDROCK",
                    "CLAUDE_CODE_API_KEY_HELPER")  # fmt: skip
#: CLAUDE_* variables kept (the login token / config dir), all others are
#: dropped in every mode: they belong to an enclosing Claude Code session.
CLAUDE_KEEP_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH")

#: Environment of the MCP server processes. The DOE runs and the baseline live
#: in the DuckDB registry; .frd files are dropped after a clean parse (29 MB each).
SERVER_ENV = {"NVH_REGISTRY_BACKEND": "duckdb", "NVH_KEEP_FRD": "0"}
#: Claude Code waits this long for an MCP server to start (nvh-surrogate: ~13 s).
MCP_TIMEOUT_MS = "90000"


class AuthError(RuntimeError):
    """No usable credentials for the selected auth mode."""


@dataclass
class StudyConfig:
    """Everything that defines one study.

    Attributes:
        request: The engineer's plain-language request.
        model: Claude model id.
        effort: Effort level (low / medium / high / xhigh / max).
        solver_budget: Allowed FE calls (evaluate_design + run_modal).
        max_turns: Agent turn limit.
        max_cost_usd: Hard cost cap passed to the SDK (USD).
        approve_above: Ask on the console before FE call N+1 (None: never).
        dry_run: Surrogate only, no FE call is allowed.
        targets: Target dict overriding the one parsed from the request.
        fixed: Fixed parameters overriding / extending the parsed envelope (mm).
        auth: "api-key" or "login".
        study_id: Fixed study id (default: generated).
        baseline_run_id: Registered run the study starts from (default: the
            default bracket). The envelope is fixed at this design's values and
            mass changes are relative to it.
        min_wall_mm: Minimum wall thickness in mm, overriding the one parsed from
            the request (None: use the parsed value, if any).
    """

    request: str
    model: str = DEFAULT_MODEL
    effort: str = DEFAULT_EFFORT
    solver_budget: int = DEFAULT_SOLVER_BUDGET
    max_turns: int = DEFAULT_MAX_TURNS
    max_cost_usd: float = DEFAULT_MAX_COST_USD
    approve_above: int | None = None
    dry_run: bool = False
    targets: dict[str, Any] | None = None
    fixed: dict[str, float] = field(default_factory=dict)
    auth: str = DEFAULT_AUTH
    study_id: str | None = None
    baseline_run_id: str = BASELINE_RUN_ID
    min_wall_mm: float | None = None


def read_dotenv(path: Path = DOTENV) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines of a .env file (comments, ``export`` and quotes allowed)."""
    if not path.is_file():
        return {}
    out = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        out[key.strip()] = value.strip().strip("'\"")
    return out


def auth_env(mode: str, environ: dict[str, str] | None = None, dotenv: Path = DOTENV) -> dict:
    """Environment entries for the CLI subprocess for an auth mode.

    Args:
        mode: "api-key" or "login".
        environ: Process environment (default ``os.environ``).
        dotenv: .env file consulted when the key is not in the environment.

    Returns:
        Entries to add to the subprocess environment (the key for api-key mode,
        nothing for login mode).

    Raises:
        AuthError: Unknown mode, or api-key mode without a key.

    """
    environ = dict(os.environ if environ is None else environ)
    if mode not in AUTH_MODES:
        raise AuthError(f"unknown auth mode {mode!r}; use one of {AUTH_MODES}")
    if mode == "login":
        return {}  # keys in the environment are removed by scrubbed_environ
    key = environ.get(API_KEY_VAR) or read_dotenv(dotenv).get(API_KEY_VAR)
    if not key:
        raise AuthError(
            f"no {API_KEY_VAR}: set it in the environment or in a gitignored .env at "
            f"{dotenv.parent} (line '{API_KEY_VAR}=...'), or pass --auth login to use "
            "your Claude login instead"
        )
    return {API_KEY_VAR: key}


#: Server name -> script in ``mcp_servers/``.
SERVER_SCRIPTS = {
    "nvh-cad": "cad_server.py",
    "nvh-mesh": "mesh_server.py",
    "nvh-solver": "solver_server.py",
    "nvh-post": "post_server.py",
    "nvh-surrogate": "surrogate_server.py",
}


def default_mcp_config(python: str | None = None, repo: Path = REPO_ROOT) -> dict[str, Any]:
    """The ``.mcp.json`` content for this checkout (absolute paths of this machine).

    Args:
        python: Interpreter that runs the servers; default the current one.
        repo: Repository root.

    Returns:
        ``{"mcpServers": {name: {"type", "command", "args", "env"}}}``.

    """
    exe = python or sys.executable
    return {
        "mcpServers": {
            name: {
                "type": "stdio",
                "command": exe,
                "args": [str(repo / "mcp_servers" / script)],
                "env": {},
            }
            for name, script in SERVER_SCRIPTS.items()
        }
    }


def load_mcp_config(path: Path = MCP_CONFIG) -> dict[str, Any]:
    """The MCP server config: ``.mcp.json`` if present, else :func:`default_mcp_config`.

    ``.mcp.json`` holds machine-specific absolute paths and is not committed;
    write it with ``python scripts/write_mcp_config.py``.

    Args:
        path: Config file to read.

    Returns:
        The parsed config with an ``mcpServers`` mapping.

    """
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return default_mcp_config()


def mcp_servers(path: Path = MCP_CONFIG) -> dict[str, dict[str, Any]]:
    """The five nvh stdio servers from .mcp.json, with the study server environment."""
    cfg = load_mcp_config(path)["mcpServers"]
    missing = [n for n in SERVER_NAMES if n not in cfg]
    if missing:
        raise KeyError(f"{path.name} lacks servers {missing}")
    return {
        name: {
            "type": "stdio",
            "command": cfg[name]["command"],
            "args": list(cfg[name].get("args", [])),
            "env": {**cfg[name].get("env", {}), **SERVER_ENV},
        }
        for name in SERVER_NAMES
    }


def vars_to_scrub(mode: str, environ: MutableMapping[str, str]) -> list[str]:
    """Names of the variables :func:`scrubbed_environ` removes for an auth mode.

    Args:
        mode: "login" or "api-key".
        environ: Environment to inspect.

    Returns:
        Sorted variable names: in every mode the CLAUDE_* variables of an
        enclosing Claude Code session (except :data:`CLAUDE_KEEP_VARS`); in
        login mode also every ANTHROPIC_* and third-party provider variable.

    """
    names = {k for k in environ if k == "CLAUDECODE" or
             (k.startswith("CLAUDE_") and k not in CLAUDE_KEEP_VARS)}  # fmt: skip
    if mode == "login":
        names |= {k for k in environ if k.startswith(LOGIN_SCRUB_PREFIXES)}
        names |= {k for k in LOGIN_SCRUB_VARS if k in environ}
    return sorted(names)


@contextmanager
def scrubbed_environ(
    mode: str, environ: MutableMapping[str, str] | None = None
) -> Iterator[list[str]]:
    """Remove auth / host-session variables from the environment, restore them after.

    The Claude Agent SDK starts the CLI with a copy of ``os.environ``, so a
    variable removed here is invisible to the CLI and to the MCP servers it
    starts.

    Args:
        mode: "login" or "api-key".
        environ: Environment to edit (default ``os.environ``).

    Yields:
        The removed variable names (values are never exposed).

    """
    environ = os.environ if environ is None else environ
    names = vars_to_scrub(mode, environ)
    saved = {k: environ.pop(k) for k in names}
    try:
        yield names
    finally:
        for k, v in saved.items():
            environ.setdefault(k, v)
