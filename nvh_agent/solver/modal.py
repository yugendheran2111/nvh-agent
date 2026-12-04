"""CalculiX modal (``*FREQUENCY``) analysis: deck step, run, cache, results.

A modal run takes a mesh deck written by :func:`nvh_agent.mesh.ccx_deck.write_ccx_deck`
(plus its ``.meta.json``), fixes all DOFs of the deck's fixed node set and
extracts the lowest ``n_modes`` modes. Units mm, t, s, N, MPa, so ccx
reports frequencies directly in Hz and masses in t.

Each run lives in ``<runs_root>/<run_id>/`` with ``run_id`` a hash of the
design parameters, mesh settings, material and ``n_modes``. A run counts as
successful only if ccx exits cleanly, the ``.dat`` / ``.frd`` / ``.sta`` files
exist and parse, the modes are sane (positive, ascending, complete) and the
mass ccx integrates matches the CAD mass within ``MASS_TOLERANCE``.
"""

import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.mesh.ccx_deck import meta_path
from nvh_agent.solver.ccx import run_ccx
from nvh_agent.solver.results import (
    ResultParseError,
    modal_sanity_problems,
    parse_dat_modal,
    parse_frd_modes,
)

MASS_TOLERANCE = 0.005  # relative, ccx mass vs CAD mass
RUN_ID_VERSION = "modal-v1"  # bump when the step definition changes
MESH_DECK_NAME = "mesh.inp"
MODAL_DECK_NAME = "modal.inp"
RESULT_JSON = "result.json"
MODES_NPZ = "modes.npz"
CCX_LOG = "ccx.log"


class SolverError(RuntimeError):
    """Raised when a modal run fails and ``check`` is set."""


