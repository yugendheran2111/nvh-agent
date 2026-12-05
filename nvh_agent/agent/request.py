"""Deterministic parsing of the engineer's request: targets and the packaging envelope.

The harness does not rely on the agent to read the constraints it enforces.
It parses them itself, so that the envelope guard and the final verification
use targets and fixed parameters the agent cannot change. Anything not
recognised can be given explicitly (``--targets``, ``--fix``).

Recognised wording (case-insensitive), e.g.:

- ``f1 >= 350 Hz``, ``f1 of at least 350 Hz``, ``raise f1 ... to at least 350 Hz``,
  ``first mode above 45 Hz`` -> ``f1_min_hz``; ``f2 at most 600 Hz`` -> ``f2_max_hz``.
- ``mass <= +15 %``, ``at most 15% added mass``, ``less than 5% added mass``,
  ``no added mass`` -> ``mass_increase_max_pct``.
- ``keep modes 1-6 out of 1168-1427 Hz``, ``avoid 1168-1427 Hz`` ->
  ``band_avoid_hz`` (+ ``up_to_mode``).
- ``envelope fixed`` / ``packaging envelope`` -> outer dimensions and bolt
  pattern fixed; ``outer dimensions fixed`` and ``bolt pattern fixed`` separately.
- ``minimum wall thickness 2 mm``, ``min wall 2 mm``, ``wall thickness of at
  least 2 mm``, ``walls >= 2 mm`` -> ``min_wall_mm`` (enforced by the guard on
  base, web, rib and lip thickness / width).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from nvh_agent.cad.params import BracketParams

OUTER_DIMENSIONS = ("base_length", "base_width", "web_height")
BOLT_PATTERN = ("hole_count", "hole_diameter")

_NUM = r"(\d+(?:\.\d+)?)"
_RANGE = r"\s*(?:-|\u2013|to|\.\.)\s*"  # 1168-1427, 1168 to 1427 (u2013: en dash)
_GE = (
    r"(?:>=|=>|\u2265|at\s+least|of\s+at\s+least|to\s+at\s+least|above|over|"
    r"min(?:imum)?(?:\s+of)?)"
)
_LE = (
    r"(?:<=|=<|\u2264|at\s+most|below|under|less\s+than|max(?:imum)?(?:\s+of)?|"
    r"within|up\s+to)"
)
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}
_MODE = r"(?:\bf(\d+)\b|\b(first|second|third|fourth|fifth|sixth)\s+(?:mode|natural\s+frequency))"


@dataclass
class ParsedRequest:
    """Targets and fixed parameters read from a request.

    Attributes:
        targets: Target dict in the nvh-post format.
        fixed: Fixed parameter values (mm / count), at the baseline values.
        min_wall_mm: Minimum wall thickness in mm, or None.
        notes: What was recognised, for the study log.
    """

    targets: dict[str, Any] = field(default_factory=dict)
    fixed: dict[str, float] = field(default_factory=dict)
    min_wall_mm: float | None = None
    notes: list[str] = field(default_factory=list)


def _mode_no(m: re.Match[str]) -> int:
    """Mode number from an ``f<n>`` or ordinal match (groups 1 and 2)."""
    return int(m.group(1)) if m.group(1) else _ORD[m.group(2).lower()]


def _num(text: str) -> float | int:
    """Number as int when integral."""
    v = float(text)
    return int(v) if v.is_integer() else v


def parse_targets(text: str) -> tuple[dict[str, Any], list[str]]:
    """Targets from request text (see module docstring).

    Returns:
        (targets, notes).

    """
    t = " ".join(text.split())
    targets: dict[str, Any] = {}
    notes: list[str] = []
    gap = r"[^.;,]{0,60}?"  # words between the mode and the bound, within one clause
    for m in re.finditer(_MODE + gap + _GE + r"\s*" + _NUM + r"\s*hz", t, re.I):
        n = _mode_no(m)
        targets[f"f{n}_min_hz"] = _num(m.group(3))
        notes.append(f"f{n} min from '{m.group(0)}'")
    for m in re.finditer(_MODE + gap + _LE + r"\s*" + _NUM + r"\s*hz", t, re.I):
        n = _mode_no(m)
        targets[f"f{n}_max_hz"] = _num(m.group(3))
        notes.append(f"f{n} max from '{m.group(0)}'")

    mass_pct = (
        r"mass" + r"[^.;]{0,30}?" + _LE + r"\s*\+?\s*" + _NUM + r"\s*%",
        _LE + r"\s*\+?\s*" + _NUM + r"\s*%\s*(?:of\s+)?(?:added|additional|extra|more)?\s*mass",
    )
    for pat in mass_pct:
        m = re.search(pat, t, re.I)
        if m:
            targets["mass_increase_max_pct"] = _num(m.group(1))
            notes.append(f"mass increase from '{m.group(0)}'")
            break
    else:
        m = re.search(r"\bno\s+(?:added|additional|extra)\s+mass|\bno\s+mass\s+increase", t, re.I)
        if m:
            targets["mass_increase_max_pct"] = 0
            notes.append(f"mass increase 0 from '{m.group(0)}'")
    m = re.search(r"mass[^.;%]{0,30}?" + _LE + r"\s*" + _NUM + r"\s*kg", t, re.I)
    if m:
        targets["mass_max_kg"] = _num(m.group(1))
        notes.append(f"mass max from '{m.group(0)}'")

    band = re.search(
        r"(?:out\s+of|outside|avoid(?:ing)?|clear\s+of)\s+(?:the\s+)?(?:band\s+)?(?:of\s+)?"
        + _NUM
        + _RANGE
        + _NUM
        + r"\s*hz",
        t,
        re.I,
    )
    if band:
        lo, hi = _num(band.group(1)), _num(band.group(2))
        targets["band_avoid_hz"] = [lo, hi]
        notes.append(f"band from '{band.group(0)}'")
        upto = re.search(r"modes?\s+1" + _RANGE + r"(\d+)", t, re.I)
        if upto:
            targets["up_to_mode"] = int(upto.group(1))
    return targets, notes


def parse_envelope(text: str, baseline: dict[str, Any] | None = None) -> tuple[dict, list[str]]:
    """Fixed parameters from request text, at their baseline values.

    Args:
        text: Request.
        baseline: Baseline parameters (default: the default bracket).

    Returns:
        (fixed, notes).

    """
    base = baseline or BracketParams().to_dict()
    t = " ".join(text.split()).lower()
    names: list[str] = []
    notes = []
    if re.search(r"(?:packaging\s+)?envelope\s+(?:is\s+)?(?:fixed|kept|unchanged|frozen)|"
                 r"(?:fixed|within\s+the|inside\s+the|keep\s+the)\s+(?:packaging\s+)?envelope|"
                 r"packaging\s+envelope", t):  # fmt: skip
        names += [*OUTER_DIMENSIONS, *BOLT_PATTERN]
        notes.append("packaging envelope fixed (outer dimensions + bolt pattern)")
    if re.search(r"outer\s+dimensions|overall\s+dimensions|outer\s+size", t):
        names += list(OUTER_DIMENSIONS)
        notes.append("outer dimensions fixed")
    if re.search(r"bolt\s+pattern|hole\s+pattern|bolt\s+holes?\s+(?:fixed|unchanged)", t):
        names += list(BOLT_PATTERN)
        notes.append("bolt pattern fixed")
    fixed = {k: base[k] for k in dict.fromkeys(names)}
    return fixed, notes


def parse_min_wall(text: str) -> tuple[float | None, list[str]]:
    """Minimum wall thickness in mm from request text (see module docstring).

    Returns:
        (min_wall_mm or None, notes).

    """
    t = " ".join(text.split())
    m = re.search(
        r"(?:min(?:imum)?\.?\s+wall(?:\s+thickness)?|walls?(?:\s+thickness(?:es)?)?\s*(?:of\s+)?"
        r"(?:at\s+least|>=|=>|≥|no\s+thinner\s+than|not\s+below))\s*(?:of\s+|is\s+|=\s*)?"
        + _NUM
        + r"\s*mm",
        t,
        re.I,
    )
    if not m:
        return None, []
    return float(m.group(1)), [f"minimum wall {m.group(1)} mm from '{m.group(0)}'"]


def parse_request(text: str, baseline: dict[str, Any] | None = None) -> ParsedRequest:
    """Targets, envelope and minimum wall thickness of a request."""
    targets, n1 = parse_targets(text)
    fixed, n2 = parse_envelope(text, baseline)
    min_wall, n3 = parse_min_wall(text)
    return ParsedRequest(targets=targets, fixed=fixed, min_wall_mm=min_wall, notes=n1 + n2 + n3)
