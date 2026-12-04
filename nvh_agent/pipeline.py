"""Tool-level workflow: CAD -> mesh -> modal solve -> post, with an artifact registry.

This is the layer the MCP servers call. Each public function takes and
returns compact, JSON-serialisable values (ids, scalars, short lists and file
paths, never mode-shape arrays) and raises :class:`NvhToolError` subclasses
whose messages say what to change. Engineering work is delegated to the
step 2-5 library functions.

Workspace layout (root: :func:`nvh_agent.registry.default_root`)::

    designs/<design_id>/  bracket.step, bracket.tags.json, preview.png
    meshes/<mesh_id>/     mesh.inp, mesh.meta.json
    runs/<run_id>/        ccx run folder (see nvh_agent.solver.modal)
    reports/<report_id>/  report.html, img/, summary.json
    locks/solver.lock     one ccx solve at a time across processes
    registry/             index.json, audit.jsonl

Units: mm, kg (reported; t internally), Hz, s.
"""

import hashlib
import inspect
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.cad.params import (
    INTEGER_PARAMS,
    PARAM_RANGES,
    BracketParams,
)
from nvh_agent.filelock import LockTimeoutError, SlotLock
from nvh_agent.registry import ArtifactNotFoundError, Registry, default_root, open_registry

DESIGN_ID_VERSION = "design-v2"  # v2: wall_thickness split into base / web
MESH_ID_VERSION = "mesh-v1"
REPORT_ID_VERSION = "report-v1"
DEFAULT_ELEMENT_SIZE = 3.0  # mm, production size (step 4 convergence)
ELEMENT_SIZE_RANGE = (1.0, 10.0)  # mm
DEFAULT_REFINEMENT = 0.5
N_MODES_RANGE = (1, 30)
DEFAULT_TIMEOUT_S = 300.0
COMPARE_MODES = 6
SOLVER_SLOTS_ENV_VAR = "NVH_SOLVER_SLOTS"
KEEP_FRD_ENV_VAR = "NVH_KEEP_FRD"
_FOLDERS = {"design": "designs", "mesh": "meshes", "run": "runs", "report": "reports"}
_UNITS = {"rib_count": "count", "hole_count": "count", "rib_height_ratio": "-"}
CONSTRAINTS = (
    "base_thickness and web_thickness <= min(base_length, web_height, base_width) / 3",
    "flange_width == 0 (no lip) or web_thickness < flange_width <= base_length",
    "base_width / hole_count >= 2 * hole_diameter (hole pitch)",
    "base_length - 2.5 * hole_diameter - web_thickness > 0 (room between web and holes)",
    "rib_count * rib_thickness <= base_width / 2",
    "fillet_radius <= 0.5 * min(free base length, free web height) (see error text)",
)


class NvhToolError(Exception):
    """Base class: an error the calling agent can act on (message says how)."""


class InvalidInputError(NvhToolError):
    """Arguments are invalid (out of range, unknown key, unknown id, ...)."""


class StageFailedError(NvhToolError):
    """A workflow stage ran but failed (mesh quality, ccx, timeout)."""


@dataclass
class Workspace:
    """Folders and registry of one workspace.

    Attributes:
        root: Workspace root folder.
        registry: Artifact registry.

    """

    root: Path
    registry: Registry

    def dir(self, kind: str, artifact_id: str = "") -> Path:
        """Folder of one artifact (``designs/<id>`` etc.) or of a kind."""
        base = self.root / _FOLDERS[kind]
        return base / artifact_id if artifact_id else base

    @property
    def solver_lock(self) -> Path:
        """Lock file serialising ccx solves (slot 0 of :attr:`solver_slots`)."""
        return self.root / "locks" / "solver.lock"

    @property
    def solver_slots(self) -> int:
        """Concurrent ccx solves allowed: ``$NVH_SOLVER_SLOTS`` (default 1)."""
        return max(1, int(os.environ.get(SOLVER_SLOTS_ENV_VAR, "1")))

    @property
    def keep_frd(self) -> bool:
        """Keep the raw ``.frd`` after parsing: ``$NVH_KEEP_FRD`` (default 1 = keep)."""
        return os.environ.get(KEEP_FRD_ENV_VAR, "1").strip().lower() not in ("0", "false", "no")


def open_workspace(root: str | Path | None = None) -> Workspace:
    """Open (create) a workspace and its registry."""
    ws_root = Path(root) if root else default_root()
    ws_root.mkdir(parents=True, exist_ok=True)
    return Workspace(root=ws_root, registry=open_registry(ws_root))


