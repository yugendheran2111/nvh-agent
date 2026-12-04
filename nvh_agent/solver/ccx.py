"""Locate and run the CalculiX ``ccx`` solver.

Path handling (measured on Windows, ccx 2.24, see CLAUDE.md):

- ``*INCLUDE`` files are resolved against the process working directory,
  not the deck's directory, so ccx always runs with ``cwd`` set to the deck
  directory and is given only the bare job name.
- A job name containing a space is split by ccx: ``.frd`` uses the full name
  but ``.dat`` / ``.sta`` use the part before the space. Such names are
  rejected. Spaces in the directory path are fine.

"Job finished" in the solver output is not proof of success (see the
job-name case above): a run is ``ok`` only if the exit code is 0, there are
no ``*ERROR`` lines and every expected output file exists and is non-empty.

Threads: ``OMP_NUM_THREADS`` and ``CCX_NPROC_EQUATION_SOLVER`` are set for
each run; the default is physical cores - 1 (override with ``NVH_CCX_THREADS``).

Unactivated environments: a process started with the env's ``python.exe``
directly (no ``conda activate``, e.g. an MCP server launched by Claude Code)
has no env directories on PATH. ccx is then not found, and when started by
full path it fails to load ``libarpack.dll`` (exit 0xC0000135). ``find_ccx``
therefore falls back to the env's own ``Library/bin`` and ``run_ccx`` puts the
env's DLL directories (:func:`env_path_dirs`) in front of the child's PATH.
"""

import functools
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nvh_agent.envsetup import env_path_dirs, env_with_conda_paths

CCX_ENV_VAR = "NVH_CCX"
THREADS_ENV_VAR = "NVH_CCX_THREADS"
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
        threads: Thread count the run was given.
        missing_outputs: Expected output files that are absent or empty.

    """

    job_dir: Path
    job_name: str
    returncode: int
    wall_time_s: float
    errors: list[str] = field(default_factory=list)
    stdout: str = ""
    finished: bool = False
    threads: int = 1
    missing_outputs: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if exit code 0, ``Job finished``, no errors, all outputs present."""
        return (
            self.returncode == 0 and self.finished and not self.errors and not self.missing_outputs
        )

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
    search = os.pathsep.join(str(d) for d in env_path_dirs())
    for name in CCX_CANDIDATES:
        found = shutil.which(name, path=search)
        if found:
            return Path(found)
    raise CcxError(
        f"CalculiX not found (tried {', '.join(CCX_CANDIDATES)}); activate the nvh-agent "
        f"env or set {CCX_ENV_VAR}"
    )


def _windows_physical_cores() -> int:
    """Physical cores from GetLogicalProcessorInformationEx (RelationProcessorCore).

    Replaces a PowerShell ``Get-CimInstance`` call that cost about 2.4 s per
    process (measured 2026-12-04).
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = kernel32.GetLogicalProcessorInformationEx
    fn.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.BOOL
    relation_processor_core = 0
    size = wintypes.DWORD(0)
    fn(relation_processor_core, None, ctypes.byref(size))
    buf = ctypes.create_string_buffer(size.value)
    if not fn(relation_processor_core, buf, ctypes.byref(size)):
        raise OSError(ctypes.get_last_error(), "GetLogicalProcessorInformationEx failed")
    count, offset = 0, 0
    while offset < size.value:  # records: DWORD Relationship, DWORD Size, ...
        rec_size = int.from_bytes(buf.raw[offset + 4 : offset + 8], "little")
        if rec_size <= 0:
            break
        count += 1
        offset += rec_size
    if count == 0:
        raise OSError("no processor core records")
    return count


@functools.cache
def physical_core_count() -> int:
    """Return the number of physical CPU cores (logical // 2 if unknown)."""
    logical = os.cpu_count() or 1
    try:
        if sys.platform == "win32":
            return _windows_physical_cores()
        if sys.platform == "darwin":
            out = subprocess.run(
                ["sysctl", "-n", "hw.physicalcpu"],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            ).stdout
            return max(1, int(out.strip()))
        cores = set()
        phys = None
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("physical id"):
                phys = line.split(":")[1].strip()
            elif line.startswith("core id"):
                cores.add((phys, line.split(":")[1].strip()))
        if cores:
            return len(cores)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return max(1, logical // 2)


def default_threads() -> int:
    """Return the ccx thread count: ``$NVH_CCX_THREADS`` or physical cores - 1 (>= 1)."""
    override = os.environ.get(THREADS_ENV_VAR)
    if override:
        return max(1, int(override))
    return max(1, physical_core_count() - 1)


def run_ccx(
    inp_path: str | Path,
    timeout_s: float = 3600.0,
    threads: int | None = None,
    check: bool = True,
    expected_outputs: Sequence[str] = (".dat", ".sta"),
) -> CcxRun:
    """Run ccx on a deck, in the deck's own directory.

    Args:
        inp_path: Path to the ``.inp`` deck. Its directory may contain spaces;
            its file name may not.
        timeout_s: Time limit in s.
        threads: Value for ``OMP_NUM_THREADS`` / ``CCX_NPROC_EQUATION_SOLVER``
            (default: :func:`default_threads`).
        check: Raise :class:`CcxError` if the run is not ``ok``.
        expected_outputs: Suffixes of result files that must exist and be
            non-empty for the run to count as ``ok``.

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
    n_threads = threads if threads is not None else default_threads()
    env = env_with_conda_paths()
    env.update(OMP_NUM_THREADS=str(n_threads), CCX_NPROC_EQUATION_SOLVER=str(n_threads))
    for suffix in expected_outputs:  # never mistake a stale file for a new result
        inp.with_suffix(suffix).unlink(missing_ok=True)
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
        threads=n_threads,
    )
    run.missing_outputs = [
        s
        for s in expected_outputs
        if not run.output(s).is_file() or run.output(s).stat().st_size == 0
    ]
    if check and not run.ok:
        detail = (
            "; ".join(run.errors)
            or (f"missing outputs {run.missing_outputs}" if run.missing_outputs else "")
            or (out.strip().splitlines() or ["no output"])[-1]
        )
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
