"""Registry persistence, idempotency, audit trail and the cross-process file lock.

The registry tests run against both backends (JSON index and DuckDB).
"""

import threading
import time

import pytest

from nvh_agent.filelock import FileLock, LockTimeoutError, SlotLock
from nvh_agent.registry import (
    ArtifactNotFoundError,
    JsonRegistry,
    default_root,
    open_registry,
)

BACKENDS = ["json", "duckdb"]


@pytest.fixture(params=BACKENDS)
def make(request):
    """Factory: registry of the parametrised backend for a workspace root."""
    return lambda root: open_registry(root, backend=request.param)


def test_register_persists_across_instances(make, tmp_path) -> None:
    make(tmp_path).register("design", "design-abc", {"mass_kg": 0.42})
    again = make(tmp_path)
    rec = again.get("design", "design-abc")
    assert rec["mass_kg"] == 0.42 and rec["id"] == "design-abc" and rec["kind"] == "design"
    stored = {"json": tmp_path / "registry" / "index.json", "duckdb": tmp_path / "nvh.duckdb"}
    assert stored[type(again).__name__.removesuffix("Registry").lower()].is_file()


def test_register_is_idempotent_and_merges(make, tmp_path) -> None:
    reg = make(tmp_path)
    first = reg.register("run", "modal-1", {"a": 1})
    second = reg.register("run", "modal-1", {"b": 2})
    assert len(reg.list("run")) == 1
    assert second["a"] == 1 and second["b"] == 2
    assert second["created"] == first["created"]
    reg.register("run", "modal-1", {"a": 1})
    assert len(reg.list("run")) == 1


def test_unknown_id_message_lists_recent_ids(make, tmp_path) -> None:
    reg = make(tmp_path)
    with pytest.raises(ArtifactNotFoundError, match="no mesh registered yet"):
        reg.get("mesh", "mesh-x")
    reg.register("mesh", "mesh-a", {})
    with pytest.raises(ArtifactNotFoundError) as exc:
        reg.get("mesh", "mesh-x")
    assert "unknown mesh id 'mesh-x'" in str(exc.value) and "mesh-a" in str(exc.value)
    assert reg.exists("mesh", "mesh-a") and not reg.exists("mesh", "mesh-x")


def test_list_newest_first_with_limit(make, tmp_path) -> None:
    reg = make(tmp_path)
    for i in range(3):
        reg.register("report", f"report-{i}", {"i": i})
        time.sleep(1.05)  # timestamps have 1 s resolution
    assert [r["i"] for r in reg.list("report")] == [2, 1, 0]
    assert len(reg.list("report", limit=2)) == 2


def test_kinds_are_checked(make, tmp_path) -> None:
    with pytest.raises(ValueError, match="unknown artifact kind"):
        make(tmp_path).register("widget", "x", {})


def test_audit_trail_records_calls(make, tmp_path) -> None:
    reg = make(tmp_path)
    reg.log_call("build_design", {"params": {"rib_count": 4}}, 1.23456, "ok")
    reg.log_call("run_modal", {"mesh_id": "m"}, 0.5, "error", "ccx failed")
    calls = make(tmp_path).calls()
    assert [c["tool"] for c in calls] == ["build_design", "run_modal"]
    assert calls[0]["duration_s"] == 1.235 and calls[0]["arguments"]["params"]["rib_count"] == 4
    assert calls[1]["status"] == "error" and calls[1]["error"] == "ccx failed"
    assert reg.calls(limit=1)[0]["tool"] == "run_modal"


def test_open_registry_backend_and_root(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NVH_RUNS_ROOT", str(tmp_path))
    assert default_root() == tmp_path
    reg = open_registry()
    assert isinstance(reg, JsonRegistry) and reg.root == tmp_path
    monkeypatch.setenv("NVH_REGISTRY_BACKEND", "duckdb")
    assert type(open_registry()).__name__ == "DuckDbRegistry"
    with pytest.raises(ValueError, match="unknown registry backend 'sqlite'"):
        open_registry(tmp_path, backend="sqlite")


def test_concurrent_registration_from_threads_loses_nothing(make, tmp_path) -> None:
    reg = make(tmp_path)
    threads = [
        threading.Thread(target=reg.register, args=("design", f"design-{i}", {"i": i}))
        for i in range(12)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(make(tmp_path).list("design")) == 12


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


def test_slot_lock_allows_n_holders(tmp_path) -> None:
    path = tmp_path / "locks" / "solver.lock"
    with SlotLock(path, slots=2) as a, SlotLock(path, slots=2) as b:
        assert {a.slot, b.slot} == {0, 1}
        with pytest.raises(LockTimeoutError, match="all 2 lock slot"):
            SlotLock(path, slots=2, timeout_s=0.3).acquire()
        with pytest.raises(LockTimeoutError):
            FileLock(path, timeout_s=0.2).acquire()  # slot 0 is the plain solver lock
    with SlotLock(path, slots=1, timeout_s=1) as c:
        assert c.slot == 0 and c.wait_s < 0.5
    with pytest.raises(ValueError, match="slots=0"):
        SlotLock(path, slots=0)
