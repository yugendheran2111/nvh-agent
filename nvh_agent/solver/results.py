"""Parsers for CalculiX modal results (``.dat`` and ``.frd``) and sanity checks.

Units follow the deck (mm, t, s): frequencies in Hz (cycles/time),
eigenvalues in (rad/s)^2, masses in t, mode shapes in mm per sqrt(t) (ccx
normalises eigenvectors to unit modal mass).
"""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_DOF_LABELS = ("x", "y", "z", "rx", "ry", "rz")


class ResultParseError(ValueError):
    """Raised when a ccx result file is missing data or malformed."""


@dataclass
class ModalDat:
    """Modal data from a ``.dat`` file.

    Attributes:
        eigenvalues: ``[m]`` eigenvalues in (rad/s)^2.
        frequencies: ``[m]`` frequencies in Hz.
        participation: ``[m, 6]`` participation factors (x, y, z, rx, ry, rz).
        effective_mass: ``[m, 6]`` effective modal masses in t (rotations t*mm^2).
        total_effective_mass: ``[6]`` total effective mass of the free DOFs.
        total_mass: Mass of the ``*EL PRINT`` element set in t, if printed.
        center_of_gravity: CoG of that set in mm, if printed.

    """

    eigenvalues: np.ndarray
    frequencies: np.ndarray
    participation: np.ndarray = field(default_factory=lambda: np.zeros((0, 6)))
    effective_mass: np.ndarray = field(default_factory=lambda: np.zeros((0, 6)))
    total_effective_mass: np.ndarray | None = None
    total_mass: float | None = None
    center_of_gravity: tuple[float, float, float] | None = None


@dataclass
class FrdModes:
    """Mode shapes from a ``.frd`` file.

    Attributes:
        node_ids: ``[n]`` node ids (order of the first DISP block).
        displacements: ``[m, n, 3]`` mass-normalised mode shapes.
        frequencies: ``[m]`` frequencies in Hz from the block headers.

    """

    node_ids: np.ndarray
    displacements: np.ndarray
    frequencies: np.ndarray


def _floats(line: str) -> list[float] | None:
    """Parse all whitespace-separated tokens as floats, or None."""
    try:
        return [float(t) for t in line.split()]
    except ValueError:
        return None


def _section(header: str) -> str | None:
    """Map a ``.dat`` header line to a section key."""
    compact = header.replace(" ", "").upper()
    if "EIGENVALUEOUTPUT" in compact:
        return "eigen"
    if "PARTICIPATIONFACTORS" in compact:
        return "participation"
    if "EFFECTIVEMODALMASS" in compact:
        return "effective"
    if "TOTALEFFECTIVEMASS" in compact:
        return "total_effective"
    if "FRACTIONOFTOTALS" in compact or "EIGENVALUENUMBER" in compact:
        return "other"
    return None


def parse_dat_modal(path: str | Path) -> ModalDat:
    """Parse eigenvalues, participation, effective and total mass from a ``.dat``.

    Only the first frequency step is read.

    Args:
        path: Path to the ``.dat`` file.

    Returns:
        The parsed modal data.

    Raises:
        ResultParseError: If no eigenvalue table is found or tables are
            inconsistent.

    """
    lines = Path(path).read_text().splitlines()
    eigen: list[list[float]] = []
    part: list[list[float]] = []
    eff: list[list[float]] = []
    total_eff = None
    total_mass = None
    cog = None
    section = None
    for i, line in enumerate(lines):
        low = line.strip().lower()
        if low.startswith("total mass for set") and total_mass is None:
            total_mass = _next_values(lines, i)[0]
            continue
        if low.startswith("center of gravity for set") and cog is None:
            vals = _next_values(lines, i)
            cog = (vals[0], vals[1], vals[2])
            continue
        key = _section(line)
        if key:
            if key == "eigen" and eigen:
                break  # a second step starts; keep the first
            section = key
            continue
        vals = _floats(line)
        if not vals:
            continue
        if section == "eigen" and len(vals) == 5:
            eigen.append(vals)
        elif section == "participation" and len(vals) == 7:
            part.append(vals[1:])
        elif section == "effective" and len(vals) == 7:
            eff.append(vals[1:])
        elif section == "total_effective" and len(vals) == 6 and total_eff is None:
            total_eff = np.array(vals)
    if not eigen:
        raise ResultParseError(f"{path}: no eigenvalue table found")
    table = np.array(eigen)
    if not np.array_equal(table[:, 0], np.arange(1, len(table) + 1)):
        raise ResultParseError(f"{path}: eigenvalue table mode numbers are not 1..n")
    for name, rows in (("participation", part), ("effective mass", eff)):
        if rows and len(rows) != len(table):
            raise ResultParseError(
                f"{path}: {name} table has {len(rows)} rows, expected {len(table)}"
            )
    return ModalDat(
        eigenvalues=table[:, 1],
        frequencies=table[:, 3],
        participation=np.array(part) if part else np.zeros((0, 6)),
        effective_mass=np.array(eff) if eff else np.zeros((0, 6)),
        total_effective_mass=total_eff,
        total_mass=total_mass,
        center_of_gravity=cog,
    )