@dataclass
class RunResult:
    """Outcome of one modal run.

    Attributes:
        run_id: Hash of design parameters, mesh settings, material and n_modes.
        status: ``"ok"`` or ``"failed"``.
        n_modes: Requested number of modes.
        frequencies: Frequencies in Hz, ascending.
        wall_time_s: ccx wall time in s (of the original run if cached).
        run_dir: Run folder.
        dat_path: ccx ``.dat`` file.
        frd_path: ccx ``.frd`` file.
        sta_path: ccx ``.sta`` file.
        log_path: Captured ccx stdout/stderr.
        modes_path: ``.npz`` with ``node_ids`` and ``displacements``.
        threads: Thread count of the run.
        mass_ccx_t: Total mass ccx integrated over the part, in t.
        mass_expected_t: CAD mass in t (from the deck meta), if known.
        mass_rel_error: (mass_ccx - mass_expected) / mass_expected.
        participation: ``[n_modes, 6]`` participation factors.
        effective_mass: ``[n_modes, 6]`` effective modal masses in t.
        problems: Reasons for failure (empty if ok).
        cached: True if returned from an existing run folder.
        meta: The deck meta the run was built from.
        mode_labels: Mode classification dicts written by
            :func:`nvh_agent.post.modes.label_run` (empty until labelled).

    """

    run_id: str
    status: str
    n_modes: int
    frequencies: list[float]
    wall_time_s: float
    run_dir: Path
    dat_path: Path
    frd_path: Path
    sta_path: Path
    log_path: Path
    modes_path: Path
    threads: int = 1
    mass_ccx_t: float | None = None
    mass_expected_t: float | None = None
    mass_rel_error: float | None = None
    participation: list[list[float]] = field(default_factory=list)
    effective_mass: list[list[float]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    cached: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    mode_labels: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if the run succeeded."""
        return self.status == "ok"

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict (paths relative to ``run_dir``)."""
        d = asdict(self)
        for key in ("dat_path", "frd_path", "sta_path", "log_path", "modes_path"):
            d[key] = Path(d[key]).name
        d.pop("run_dir")
        d.pop("cached")
        return d

    @classmethod
    def from_json(cls, data: dict[str, Any], run_dir: Path) -> "RunResult":
        """Rebuild a result stored by :meth:`to_json` in ``run_dir``."""
        d = dict(data)
        for key in ("dat_path", "frd_path", "sta_path", "log_path", "modes_path"):
            d[key] = run_dir / d[key]
        return cls(run_dir=run_dir, cached=True, **d)

    def load_modes(self) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(node_ids [n], displacements [n_modes, n, 3])`` from the npz."""
        with np.load(self.modes_path) as z:
            return z["node_ids"], z["displacements"]


def load_deck_meta(deck: str | Path) -> dict[str, Any]:
    """Read the ``<deck>.meta.json`` written next to a mesh deck.

    Raises:
        FileNotFoundError: If the meta file is missing (deck not written by
            ``write_ccx_deck``).

    """
    path = meta_path(deck)
    if not path.is_file():
        raise FileNotFoundError(
            f"{path.name} not found next to {Path(deck).name}; write the deck with "
            "nvh_agent.mesh.ccx_deck.write_ccx_deck so run metadata is available"
        )
    return json.loads(path.read_text())


def compute_run_id(meta: dict[str, Any], n_modes: int) -> str:
    """Hash design parameters, mesh settings, material and n_modes into a run id.

    Args:
        meta: Deck metadata (see ``deck_meta``).
        n_modes: Number of modes requested.

    Returns:
        ``"modal-<12 hex>"``; identical inputs give identical ids.

    """
    key = {
        "version": RUN_ID_VERSION,
        "design": meta.get("design", {}),
        "element_type": meta.get("element_type"),
        "element_size_mm": meta.get("element_size_mm"),
        "refinement": meta.get("refinement"),
        "fixed_nset": meta.get("fixed_nset"),
        "material": meta.get("material"),
        "n_modes": int(n_modes),
    }
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    return f"modal-{digest[:12]}"


def frequency_step_lines(
    mesh_deck_name: str,
    n_modes: int = 10,
    fixed_nset: str = "BOLT_HOLES",
    part_elset: str = "BRACKET",
) -> list[str]:
    """Build a modal analysis deck around a mesh deck.

    Args:
        mesh_deck_name: Mesh deck file name, included relative to this deck.
        n_modes: Number of eigenmodes to extract.
        fixed_nset: Node set clamped in x, y, z (solid elements have no
            rotational DOFs).
        part_elset: Element set whose total mass is printed (``EMAS``).

    Returns:
        Deck lines.

    Raises:
        ValueError: If ``n_modes`` < 1.

    """
    if n_modes < 1:
        raise ValueError(f"n_modes must be >= 1, got {n_modes}")
    return [
        "** NVH-Agent modal step. Units: mm, t, s, N, MPa -> frequencies in Hz.",
        f"*INCLUDE, INPUT={mesh_deck_name}",
        "*BOUNDARY",
        f"{fixed_nset}, 1, 3",
        "*STEP",
        "*FREQUENCY",
        f"{int(n_modes)}",
        "*NODE FILE",
        "U",
        "** Total mass / CoG of the part, used to check units against the CAD mass.",
        f"*EL PRINT, ELSET={part_elset}, TOTALS=ONLY",
        "EMAS",
        "*END STEP",
    ]


def add_frequency_step(
    deck: str | Path, n_modes: int = 10, out_path: str | Path | None = None
) -> Path:
    """Write a ``*FREQUENCY`` deck that includes the given mesh deck.

    Set names come from the deck's ``.meta.json`` when present.

    Args:
        deck: Mesh deck from ``write_ccx_deck``.
        n_modes: Number of modes.
        out_path: Output deck (default ``<deck stem>_modal.inp`` alongside;
            must be in the same directory as ``deck``).

    Returns:
        Path of the modal deck.

    """
    deck = Path(deck)
    out = Path(out_path) if out_path else deck.with_name(f"{deck.stem}_modal.inp")
    if out.resolve().parent != deck.resolve().parent:
        raise ValueError("the modal deck must be in the same directory as the mesh deck")
    meta = json.loads(meta_path(deck).read_text()) if meta_path(deck).is_file() else {}
    lines = frequency_step_lines(
        deck.name,
        n_modes,
        fixed_nset=meta.get("fixed_nset", "BOLT_HOLES"),
        part_elset=meta.get("part_elset", "BRACKET"),
    )
    out.write_text("\n".join(lines) + "\n")
    return out


def _link_or_copy(src: Path, dst: Path) -> None:
    """Hard-link ``src`` to ``dst`` (no extra disk), or copy across volumes.

    The run folder needs the mesh deck next to the job because ccx resolves
    ``*INCLUDE`` against its working directory. Decks are never modified
    after writing, so sharing the file with the mesh folder is safe.
    """
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _paths(run_dir: Path) -> dict[str, Path]:
    """Standard file paths inside a run folder."""
    stem = Path(MODAL_DECK_NAME).stem
    return {
        "dat_path": run_dir / f"{stem}.dat",
        "frd_path": run_dir / f"{stem}.frd",
        "sta_path": run_dir / f"{stem}.sta",
        "log_path": run_dir / CCX_LOG,
        "modes_path": run_dir / MODES_NPZ,
    }


def _load_cached(run_dir: Path, n_modes: int) -> RunResult | None:
    """Return the stored result if it is ok and its files still verify."""
    result_file = run_dir / RESULT_JSON
    if not result_file.is_file():
        return None
    try:
        result = RunResult.from_json(json.loads(result_file.read_text()), run_dir)
        if not result.ok or result.n_modes != n_modes:
            return None
        files = (result.dat_path, result.sta_path, result.modes_path)  # .frd may be deleted
        if not all(p.is_file() for p in files):
            return None
        dat = parse_dat_modal(result.dat_path)
        if not np.allclose(dat.frequencies, result.frequencies, rtol=1e-9):
            return None
        with np.load(result.modes_path) as z:
            if z["displacements"].shape[0] != n_modes:
                return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return result


def cached_run(
    deck_path: str | Path, n_modes: int = 10, runs_root: str | Path = "runs"
) -> RunResult | None:
    """Return the stored ok result for a deck if :func:`run_modal` would reuse it.

    Args:
        deck_path: Mesh deck with ``.meta.json``.
        n_modes: Number of modes.
        runs_root: Parent folder of run folders.

    Returns:
        The cached result, or None if the run would have to be computed.

    """
    run_id = compute_run_id(load_deck_meta(deck_path), n_modes)
    return _load_cached(Path(runs_root) / run_id, n_modes)


def run_modal(
    deck_path: str | Path,
    n_modes: int = 10,
    timeout: float = 3600.0,
    runs_root: str | Path = "runs",
    threads: int | None = None,
    use_cache: bool = True,
    check: bool = True,
    keep_frd: bool = True,
) -> RunResult:
    """Run (or fetch from cache) a modal analysis of a mesh deck.

    Args:
        deck_path: Mesh deck written by ``write_ccx_deck`` (with ``.meta.json``).
        n_modes: Number of modes to extract.
        timeout: ccx time limit in s.
        runs_root: Parent folder of run folders.
        threads: ccx threads (default: physical cores - 1).
        use_cache: Return an existing valid run with the same ``run_id``.
        check: Raise :class:`SolverError` if the run fails.
        keep_frd: Keep the raw ``.frd`` (and ``.12d`` / ``spooles.out``) after
            a successful parse. The mode shapes are in ``modes.npz`` either way;
            False saves most of the disk space of a run.

    Returns:
        The run result (``cached=True`` if it came from an existing folder).

    Raises:
        FileNotFoundError: If the deck or its meta file is missing.
        SolverError: If ``check`` and the run failed.

    """
    deck = Path(deck_path)
    if not deck.is_file():
        raise FileNotFoundError(deck)
    meta = load_deck_meta(deck)
    run_id = compute_run_id(meta, n_modes)
    run_dir = Path(runs_root) / run_id
    if use_cache:
        cached = _load_cached(run_dir, n_modes)
        if cached is not None:
            return cached
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    _link_or_copy(deck, run_dir / MESH_DECK_NAME)
    (run_dir / meta_path(MESH_DECK_NAME).name).write_text(json.dumps(meta, indent=2))
    modal_deck = add_frequency_step(run_dir / MESH_DECK_NAME, n_modes, run_dir / MODAL_DECK_NAME)

    paths = _paths(run_dir)
    ccx = run_ccx(
        modal_deck,
        timeout_s=timeout,
        threads=threads,
        check=False,
        expected_outputs=(".dat", ".frd", ".sta"),
    )
    paths["log_path"].write_text(ccx.stdout)
    result = RunResult(
        run_id=run_id,
        status="failed",
        n_modes=n_modes,
        frequencies=[],
        wall_time_s=ccx.wall_time_s,
        run_dir=run_dir,
        threads=ccx.threads,
        meta=meta,
        **paths,
    )
    problems = list(ccx.errors)
    if ccx.returncode != 0:
        problems.append(f"ccx exit code {ccx.returncode}")
    if not ccx.finished:
        problems.append("ccx did not report 'Job finished'")
    if ccx.missing_outputs:
        problems.append(f"missing or empty outputs: {ccx.missing_outputs}")
    if not problems:
        problems += _parse_and_check(result, meta)
    result.problems = problems
    result.status = "ok" if not problems else "failed"
    if result.ok and not keep_frd:
        for name in (result.frd_path.name, "modal.12d", "spooles.out"):
            (run_dir / name).unlink(missing_ok=True)
    (run_dir / RESULT_JSON).write_text(json.dumps(result.to_json(), indent=2))
    if check and not result.ok:
        raise SolverError(f"modal run {run_id} failed: " + "; ".join(problems))
    return result


def _parse_and_check(result: RunResult, meta: dict[str, Any]) -> list[str]:
    """Parse outputs into ``result``, save mode shapes; return problems found."""
    try:
        dat = parse_dat_modal(result.dat_path)
        modes = parse_frd_modes(result.frd_path)
    except (ResultParseError, ValueError) as exc:
        return [f"result parsing failed: {exc}"]
    problems = modal_sanity_problems(dat, result.n_modes, modes)
    n_nodes = meta.get("n_nodes")
    if n_nodes is not None and len(modes.node_ids) != n_nodes:
        problems.append(f".frd has {len(modes.node_ids)} nodes, mesh has {n_nodes}")
    result.frequencies = [float(f) for f in dat.frequencies]
    result.participation = dat.participation.tolist()
    result.effective_mass = dat.effective_mass.tolist()
    result.mass_ccx_t = dat.total_mass
    result.mass_expected_t = meta.get("expected_mass_t")
    if dat.total_mass is None:
        problems.append("ccx did not print the part mass (EMAS)")
    elif result.mass_expected_t:
        err = (dat.total_mass - result.mass_expected_t) / result.mass_expected_t
        result.mass_rel_error = err
        if abs(err) > MASS_TOLERANCE:
            problems.append(
                f"ccx mass {dat.total_mass:.6e} t differs from CAD mass "
                f"{result.mass_expected_t:.6e} t by {100 * err:.3f}% "
                f"(> {100 * MASS_TOLERANCE}%): check units (mm, t/mm^3)"
            )
    np.savez_compressed(
        result.modes_path,
        node_ids=modes.node_ids,
        displacements=modes.displacements.astype(np.float32),  # 7 digits, as in the .frd
        frequencies=dat.frequencies,
    )
    return problems
