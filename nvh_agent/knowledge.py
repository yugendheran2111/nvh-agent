"""Read-only knowledge served to the agent as MCP resources.

- parameter sensitivity note (``skills/notes/parameter_sensitivity.md``)
- engineering insights (``docs/insights.md``)
- realistic target examples (based on the measured default bracket)
- the measured baseline: default bracket frequencies, labels and mass
  (``nvh_agent/data/baseline_default.json``, exported from the step-4/5 run
  by ``scripts/export_baseline.py``; numbers are measured, never typed in)
"""

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SENSITIVITY_NOTE = REPO_ROOT / "skills" / "notes" / "parameter_sensitivity.md"
INSIGHTS = REPO_ROOT / "docs" / "insights.md"
BASELINE_JSON = Path(__file__).resolve().parent / "data" / "baseline_default.json"

# Default bracket (measured): f1 = 261.54 Hz, f3 = 1297.32 Hz, mass 0.4216 kg.
TARGET_EXAMPLES: list[dict[str, Any]] = [
    {
        "targets": {"f1_min_hz": 320, "mass_increase_max_pct": 15},
        "meaning": "raise the first mode from ~262 Hz to >= 320 Hz with <= 15 % added mass",
        "needs_baseline": True,
    },
    {
        "targets": {"band_avoid_hz": [1200, 1400], "up_to_mode": 6},
        "meaning": "no mode of the first 6 inside 1200-1400 Hz (default f3 = 1297 Hz is inside)",
        "needs_baseline": False,
    },
    {
        "targets": {"f_min_hz": {"mode": "torsion_z_1", "hz": 1700}, "mass_max_kg": 0.5},
        "meaning": "first torsion mode >= 1700 Hz (default 1574 Hz) and part mass <= 0.5 kg",
        "needs_baseline": False,
    },
    {
        "targets": {"f1_min_hz": 300, "f2_min_hz": 550, "mass_increase_max_pct": 10},
        "meaning": "moderate stiffening of both global base modes within a 10 % mass budget",
        "needs_baseline": True,
    },
]

TARGET_KEYS_HELP = {
    "f<n>_min_hz / f<n>_max_hz": "bound on mode n (1-based), Hz, inclusive",
    "f_min_hz / f_max_hz": '{"mode": <int or label like "torsion_z_1">, "hz": x} or a list',
    "band_avoid_hz": "[lo, hi] Hz: no mode inside the closed band; optional up_to_mode",
    "mass_increase_max_pct": "mass increase vs baseline_run_id in %, needs a baseline",
    "mass_max_kg": "absolute part mass limit in kg",
}


def read_text(path: Path) -> str:
    """Return a repository text file, or a short note if it is missing."""
    if not path.is_file():
        return f"(missing: {path.relative_to(REPO_ROOT)})"
    return path.read_text(encoding="utf-8")


def target_examples() -> dict[str, Any]:
    """Target examples and the supported keys."""
    return {"supported_keys": TARGET_KEYS_HELP, "examples": TARGET_EXAMPLES}


def baseline() -> dict[str, Any]:
    """The measured default-bracket baseline (snapshot)."""
    if not BASELINE_JSON.is_file():
        return {"error": f"{BASELINE_JSON.name} missing; run scripts/export_baseline.py"}
    return json.loads(BASELINE_JSON.read_text(encoding="utf-8"))