def _hash_id(prefix: str, key: dict[str, Any]) -> str:
    """``<prefix>-<12 hex>`` of a canonical JSON dump."""
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    return f"{prefix}-{digest[:12]}"


def _r(x: float | None, n: int = 4) -> float | None:
    """Round for compact output (None passes through)."""
    return None if x is None else round(float(x), n)


def _get(ws: Workspace, kind: str, artifact_id: str) -> dict[str, Any]:
    """Registry lookup that raises InvalidInputError with known ids."""
    try:
        return ws.registry.get(kind, artifact_id)  # type: ignore[arg-type]
    except ArtifactNotFoundError as exc:
        raise InvalidInputError(str(exc)) from None


# ---------------------------------------------------------------- CAD


def parameter_schema() -> dict[str, Any]:
    """Describe the bracket parameters: unit, default, range, meaning, constraints."""
    doc = inspect.getdoc(BracketParams) or ""
    descriptions: dict[str, str] = {}
    current = None
    for line in doc.split("Attributes:", 1)[-1].splitlines():
        m = re.match(r"^    (\w+): (.*)$", line)
        if m:
            current = m.group(1)
            descriptions[current] = m.group(2).strip()
        elif current and line.startswith("        "):
            descriptions[current] += " " + line.strip()
    defaults = BracketParams().to_dict()
    params = [
        {
            "name": name,
            "unit": _UNITS.get(name, "mm"),
            "type": "integer" if name in INTEGER_PARAMS else "number",
            "default": defaults[name],
            "min": lo,
            "max": hi,
            "description": descriptions.get(name, ""),
        }
        for name, (lo, hi) in PARAM_RANGES.items()
    ]
    return {
        "parameters": params,
        "constraints": list(CONSTRAINTS),
        "frame": "x along the base flange away from the web, y across the width, z up the web",
        "material": "steel, E = 210000 MPa, nu = 0.3, rho = 7.85e-9 t/mm^3",
    }


def make_params(params: dict[str, Any] | None) -> BracketParams:
    """Merge a partial parameter dict over the defaults and validate it.

    Raises:
        InvalidInputError: Unknown name, wrong type, out of range or infeasible.

    """
    params = dict(params or {})
    if "wall_thickness" in params:
        raise InvalidInputError(
            "wall_thickness was split into base_thickness (base flange) and web_thickness "
            f"(web and lip); for the old meaning set both, e.g. base_thickness="
            f"{params['wall_thickness']} and web_thickness={params['wall_thickness']}"
        )
    unknown = sorted(set(params) - set(PARAM_RANGES))
    if unknown:
        raise InvalidInputError(
            f"unknown parameter(s) {unknown}; valid names: {sorted(PARAM_RANGES)}"
        )
    merged = {**BracketParams().to_dict(), **params}
    try:
        return BracketParams(**merged)
    except ValueError as exc:
        raise InvalidInputError(f"invalid parameters: {exc}") from None


def normalized_params(p: BracketParams) -> dict[str, Any]:
    """Parameters with integers as int and lengths as float (hash-stable)."""
    return {k: int(v) if k in INTEGER_PARAMS else float(v) for k, v in p.to_dict().items()}


def design_id(p: BracketParams) -> str:
    """Content hash of a design: ``design-<12 hex>``."""
    return _hash_id("design", {"version": DESIGN_ID_VERSION, "params": normalized_params(p)})


