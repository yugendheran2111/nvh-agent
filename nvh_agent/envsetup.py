"""Make an unactivated conda env usable: put its DLL / bin dirs on PATH.

Claude Code starts the MCP servers with the env's ``python.exe`` directly (no
``conda activate``), so the env directories are missing from PATH. Measured
consequences on Windows (2026-12-04):

- ``ccx`` is not found, and started by full path it exits 0xC0000135
  (``libarpack.dll`` not found);
- numpy's MKL loads a component lazily on the first ``numpy.linalg.det``
  call and the process dies with 0xC06D007F (delay-load failure).

:func:`ensure_env_on_path` (called when ``nvh_agent`` is imported) prepends
the directories ``conda activate`` would add. Only the standard library is
imported here.
"""

import os
import sys
from pathlib import Path


def env_path_dirs(prefix: str | Path | None = None) -> list[Path]:
    """Directories ``conda activate`` would put on PATH for an environment.

    Args:
        prefix: Environment root (default: ``sys.prefix`` of this interpreter).

    Returns:
        The existing directories, in activation order.

    """
    root = Path(prefix or sys.prefix)
    cands = [
        root,
        root / "Library" / "mingw-w64" / "bin",
        root / "Library" / "usr" / "bin",
        root / "Library" / "bin",
        root / "Scripts",
        root / "bin",
    ]
    return [d for d in cands if d.is_dir()]


def env_with_conda_paths(base: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of ``base`` (default ``os.environ``) with env dirs first on PATH."""
    env = dict(os.environ if base is None else base)
    current = env.get("PATH", "").split(os.pathsep)
    norm = {os.path.normcase(os.path.abspath(p)) for p in current if p}
    extra = [str(d) for d in env_path_dirs() if os.path.normcase(str(d)) not in norm]
    env["PATH"] = os.pathsep.join([*extra, *[p for p in current if p]])
    return env


def ensure_env_on_path() -> None:
    """Prepend the env directories to this process's PATH (idempotent)."""
    os.environ["PATH"] = env_with_conda_paths()["PATH"]
