"""Registry persistence, idempotency, audit trail and the cross-process file lock."""

import threading
import time

import pytest

from nvh_agent.filelock import FileLock, LockTimeoutError
from nvh_agent.registry import (
    ArtifactNotFoundError,
    JsonRegistry,
    default_root,
    open_registry,
)


def test_register_persists_across_instances(tmp_path) -> None:
    JsonRegistry(tmp_path).register("design", "design-abc", {"mass_kg": 0.42})
    again = JsonRegistry(tmp_path)
    rec = again.get("design", "design-abc")
    assert rec["mass_kg"] == 0.42 and rec["id"] == "design-abc" and rec["kind"] == "design"
    assert (tmp_path / "registry" / "index.json").is_file()


def test_register_is_idempotent_and_merges(tmp_path) -> None:
    reg = JsonRegistry(tmp_path)
    first = reg.register("run", "modal-1", {"a": 1})
    second = reg.register("run", "modal-1", {"b": 2})
    assert len(reg.list("run")) == 1
    assert second["a"] == 1 and second["b"] == 2
    assert second["created"] == first["created"]
    reg.register("run", "modal-1", {"a": 1})
    assert len(reg.list("run")) == 1


def test_unknown_id_message_lists_recent_ids(tmp_path) -> None:
    reg = JsonRegistry(tmp_path)
    with pytest.raises(ArtifactNotFoundError, match="no mesh registered yet"):
        reg.get("mesh", "mesh-x")
    reg.register("mesh", "mesh-a", {})
    with pytest.raises(ArtifactNotFoundError) as exc:
        reg.get("mesh", "mesh-x")
    assert "unknown mesh id 'mesh-x'" in str(exc.value) and "mesh-a" in str(exc.value)
    assert reg.exists("mesh", "mesh-a") and not reg.exists("mesh", "mesh-x")


def test_list_newest_first_with_limit(tmp_path) -> None:
    reg = JsonRegistry(tmp_path)
    for i in range(3):
        reg.register("report", f"report-{i}", {"i": i})
        time.sleep(1.05)  # timestamps have 1 s resolution
    assert [r["i"] for r in reg.list("report")] == [2, 1, 0]
    assert len(reg.list("report", limit=2)) == 2


def test_kinds_are_checked(tmp_path) -> None:
    with pytest.raises(ValueError, match="unknown artifact kind"):
        JsonRegistry(tmp_path).register("widget", "x", {})


def test_audit_trail_records_calls(tmp_path) -> None:
    reg = JsonRegistry(tmp_path)
    reg.log_call("build_design", {"params": {"rib_count": 4}}, 1.23456, "ok")
    reg.log_call("run_modal", {"mesh_id": "m"}, 0.5, "error", "ccx failed")
    calls = JsonRegistry(tmp_path).calls()
    assert [c["tool"] for c in calls] == ["build_design", "run_modal"]
    assert calls[0]["duration_s"] == 1.235 and calls[0]["arguments"]["params"]["rib_count"] == 4
    assert calls[1]["status"] == "error" and calls[1]["error"] == "ccx failed"
    assert reg.calls(limit=1)[0]["tool"] == "run_modal"


def test_open_registry_backend_and_root(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    assert default_root() == tmp_path
    reg = open_registry()
    assert isinstance(reg, JsonRegistry) and reg.root == tmp_path
    with pytest.raises(ValueError, match="unknown registry backend"):
        open_registry(tmp_path, backend="duckdb")


def test_concurrent_registration_from_threads_loses_nothing(tmp_path) -> None:
    reg = JsonRegistry(tmp_path)
    threads = [
        threading.Thread(target=reg.register, args=("design", f"design-{i}", {"i": i}))
        for i in range(12)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(JsonRegistry(tmp_path).list("design")) == 12


def test_file_lock_second_holder_waits_and_reports(tmp_path) -> None:
    path = tmp_path / "locks" / "solver.lock"
    first = FileLock(path)
    first.acquire()
    threading.Timer(0.6, first.release).start()
    with FileLock(path, timeout_s=10) as second:
        assert second.wait_s >= 0.4


def test_file_lock_timeout(tmp_path) -> None:
    path = tmp_path / "solver.lock"
    with FileLock(path):
        with pytest.raises(LockTimeoutError, match="still held"):
            FileLock(path, timeout_s=0.3).acquire()
    with FileLock(path, timeout_s=1) as lock:  # released again
        assert lock.wait_s < 0.5