def build_design(
    params: dict[str, Any] | None, name: str | None = None, ws: Workspace | None = None
) -> dict[str, Any]:
    """Build (or reuse) a bracket design: STEP, hole tags, mass, preview PNG.

    Args:
        params: Any subset of the parameters; missing ones take defaults.
        name: Optional human-readable name (stored; not part of the id).
        ws: Workspace (default: :func:`open_workspace`).

    Returns:
        design_id, name, params, mass_kg, volume_mm3, cog_mm, preview_png,
        step_path, cached, time_s.

    """
    p = make_params(params)  # validate before the (slow) FreeCAD import
    from nvh_agent.cad.bracket import (
        build_bracket,
        compute_mass_properties,
        export_step,
        find_bolt_hole_faces,
        write_face_tags,
    )
    from nvh_agent.cad.preview import render_preview
    from nvh_agent.units import STEEL

    ws = ws or open_workspace()
    t0 = time.perf_counter()
    did = design_id(p)
    d = ws.dir("design", did)
    if ws.registry.exists("design", did):
        rec = ws.registry.get("design", did)
        if Path(rec["step_path"]).is_file() and Path(rec["tags_path"]).is_file():
            if name and not rec.get("name"):
                rec = ws.registry.register("design", did, {"name": name})
            return _design_out(rec, cached=True, time_s=time.perf_counter() - t0)
    shape = build_bracket(p)
    step = export_step(shape, d / "bracket.step")
    holes = find_bolt_hole_faces(shape, p)
    tags = write_face_tags(holes, p, step, volume=shape.Volume)
    preview = render_preview(shape, d / "preview.png", title=name or did)
    mp = compute_mass_properties(shape, STEEL.density)
    rec = ws.registry.register(
        "design",
        did,
        {
            "name": name,
            "params": normalized_params(p),
            "volume_mm3": mp.volume,
            "mass_kg": mp.mass * 1000.0,
            "cog_mm": list(mp.center_of_gravity),
            "n_bolt_hole_faces": len(holes),
            "step_path": str(step),
            "tags_path": str(tags),
            "preview_png": str(preview),
            "build_time_s": time.perf_counter() - t0,
        },
    )
    return _design_out(rec, cached=False, time_s=time.perf_counter() - t0)


def _design_out(rec: dict[str, Any], cached: bool, time_s: float) -> dict[str, Any]:
    """Compact design result."""
    return {
        "design_id": rec["id"],
        "name": rec.get("name"),
        "params": rec["params"],
        "mass_kg": _r(rec["mass_kg"], 5),
        "volume_mm3": _r(rec["volume_mm3"], 1),
        "cog_mm": [_r(c, 2) for c in rec["cog_mm"]],
        "preview_png": rec["preview_png"],
        "step_path": rec["step_path"],
        "cached": cached,
        "time_s": _r(time_s, 2),
    }


def list_designs(limit: int = 50, ws: Workspace | None = None) -> list[dict[str, Any]]:
    """Registered designs, newest first: id, name, mass, changed parameters."""
    ws = ws or open_workspace()
    defaults = normalized_params(BracketParams())
    return [
        {
            "design_id": r["id"],
            "name": r.get("name"),
            "mass_kg": _r(r["mass_kg"], 5),
            "changed_from_default": {k: v for k, v in r["params"].items() if defaults.get(k) != v},
            "updated": r.get("updated"),
        }
        for r in ws.registry.list("design", limit)
    ]


# ---------------------------------------------------------------- mesh


def mesh_id(did: str, element_size: float, refinement: float = DEFAULT_REFINEMENT) -> str:
    """Content hash of a mesh: ``mesh-<12 hex>``."""
    key = {
        "version": MESH_ID_VERSION,
        "design_id": did,
        "element_size_mm": float(element_size),
        "refinement": refinement,
        "element_type": "C3D10",
    }
    return _hash_id("mesh", key)


