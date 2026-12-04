"""Artifact registry: designs, meshes, modal runs and reports, plus an audit trail.

The MCP servers and :mod:`nvh_agent.pipeline` talk only to the abstract
:class:`Registry`. :func:`open_registry` picks the backend: a JSON index
(:class:`JsonRegistry`, default, used by most tests) or DuckDB
(:class:`nvh_agent.data.duckdb_registry.DuckDbRegistry`, typed analysis
tables), selected with ``NVH_REGISTRY_BACKEND=duckdb`` without changing
server code.

IDs are content hashes: ``design-<12 hex>`` (normalised parameters),
``mesh-<12 hex>`` (design id + mesh settings), ``modal-<12 hex>`` (the step-4
run id) and ``report-<12 hex>`` (run ids + targets). DOE samples are
``doe_point`` records (``<set>-<index>``). Registering an existing
id again is idempotent: the record is updated, not duplicated.

Every MCP tool call is appended to the audit trail with tool name, arguments,
duration (s), status (``ok`` / ``error``) and the error message.

Storage layout under the workspace root (default ``<repo>/runs/mcp``,
override with ``NVH_RUNS_ROOT``)::

    registry/index.json   {"design": {id: record}, "mesh": ..., "run": ..., "report": ...}
    registry/audit.jsonl  one JSON line per tool call
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from nvh_agent.filelock import FileLock

KINDS = ("design", "mesh", "run", "report", "doe_point")
Kind = Literal["design", "mesh", "run", "report", "doe_point"]
ROOT_ENV_VAR = "NVH_RUNS_ROOT"
BACKEND_ENV_VAR = "NVH_REGISTRY_BACKEND"
LOCK_TIMEOUT_S = 30.0


class ArtifactNotFoundError(KeyError):
    """Raised when an id is not registered; the message lists known ids."""

    def __str__(self) -> str:
        """Plain message (KeyError would quote it)."""
        return str(self.args[0]) if self.args else ""


def default_root() -> Path:
    """Workspace root: ``$NVH_RUNS_ROOT`` or ``<repo>/runs/mcp``."""
    env = os.environ.get(ROOT_ENV_VAR)
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "runs" / "mcp"


def _now() -> str:
    """UTC timestamp, ISO 8601 with seconds."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _check_kind(kind: str) -> None:
    """Raise ValueError for an unknown artifact kind."""
    if kind not in KINDS:
        raise ValueError(f"unknown artifact kind {kind!r}; use one of {list(KINDS)}")


class Registry(ABC):
    """Backend-independent registry interface."""

    @abstractmethod
    def register(self, kind: Kind, artifact_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """Store or update a record (idempotent per id).

        Args:
            kind: ``design``, ``mesh``, ``run``, ``report`` or ``doe_point``.
            artifact_id: Content-hash id.
            record: JSON-serialisable fields; merged over an existing record.

        Returns:
            The stored record, with ``id``, ``kind``, ``created`` and ``updated``.

        """

    @abstractmethod
    def get(self, kind: Kind, artifact_id: str) -> dict[str, Any]:
        """Return a record.

        Raises:
            ArtifactNotFoundError: If the id is unknown (message lists recent ids).

        """

    @abstractmethod
    def list(self, kind: Kind, limit: int | None = None) -> list[dict[str, Any]]:
        """Records of one kind, newest first (at most ``limit``)."""

    @abstractmethod
    def log_call(
        self,
        tool: str,
        arguments: dict[str, Any],
        duration_s: float,
        status: str,
        error: str | None = None,
    ) -> None:
        """Append one tool call to the audit trail."""

    @abstractmethod
    def calls(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Audit entries, oldest first (the last ``limit`` if given)."""

    def exists(self, kind: Kind, artifact_id: str) -> bool:
        """True if the id is registered."""
        try:
            self.get(kind, artifact_id)
        except ArtifactNotFoundError:
            return False
        return True


class JsonRegistry(Registry):
    """Registry stored as one JSON index plus a JSONL audit file.

    Every operation re-reads the index under a file lock, so several server
    processes can share one workspace.
    """

    def __init__(self, root: str | Path) -> None:
        """Use ``<root>/registry/`` for the index and the audit trail."""
        self.root = Path(root)
        self.dir = self.root / "registry"
        self.index_path = self.dir / "index.json"
        self.audit_path = self.dir / "audit.jsonl"
        self._lock_path = self.dir / "index.lock"

    def _read(self) -> dict[str, dict[str, Any]]:
        """Load the index (empty if missing)."""
        if not self.index_path.is_file():
            return {k: {} for k in KINDS}
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        return {k: data.get(k, {}) for k in KINDS}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        """Write the index atomically (temp file + replace)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.index_path)

    def register(self, kind: Kind, artifact_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """See :meth:`Registry.register`."""
        _check_kind(kind)
        with FileLock(self._lock_path, LOCK_TIMEOUT_S):
            data = self._read()
            old = data[kind].get(artifact_id, {})
            now = _now()
            new = {**old, **record, "id": artifact_id, "kind": kind}
            new["created"] = old.get("created", now)
            new["updated"] = now
            data[kind][artifact_id] = new
            self._write(data)
        return new

    def get(self, kind: Kind, artifact_id: str) -> dict[str, Any]:
        """See :meth:`Registry.get`."""
        _check_kind(kind)
        data = self._read()
        if artifact_id not in data[kind]:
            known = sorted(data[kind].values(), key=lambda r: r.get("updated", ""), reverse=True)
            ids = [r["id"] for r in known[:5]]
            hint = f"recent {kind} ids: {ids}" if ids else f"no {kind} registered yet"
            raise ArtifactNotFoundError(f"unknown {kind} id {artifact_id!r}; {hint}")
        return data[kind][artifact_id]

    def list(self, kind: Kind, limit: int | None = None) -> list[dict[str, Any]]:
        """See :meth:`Registry.list`."""
        _check_kind(kind)
        rows = sorted(self._read()[kind].values(), key=lambda r: r.get("updated", ""), reverse=True)
        return rows[:limit] if limit is not None else rows

    def log_call(
        self,
        tool: str,
        arguments: dict[str, Any],
        duration_s: float,
        status: str,
        error: str | None = None,
    ) -> None:
        """See :meth:`Registry.log_call`."""
        entry = {
            "time": _now(),
            "tool": tool,
            "arguments": arguments,
            "duration_s": round(duration_s, 3),
            "status": status,
            "error": error,
            "pid": os.getpid(),
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        with FileLock(self._lock_path, LOCK_TIMEOUT_S):
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")

    def calls(self, limit: int | None = None) -> list[dict[str, Any]]:
        """See :meth:`Registry.calls`."""
        if not self.audit_path.is_file():
            return []
        lines = self.audit_path.read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in lines if line.strip()]
        return rows[-limit:] if limit is not None else rows


def open_registry(root: str | Path | None = None, backend: str | None = None) -> Registry:
    """Open the registry of a workspace.

    Args:
        root: Workspace root (default :func:`default_root`).
        backend: ``"json"`` or ``"duckdb"`` (default ``$NVH_REGISTRY_BACKEND``,
            else ``"json"``).

    Returns:
        The registry.

    Raises:
        ValueError: For an unknown backend.

    """
    name = (backend or os.environ.get(BACKEND_ENV_VAR) or "json").lower()
    if name == "json":
        return JsonRegistry(root or default_root())
    if name == "duckdb":
        from nvh_agent.data.duckdb_registry import DuckDbRegistry

        return DuckDbRegistry(root or default_root())
    raise ValueError(f"unknown registry backend {name!r}; available: ['json', 'duckdb']")