def _next_values(lines: list[str], i: int) -> list[float]:
    """Return the floats on the first non-blank line after line ``i``."""
    for line in lines[i + 1 :]:
        if line.strip():
            vals = _floats(line)
            if vals:
                return vals
            break
    raise ResultParseError(f"no values after line {i + 1}: {lines[i].strip()!r}")


def _frd_values(line: str, n: int) -> list[float]:
    """Read ``n`` fixed-width (12 char) values after the node id of a -1 record."""
    return [float(line[13 + 12 * k : 25 + 12 * k]) for k in range(n)]


def _frd_block(lines: list[str], n: int) -> tuple[np.ndarray, np.ndarray]:
    """Vectorised parse of the ``-1`` records of one block.

    Records are fixed width (3 key + 10 id + 12 per value). When all lines
    have the same length they are decoded as one byte matrix (about 10x
    faster than a Python loop); otherwise the line-by-line reader is used.

    Returns:
        ``(ids [k], values [k, n])``.

    """
    width = 13 + 12 * n
    if lines and all(len(ln) == width for ln in lines):
        chars = np.frombuffer("".join(lines).encode("ascii"), dtype="S1").reshape(len(lines), width)
        ids = chars[:, 3:13].copy().view("S10").ravel().astype(np.int64)
        vals = chars[:, 13:].copy().view("S12").reshape(len(lines), n).astype(np.float64)
        return ids, vals
    ids = np.array([int(ln[3:13]) for ln in lines], dtype=np.int64)
    return ids, np.array([_frd_values(ln, n) for ln in lines]).reshape(len(lines), n)


def parse_frd_modes(path: str | Path) -> FrdModes:
    """Parse all DISP blocks of a ``.frd`` file into numpy arrays.

    The frd ``-1`` records are fixed width: 3 chars key, 10 chars node id,
    then 12 chars per value with no separator (negative numbers touch).

    Args:
        path: Path to the ``.frd`` file.

    Returns:
        Node ids, mode shapes ``[modes, nodes, 3]`` and block frequencies.

    Raises:
        ResultParseError: If no DISP block is found or blocks disagree in nodes.

    """
    freqs: list[float] = []
    blocks: list[tuple[np.ndarray, np.ndarray]] = []
    current_freq = None
    records: list[str] = []
    in_disp = False
    with Path(path).open() as fh:
        for line in fh:
            if in_disp and line.startswith(" -1"):
                records.append(line.rstrip("\n"))
            elif line.startswith("  100CL"):
                current_freq = float(line.split()[2])
                in_disp = False
            elif line.startswith(" -4"):
                in_disp = line.split()[1] == "DISP"
                records = []
            elif in_disp and line.startswith(" -3"):
                if current_freq is None:
                    raise ResultParseError(f"{path}: DISP block without a 100CL header")
                blocks.append(_frd_block(records, 3))
                freqs.append(current_freq)
                in_disp = False
    if not blocks:
        raise ResultParseError(f"{path}: no DISP blocks found")
    node_ids = blocks[0][0]
    for k, (b_ids, _) in enumerate(blocks):
        if not np.array_equal(b_ids, node_ids):
            raise ResultParseError(f"{path}: DISP block {k + 1} has different nodes")
    return FrdModes(
        node_ids=node_ids,
        displacements=np.stack([b[1] for b in blocks]),
        frequencies=np.array(freqs),
    )


def modal_sanity_problems(
    dat: ModalDat, n_expected: int, modes: FrdModes | None = None
) -> list[str]:
    """Check parsed modal results for a fully fixed part.

    Args:
        dat: Parsed ``.dat`` data.
        n_expected: Number of requested modes.
        modes: Parsed ``.frd`` data, cross-checked if given.

    Returns:
        One message per problem; empty if the results are sane.

    """
    problems = []
    if len(dat.frequencies) != n_expected:
        problems.append(f"{len(dat.frequencies)} modes in .dat, expected {n_expected}")
    if np.any(dat.eigenvalues <= 0):
        problems.append(
            "zero or negative eigenvalues (rigid-body modes or bad constraints): "
            f"{dat.eigenvalues[dat.eigenvalues <= 0].tolist()}"
        )
    if np.any(np.diff(dat.frequencies) < 0):
        problems.append("frequencies are not sorted ascending")
    if modes is not None:
        if modes.displacements.shape[0] != len(dat.frequencies):
            problems.append(
                f"{modes.displacements.shape[0]} DISP blocks in .frd, "
                f"{len(dat.frequencies)} modes in .dat"
            )
        elif not np.allclose(modes.frequencies, dat.frequencies, rtol=1e-6):
            problems.append(".frd and .dat frequencies disagree")
        if not np.all(np.isfinite(modes.displacements)):
            problems.append("non-finite mode shape values in .frd")
    return problems


def dof_labels() -> tuple[str, ...]:
    """Return the DOF labels of participation / effective-mass columns."""
    return _DOF_LABELS