def _check_range(name: str, value: float, lo: float, hi: float, unit: str = "") -> None:
    """InvalidInputError if value is outside [lo, hi]."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not lo <= value <= hi:
        raise InvalidInputError(f"{name}={value!r} out of range [{lo}, {hi}]{unit}")


def mesh_design(
    design_id_: str, element_size_mm: float = DEFAULT_ELEMENT_SIZE, ws: Workspace | None = None
) -> dict[str, Any]:
    """Mesh a registered design with C3D10 tets and check quality.

    Args:
        design_id_: Id from :func:`build_design`.
        element_size_mm: Global element size in mm, in ELEMENT_SIZE_RANGE.
        ws: Workspace.

    Returns:
        mesh_id, passed, counts, quality summary, problems and suggestion
        (if failed), deck path, cached, time_s.

    """
    from nvh_agent.mesh.ccx_deck import write_ccx_deck
    from nvh_agent.mesh.mesher import HoleMatchError, mesh_step
    from nvh_agent.mesh.quality import MeshQualityError

    ws = ws or open_workspace()
    _check_range("element_size_mm", element_size_mm, *ELEMENT_SIZE_RANGE, " mm")
    t0 = time.perf_counter()
    design = _get(ws, "design", design_id_)
    mid = mesh_id(design_id_, element_size_mm)
    if ws.registry.exists("mesh", mid):
        rec = ws.registry.get("mesh", mid)
        if not rec["passed"] or Path(rec["deck_path"]).is_file():
            return _mesh_out(rec, cached=True, time_s=time.perf_counter() - t0)
    record: dict[str, Any] = {
        "design_id": design_id_,
        "element_size_mm": float(element_size_mm),
        "refinement": DEFAULT_REFINEMENT,
        "element_type": "C3D10",
    }
    try:
        mesh = mesh_step(
            design["step_path"], design["tags_path"], element_size_mm, refinement=DEFAULT_REFINEMENT
        )
    except MeshQualityError as exc:
        record.update(
            passed=False,
            problems=exc.problems,
            suggestion=exc.suggestion,
            quality=_quality(exc.report),
            n_elements=exc.report.n_elements,
            n_nodes=exc.report.n_nodes,
            deck_path=None,
        )
    except HoleMatchError as exc:
        raise StageFailedError(
            f"mesh of {design_id_} failed: bolt holes not found in the mesh ({exc}); "
            f"try a smaller element_size_mm or a larger hole_diameter"
        ) from None
    else:
        deck = write_ccx_deck(mesh, ws.dir("mesh", mid) / "mesh.inp")
        record.update(
            passed=True,
            problems=[],
            suggestion=None,
            quality=_quality(mesh.quality),
            n_elements=len(mesh.element_ids),
            n_nodes=len(mesh.node_ids),
            n_fixed_nodes=len(mesh.fixed_node_ids),
            deck_path=str(deck),
        )
    record["mesh_time_s"] = time.perf_counter() - t0
    rec = ws.registry.register("mesh", mid, record)
    return _mesh_out(rec, cached=False, time_s=time.perf_counter() - t0)


def _quality(report: Any) -> dict[str, Any]:  # noqa: ANN401 - QualityReport
    """Compact quality summary."""
    return {
        "min_scaled_jacobian": _r(report.min_scaled_jacobian, 3),
        "mean_scaled_jacobian": _r(report.mean_scaled_jacobian, 3),
        "min_gamma": _r(report.min_gamma, 3),
        "max_edge_ratio": _r(report.max_edge_ratio, 2),
        "pct_poor": _r(max(report.pct_poor_scaled_jacobian, report.pct_poor_gamma), 3),
        "mesh_volume_mm3": _r(report.mesh_volume, 1),
    }


def _mesh_out(rec: dict[str, Any], cached: bool, time_s: float) -> dict[str, Any]:
    """Compact mesh result."""
    out = {
        "mesh_id": rec["id"],
        "design_id": rec["design_id"],
        "passed": rec["passed"],
        "element_size_mm": rec["element_size_mm"],
        "element_type": rec["element_type"],
        "n_elements": rec["n_elements"],
        "n_nodes": rec["n_nodes"],
        "quality": rec["quality"],
        "deck_path": rec["deck_path"],
        "cached": cached,
        "time_s": _r(time_s, 2),
    }
    if not rec["passed"]:
        out["problems"] = rec["problems"]
        out["suggestion"] = rec["suggestion"]
    return out


# ---------------------------------------------------------------- solver


def run_modal(
    mesh_id_: str,
    n_modes: int = 10,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    ws: Workspace | None = None,
) -> dict[str, Any]:
    """Solve (or reuse) the modal analysis of a mesh and label the modes.

    Only one ccx solve runs at a time per workspace (file lock); a second call
    waits and reports ``lock_wait_s``. Cached runs skip the lock.

    Args:
        mesh_id_: Id from :func:`mesh_design` (must have passed quality).
        n_modes: Number of modes, in N_MODES_RANGE.
        timeout_s: Limit for the ccx run and for waiting on the lock, in s.
        ws: Workspace.

    Returns:
        run_id, frequencies_hz, mode_labels, mass_kg, wall_time_s, threads,
        cached, lock_wait_s, run_dir, log_path.

    """
    from nvh_agent.post.mac import run_sensor_shapes
    from nvh_agent.post.modes import label_run
    from nvh_agent.solver.modal import cached_run
    from nvh_agent.solver.modal import run_modal as _run_modal

    ws = ws or open_workspace()
    _check_range("n_modes", n_modes, *N_MODES_RANGE)
    if isinstance(n_modes, float) and not n_modes.is_integer():
        raise InvalidInputError(f"n_modes={n_modes!r} must be an integer")
    n_modes = int(n_modes)
    _check_range("timeout_s", timeout_s, 1.0, 86400.0, " s")
    mesh = _get(ws, "mesh", mesh_id_)
    if not mesh["passed"]:
        raise InvalidInputError(
            f"mesh {mesh_id_} failed quality ({'; '.join(mesh['problems'])}); "
            f"suggestion: {mesh['suggestion']}"
        )
    deck = Path(mesh["deck_path"])
    runs_root = ws.dir("run")
    wait = 0.0
    result = cached_run(deck, n_modes, runs_root)
    cached = result is not None
    if result is None:
        try:
            with SlotLock(ws.solver_lock, ws.solver_slots, timeout_s) as lock:
                wait = lock.wait_s
                result = _run_modal(
                    deck,
                    n_modes,
                    timeout=timeout_s,
                    runs_root=runs_root,
                    check=False,
                    keep_frd=ws.keep_frd,
                )
                cached = result.cached
        except LockTimeoutError:
            raise StageFailedError(
                f"solver busy: another ccx run held the lock for more than timeout_s="
                f"{timeout_s} s; retry later or raise timeout_s"
            ) from None
        except subprocess.TimeoutExpired:
            _register_failed_run(
                ws, mesh_id_, mesh, deck, n_modes, "timeout", f"ccx > {timeout_s} s"
            )
            raise StageFailedError(
                f"ccx exceeded timeout_s={timeout_s} s on {mesh_id_} ({mesh['n_nodes']} nodes, "
                f"{n_modes} modes) and was stopped; raise timeout_s, use fewer modes or a "
                f"larger element_size_mm (run folder: {runs_root})"
            ) from None
    if not result.ok:
        _register_failed_run(
            ws, mesh_id_, mesh, deck, n_modes, "ccx", "; ".join(result.problems), result.run_id
        )
        raise StageFailedError(
            f"ccx failed on {mesh_id_}: {'; '.join(result.problems)}; see log at {result.log_path}"
        )
    t_post = time.perf_counter()
    if not result.mode_labels:
        label_run(result)
    run_sensor_shapes(result.run_dir)  # cached in the run folder for compare_runs
    post_s = time.perf_counter() - t_post
    record = {
        "status": "ok",
        "failure_stage": None,
        "failure_reason": None,
        "mesh_id": mesh_id_,
        "design_id": mesh["design_id"],
        "n_modes": n_modes,
        "n_nodes": mesh["n_nodes"],
        "element_size_mm": mesh["element_size_mm"],
        "frequencies_hz": [float(f) for f in result.frequencies],
        "mode_labels": [lab["label"] for lab in result.mode_labels],
        "eff_mass_pct": [[float(v) for v in lab["eff_mass_pct"]] for lab in result.mode_labels],
        "flexing_member": [lab["flexing_member"] for lab in result.mode_labels],
        "mass_kg": 1000.0 * result.mass_ccx_t if result.mass_ccx_t else None,
        "wall_time_s": result.wall_time_s,
        "threads": result.threads,
        "run_dir": str(result.run_dir),
        "log_path": str(result.log_path),
    }
    if not cached:
        record["post_time_s"] = post_s  # label + sensor shapes; keep the first measurement
    rec = ws.registry.register("run", result.run_id, record)
    return _run_out(rec, cached=cached, lock_wait_s=wait)


def _register_failed_run(
    ws: Workspace,
    mesh_id_: str,
    mesh: dict[str, Any],
    deck: Path,
    n_modes: int,
    stage: str,
    reason: str,
    run_id: str | None = None,
) -> None:
    """Record a failed solve in the registry (status, stage ``ccx`` / ``timeout``, reason)."""
    from nvh_agent.solver.modal import compute_run_id, load_deck_meta

    if run_id is None:
        try:
            run_id = compute_run_id(load_deck_meta(deck), n_modes)
        except FileNotFoundError:
            return
    ws.registry.register(
        "run",
        run_id,
        {
            "status": "failed",
            "failure_stage": stage,
            "failure_reason": reason[:2000],
            "mesh_id": mesh_id_,
            "design_id": mesh["design_id"],
            "n_modes": n_modes,
            "n_nodes": mesh.get("n_nodes"),
            "element_size_mm": mesh.get("element_size_mm"),
        },
    )


def _run_out(rec: dict[str, Any], cached: bool, lock_wait_s: float = 0.0) -> dict[str, Any]:
    """Compact run result."""
    return {
        "run_id": rec["id"],
        "mesh_id": rec["mesh_id"],
        "design_id": rec["design_id"],
        "frequencies_hz": [_r(f, 2) for f in rec["frequencies_hz"]],
        "mode_labels": rec["mode_labels"],
        "mass_kg": _r(rec["mass_kg"], 5),
        "wall_time_s": _r(rec["wall_time_s"], 2),
        "threads": rec["threads"],
        "cached": cached,
        "lock_wait_s": _r(lock_wait_s, 2),
        "run_dir": rec["run_dir"],
        "log_path": rec["log_path"],
    }


def estimate_cost(mesh_id_: str, n_modes: int = 10, ws: Workspace | None = None) -> dict[str, Any]:
    """Expected ccx wall time of a mesh from past runs in the registry.

    Model: power law t = a * n_nodes^b fitted (log-log least squares) to past
    ok runs; with one past run, t scales linearly with n_nodes. A run that is
    already cached costs ~0 s.

    Returns:
        mesh_id, n_nodes, cached, expected_wall_time_s (None without data),
        basis (runs used, node range, model).

    """
    from nvh_agent.solver.modal import cached_run

    ws = ws or open_workspace()
    mesh = _get(ws, "mesh", mesh_id_)
    out: dict[str, Any] = {"mesh_id": mesh_id_, "n_nodes": mesh["n_nodes"], "n_modes": n_modes}
    if mesh["passed"] and cached_run(mesh["deck_path"], n_modes, ws.dir("run")) is not None:
        return {
            **out,
            "cached": True,
            "expected_wall_time_s": 0.0,
            "basis": {"model": "cached run, no solve needed"},
        }
    past = [r for r in ws.registry.list("run") if r.get("wall_time_s") and r.get("n_nodes")]
    nodes = np.array([r["n_nodes"] for r in past], dtype=float)
    times = np.array([r["wall_time_s"] for r in past], dtype=float)
    basis: dict[str, Any] = {"n_runs": len(past)}
    if len(past) == 0:
        est = None
        basis["model"] = "no past runs in the registry; solve once to calibrate"
    elif len(np.unique(nodes)) == 1:
        est = float(np.median(times) * mesh["n_nodes"] / nodes[0])
        basis["model"] = "linear in n_nodes from one mesh size"
    else:
        b, log_a = np.polyfit(np.log(nodes), np.log(times), 1)
        est = float(np.exp(log_a) * mesh["n_nodes"] ** b)
        basis["model"] = f"t = {np.exp(log_a):.3g} * n_nodes^{b:.2f}"
    if len(past):
        basis["nodes_range"] = [int(nodes.min()), int(nodes.max())]
        basis["wall_time_range_s"] = [_r(times.min(), 2), _r(times.max(), 2)]
    if not mesh["passed"]:
        basis["warning"] = "mesh failed quality; run_modal will refuse it"
    return {**out, "cached": False, "expected_wall_time_s": _r(est, 1), "basis": basis}


# ---------------------------------------------------------------- post


def _load(ws: Workspace, run_id: str) -> Any:  # noqa: ANN401 - RunResult
    """Registered run as RunResult (labels included)."""
    from nvh_agent.post.run_data import load_run

    rec = _get(ws, "run", run_id)
    return load_run(rec["run_dir"])


def evaluate_targets(
    run_id: str,
    targets: dict[str, Any],
    baseline_run_id: str | None = None,
    ws: Workspace | None = None,
) -> dict[str, Any]:
    """Evaluate NVH targets on a run (see nvh_agent.post.targets for keys)."""
    from nvh_agent.post.targets import evaluate_targets as _evaluate
    from nvh_agent.post.targets import validate_targets

    ws = ws or open_workspace()
    try:
        validate_targets(targets)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None
    run = _load(ws, run_id)
    base = _load(ws, baseline_run_id) if baseline_run_id else None
    ev = _evaluate(run, targets, baseline=base)
    return _evaluation_out(ev.to_dict())


def _evaluation_out(ev: dict[str, Any]) -> dict[str, Any]:
    """Compact target evaluation."""
    return {
        "run_id": ev["run_id"],
        "baseline_run_id": ev["baseline_run_id"],
        "passed": ev["passed"],
        "criteria": [
            {
                "name": c["name"],
                "description": c["description"],
                "status": c["status"],
                "value": _r(c["value"]),
                "limit": c["limit"],
                "unit": c["unit"],
                "margin": _r(c["margin"]),
                "margin_pct": _r(c["margin_pct"], 2),
                "message": c["message"],
            }
            for c in ev["criteria"]
        ],
    }


def compare_runs(
    baseline_run_id: str,
    run_id: str,
    n_modes: int = COMPARE_MODES,
    ws: Workspace | None = None,
) -> dict[str, Any]:
    """MAC tracking of a run against a baseline on the virtual sensor grid.

    Returns:
        mac (rounded matrix), pairs (baseline mode -> run mode, MAC,
        frequency shift %), switched / unmatched pairs, mass and parameter
        deltas.

    """
    from nvh_agent.post.mac import mac_matrix, run_sensor_shapes, track_modes

    ws = ws or open_workspace()
    _check_range("n_modes", n_modes, 1, N_MODES_RANGE[1])
    runs = [_load(ws, rid) for rid in (baseline_run_id, run_id)]
    n = min(int(n_modes), *(len(r.frequencies) for r in runs))
    try:
        sampled = [run_sensor_shapes(r.run_dir)[:n] for r in runs]
    except ValueError as exc:
        raise StageFailedError(str(exc)) from None
    mac = mac_matrix(*sampled)
    base, var = runs
    pairs = track_modes(mac, base.frequencies[:n], var.frequencies[:n])
    label = [[lab["label"] for lab in r.mode_labels] for r in runs]
    rows = [
        {
            "baseline_mode": p.baseline_mode,
            "mode": p.variant_mode,
            "baseline_label": label[0][p.baseline_mode - 1] if label[0] else None,
            "label": label[1][p.variant_mode - 1] if label[1] else None,
            "mac": _r(p.mac, 3),
            "baseline_hz": _r(p.baseline_hz, 2),
            "hz": _r(p.variant_hz, 2),
            "shift_pct": _r(p.shift_pct, 2),
            "good": p.good,
            "switched": p.switched,
        }
        for p in pairs
    ]
    m0, m1 = (r.mass_ccx_t for r in runs)
    d0, d1 = base.meta.get("design", {}), var.meta.get("design", {})
    return {
        "baseline_run_id": baseline_run_id,
        "run_id": run_id,
        "n_modes": n,
        "pairs": rows,
        "switched_modes": [(r["baseline_mode"], r["mode"]) for r in rows if r["switched"]],
        "unmatched_baseline_modes": [r["baseline_mode"] for r in rows if not r["good"]],
        "mac": np.round(mac, 3).tolist(),
        "mass_kg": {
            "baseline": _r(1000 * m0, 5),
            "run": _r(1000 * m1, 5),
            "delta_pct": _r(100 * (m1 - m0) / m0, 2),
        },
        "changed_params": {k: [d0.get(k), d1.get(k)] for k in d1 if d0.get(k) != d1.get(k)},
        "method": "MAC on 96 virtual sensors (base + web mid-surfaces), Hungarian pairing, "
        "good match MAC >= 0.7",
    }


def _safe(name: str) -> str:
    """File-name-safe label."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "design"


