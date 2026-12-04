"""Locate and run the CalculiX ``ccx`` solver.

Path handling (measured on Windows, ccx 2.24, see CLAUDE.md):

- ``*INCLUDE`` files are resolved against the process working directory,
  not the deck's directory, so ccx always runs with ``cwd`` set to the deck
  directory and is given only the bare job name.
- A job name containing a space is split by ccx: ``.frd`` uses the full name
  but ``.dat`` / ``.sta`` use the part before the space. Such names are
  rejected. Spaces in the directory path are fine.
"""

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

CCX_ENV_VAR = "NVH_CCX"
CCX_CANDIDATES = ("ccx", "ccx_static", "ccx_2.24", "ccx_2.23", "ccx_2.22")
_ERROR_RE = re.compile(r"\*ERROR.*", re.IGNORECASE)


class CcxError(RuntimeError):
    """Raised when ccx cannot be found or a ccx run fails."""


@dataclass
class CcxRun:
    """Result of one ccx run.

    Attributes:
        job_dir: Directory the job ran in.
        job_name: Job name (deck file stem).
        returncode: Process exit code.
        wall_time_s: Wall-clock run time in s.
        errors: ``*ERROR`` lines from the solver output.
        stdout: Combined stdout and stderr.
        finished: True if ccx reported ``Job finished``.

    """

    job_dir: Path
    job_name: str
    returncode: int
    wall_time_s: float
    errors: list[str] = field(default_factory=list)
    stdout: str = ""
    finished: bool = False

    @property
    def ok(self) -> bool:
        """True if the job finished with exit code 0 and no ``*ERROR`` lines."""
        return self.returncode == 0 and self.finished and not self.errors

    def output(self, suffix: str) -> Path:
        """Return the path of a result file, e.g. ``output(".dat")``."""
        return self.job_dir / f"{self.job_name}{suffix}"


def find_ccx() -> Path:
    """Return the ccx executable: ``$NVH_CCX`` if set, else the first on PATH.

    Raises:
        CcxError: If no executable is found.

    """
    override = os.environ.get(CCX_ENV_VAR)
    if override:
        path = Path(override)
        if not path.is_file():
            raise CcxError(f"{CCX_ENV_VAR}={override} is not a file")
        return path
    for name in CCX_CANDIDATES:
        found = shutil.which(name)
        if found:
            return Path(found)
    raise CcxError(
        f"CalculiX not found (tried {', '.join(CCX_CANDIDATES)}); activate the nvh-agent "
        f"env or set {CCX_ENV_VAR}"
    )


def run_ccx(
    inp_path: str | Path, timeout_s: float = 3600.0, threads: int = 1, check: bool = True
) -> CcxRun:
    """Run ccx on a deck, in the deck's own directory.

    Args:
        inp_path: Path to the ``.inp`` deck. Its directory may contain spaces;
            its file name may not.
        timeout_s: Time limit in s.
        threads: Value for ``OMP_NUM_THREADS`` / ``CCX_NPROC_EQUATION_SOLVER``.
        check: Raise :class:`CcxError` if the run is not ``ok``.

    Returns:
        The run result.

    Raises:
        ValueError: If the deck name contains whitespace or is not ``.inp``.
        FileNotFoundError: If the deck does not exist.
        CcxError: If ``check`` and the run failed.

    """
    inp = Path(inp_path).resolve()
    if inp.suffix.lower() != ".inp":
        raise ValueError(f"expected an .inp deck, got {inp.name}")
    if re.search(r"\s", inp.stem):
        raise ValueError(
            f"deck name {inp.name!r} contains whitespace; ccx truncates job names at "
            "spaces (.dat/.sta would be written under a different name). Rename the deck."
        )
    if not inp.is_file():
        raise FileNotFoundError(inp)
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), CCX_NPROC_EQUATION_SOLVER=str(threads))
    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(find_ccx()), "-i", inp.stem],
        cwd=inp.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    out = proc.stdout + proc.stderr
    run = CcxRun(
        job_dir=inp.parent,
        job_name=inp.stem,
        returncode=proc.returncode,
        wall_time_s=time.perf_counter() - t0,
        errors=[m.group(0).strip() for m in _ERROR_RE.finditer(out)],
        stdout=out,
        finished="job finished" in out.lower(),
    )
    if check and not run.ok:
        detail = "; ".join(run.errors) or (out.strip().splitlines() or ["no output"])[-1]
        raise CcxError(f"ccx failed on {inp.name} (exit {run.returncode}): {detail}")
    return run


def read_node_print(dat_path: str | Path) -> dict[int, tuple[float, ...]]:
    """Parse ``*NODE PRINT`` blocks of a ``.dat`` file (last value per node wins).

    Args:
        dat_path: Path to the ``.dat`` file.

    Returns:
        Node id -> tuple of printed values (e.g. ux, uy, uz in mm).

    """
    values: dict[int, tuple[float, ...]] = {}
    for line in Path(dat_path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                values[int(parts[0])] = tuple(float(p) for p in parts[1:])
            except ValueError:
                continue
    return values