def generate_report(
    run_ids: list[str],
    targets: dict[str, Any] | None = None,
    n_modes: int = COMPARE_MODES,
    animate: bool = False,
    ws: Workspace | None = None,
) -> dict[str, Any]:
    """Self-contained HTML report(s): each run vs the first (baseline).

    Args:
        run_ids: Baseline first; one report per further run (a single id
            gives a report of the run against itself).
        targets: Targets evaluated on each variant (default none).
        n_modes: Modes shown / tracked.
        animate: Also embed a mode-1 GIF (adds a few s).
        ws: Workspace.

    Returns:
        reports: list of report_id, path, run ids, passed.

    """
    from nvh_agent.post.report import make_report
    from nvh_agent.post.targets import validate_targets

    ws = ws or open_workspace()
    if not run_ids:
        raise InvalidInputError("run_ids is empty; give the baseline run id first")
    targets = dict(targets or {})
    try:
        validate_targets(targets)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None
    recs = [_get(ws, "run", rid) for rid in run_ids]
    names = []
    for rec in recs:
        design = (
            ws.registry.get("design", rec["design_id"])
            if ws.registry.exists("design", rec["design_id"])
            else {}
        )
        names.append(_safe(design.get("name") or rec["design_id"]))
    base = recs[0]
    out = []
    for rec, name in list(zip(recs, names, strict=True))[1:] or [(base, names[0])]:
        rid = _hash_id(
            "report",
            {
                "version": REPORT_ID_VERSION,
                "baseline": base["id"],
                "run": rec["id"],
                "targets": targets,
                "n_modes": n_modes,
                "animate": animate,
            },
        )
        out_dir = ws.dir("report", rid)
        pair_names = (names[0], name if name != names[0] else f"{name}_b")
        summary = make_report(
            base["run_dir"],
            rec["run_dir"],
            pair_names,
            targets,
            out_dir,
            n_modes=n_modes,
            gif_mode=1 if animate else None,
        )
        passed = summary["evaluation"]["passed"] if targets else None
        ws.registry.register(
            "report",
            rid,
            {
                "baseline_run_id": base["id"],
                "run_id": rec["id"],
                "targets": targets,
                "path": summary["files"]["html"],
                "passed": passed,
            },
        )
        out.append(
            {
                "report_id": rid,
                "path": str(Path(summary["files"]["html"]).resolve()),
                "baseline_run_id": base["id"],
                "run_id": rec["id"],
                "passed": passed,
            }
        )
    return {"reports": out}


# ---------------------------------------------------------------- one call


def evaluate_design(
    params: dict[str, Any] | None,
    targets: dict[str, Any] | None = None,
    baseline_run_id: str | None = None,
    name: str | None = None,
    element_size_mm: float = DEFAULT_ELEMENT_SIZE,
    n_modes: int = 10,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    ws: Workspace | None = None,
) -> dict[str, Any]:
    """CAD -> mesh -> modal solve -> labels -> targets (and MAC vs baseline).

    Inputs are validated before anything expensive runs. Every stage reuses
    cached artifacts with the same content hash.

    Returns:
        ids, mass, frequencies, labels, target evaluation, comparison with the
        baseline (if given), per-stage times and cache flags.

    Raises:
        InvalidInputError: Bad parameters, targets or ids.
        StageFailedError: Mesh quality failure (with suggestion) or ccx failure.

    """
    from nvh_agent.post.targets import validate_targets

    ws = ws or open_workspace()
    t_start = time.perf_counter()
    make_params(params)
    targets = dict(targets or {})
    try:
        validate_targets(targets)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None
    if baseline_run_id:
        _get(ws, "run", baseline_run_id)
    _check_range("element_size_mm", element_size_mm, *ELEMENT_SIZE_RANGE, " mm")
    times: dict[str, float | None] = {}
    t = time.perf_counter()
    design = build_design(params, name=name, ws=ws)
    times["cad"] = _r(time.perf_counter() - t, 2)
    t = time.perf_counter()
    mesh = mesh_design(design["design_id"], element_size_mm, ws=ws)
    times["mesh"] = _r(time.perf_counter() - t, 2)
    if not mesh["passed"]:
        raise StageFailedError(
            f"mesh quality failed for {design['design_id']} at element_size_mm="
            f"{element_size_mm}: {'; '.join(mesh['problems'])}. Suggestion: {mesh['suggestion']}"
        )
    t = time.perf_counter()
    run = run_modal(mesh["mesh_id"], n_modes, timeout_s, ws=ws)
    times["solve"] = _r(time.perf_counter() - t, 2)
    t = time.perf_counter()
    evaluation = (
        evaluate_targets(run["run_id"], targets, baseline_run_id, ws=ws) if targets else None
    )
    comparison = None
    if baseline_run_id:
        cmp = compare_runs(baseline_run_id, run["run_id"], ws=ws)
        comparison = {
            k: cmp[k]
            for k in (
                "pairs",
                "switched_modes",
                "unmatched_baseline_modes",
                "mass_kg",
                "changed_params",
            )
        }
    times["post"] = _r(time.perf_counter() - t, 2)
    times["total"] = _r(time.perf_counter() - t_start, 2)
    return {
        "design_id": design["design_id"],
        "mesh_id": mesh["mesh_id"],
        "run_id": run["run_id"],
        "name": design["name"],
        "passed": evaluation["passed"] if evaluation else None,
        "mass_kg": design["mass_kg"],
        "frequencies_hz": run["frequencies_hz"],
        "mode_labels": run["mode_labels"],
        "evaluation": evaluation,
        "comparison": comparison,
        "mesh": {
            "n_nodes": mesh["n_nodes"],
            "n_elements": mesh["n_elements"],
            "element_size_mm": mesh["element_size_mm"],
        },
        "solver": {
            "wall_time_s": run["wall_time_s"],
            "threads": run["threads"],
            "lock_wait_s": run["lock_wait_s"],
        },
        "cached": {"design": design["cached"], "mesh": mesh["cached"], "run": run["cached"]},
        "time_s": times,
        "preview_png": design["preview_png"],
        "run_dir": run["run_dir"],
    }
