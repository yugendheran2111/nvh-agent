"""FE-in-the-loop ground-truth search inside a packaging envelope (no LLM).

For one *target family* (maximise an output, e.g. f1, subject to a mass cap
relative to a baseline and optional FE-only guards such as
``torsion_z_1 >= x Hz``) the search establishes the best FE-verified value:

1. **Data.** Every finished FE run in the registry whose design lies in the
   envelope (verify / active-learning / study / earlier ground-truth runs) is
   a data point, so the verified Pareto points and the 670.42 Hz design of
   step 9 are the starting incumbents.
2. **Model.** Surrogate-v2 median, corrected by a Gaussian process fitted to
   the log residuals (FE / surrogate) of the envelope runs, refit after every
   FE batch. Outputs the surrogate does not predict (e.g. ``torsion_z_1``)
   get a GP on the FE values alone.
3. **Candidates.** Local moves of the strongest levers around the best
   feasible FE points (single and paired moves, base thickness offsets, random
   perturbations; steps halve after a batch without improvement) plus the
   global LHS envelope candidates. Every candidate lies in the family's
   search domain (:func:`valid`): the DOE ranges and design rules (default),
   the CAD parameter ranges (``cad``), or the CAD ranges with every wall
   >= 2 mm (``cad_min2``).
4. **Selection.** Rank by an upper confidence bound of the corrected
   objective, drop candidates whose predicted guards fail, compute the exact
   CAD mass (FreeCAD, no mesh) of the best ones, keep those under the cap,
   raise ``base_thickness`` until the mass meets the cap if the model says
   that helps, and pick a batch of distinct designs.
5. **FE.** The batch runs through CAD -> mesh -> ccx with the DOE runner
   (``Task("gt", i)``, 3 jobs x 2 threads by default), and is registered as
   ``doe_point`` ``gt-NNN``.

The state (batches already planned) is saved after every batch, so an
interrupted search resumes without re-planning finished batches. Lengths mm,
masses kg, frequencies Hz.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

#: Local step of each continuous lever (mm, ratio for rib_height_ratio).
STEPS: dict[str, float] = {
    "base_thickness": 0.5,
    "web_thickness": 0.4,
    "rib_thickness": 0.6,
    "rib_height_ratio": 0.12,
    "fillet_radius": 1.0,
    "flange_width": 4.0,
}
#: Offsets of base_thickness (in units of its step) combined with every move.
BT_OFFSETS = (-1.2, -0.8, -0.4, 0.0, 0.4, 0.8, 1.2)
N_RANDOM = 400
KAPPA = 0.5
MAX_CAD_EVALS = 60
MIN_DISTANCE = 0.06  # scaled feature distance between designs of one batch / vs FE data
MASS_CAP_REL = 1e-4  # match the cap to within 0.01 % from below
#: Search domains (None = "doe", the original step-10 search).
DOMAINS = (None, "doe", "cad", "cad_min2")
#: Minimum wall of the ``cad_min2`` domain, mm (manufacturing constraint).
MIN2_WALL_MM = 2.0


@dataclass
class Family:
    """One ground-truth target family.

    Attributes:
        name: Family id (``gt-f1-m0`` ...).
        objective: Output to maximise: ``f1``..``f6`` (mode index) or a mode label.
        baseline_run_id: Run the mass cap refers to.
        fixed: Envelope (parameter -> value).
        mass_increase_max_pct: Mass cap relative to the baseline, %.
        guards: Output -> minimum Hz (index ``fN`` or mode label).
        fe_budget: FE runs this family may add.
        batch: FE runs per batch.
        description: Text for the report.
        domain: Search domain (:data:`DOMAINS`). With None, candidates follow
            the DOE ranges and every registered run in the envelope counts as
            feasible (the original step-10 families); with a named domain only
            runs inside it count.
    """

    name: str
    objective: str
    baseline_run_id: str
    fixed: dict[str, float]
    mass_increase_max_pct: float
    guards: dict[str, float] = field(default_factory=dict)
    fe_budget: int = 9
    batch: int = 3
    description: str = ""
    domain: str | None = None


@dataclass
class FePoint:
    """A finished FE run with its design parameters and output values."""

    run_id: str
    design_id: str
    params: dict[str, Any]
    mass_kg: float
    values: dict[str, float]


def _as_list(v: Any) -> list:  # noqa: ANN401 - JSON text or list
    """Registry fields come back as JSON text or lists."""
    return json.loads(v) if isinstance(v, str) else list(v or [])


def run_values(run: Mapping[str, Any]) -> dict[str, float]:
    """``f1``..``fN`` and the first frequency of every mode label of a run (Hz)."""
    freqs = [float(f) for f in _as_list(run.get("frequencies_hz"))]
    labels = _as_list(run.get("mode_labels"))
    out = {f"f{i + 1}": f for i, f in enumerate(freqs)}
    for lab, f in zip(labels, freqs, strict=False):
        name = lab.get("label") if isinstance(lab, dict) else lab
        if name and name not in out:
            out[name] = f
    return out


def in_envelope(params: Mapping[str, Any], fixed: Mapping[str, float]) -> bool:
    """All fixed parameters held (relative tolerance 1e-6)."""
    for k, v in fixed.items():
        if k not in params or abs(float(params[k]) - float(v)) > 1e-6 * max(1.0, abs(v)):
            return False
    return True


def envelope_points(registry: Any, fixed: Mapping[str, float]) -> list[FePoint]:  # noqa: ANN401
    """Finished 3.0 mm FE runs with at least 6 modes whose design is in the envelope."""
    designs = {d["id"]: d for d in registry.list("design")}
    out = []
    for run in registry.list("run"):
        if run.get("status") != "ok" or abs(float(run.get("element_size_mm") or 0) - 3.0) > 1e-9:
            continue
        d = designs.get(run.get("design_id"))
        if not d or not in_envelope(d.get("params", {}), fixed):
            continue
        vals = run_values(run)
        if "f6" not in vals:
            continue
        out.append(FePoint(run["id"], run["design_id"], dict(d["params"]),
                           float(run["mass_kg"]), vals))  # fmt: skip
    return sorted(out, key=lambda p: p.run_id)


def mass_cap(base_mass_kg: float, pct: float) -> float:
    """Largest allowed mass, kg."""
    return base_mass_kg * (1 + pct / 100.0)


def in_domain(params: Mapping[str, Any], domain: str | None) -> bool:
    """Does a registered design count for a family with this domain?

    None and ``cad``: every registered design (the CAD already enforced its
    ranges). ``doe``: inside the DOE ranges. ``cad_min2``: every wall >= 2 mm.
    """
    if domain in (None, "cad"):
        return True
    if domain == "doe":
        return _in_ranges(params, domain_ranges("doe"))
    if domain == "cad_min2":
        from nvh_agent.agent.guards import wall_violations

        return not wall_violations(params, MIN2_WALL_MM)
    raise ValueError(f"unknown domain {domain!r}")


def feasible(p: FePoint, fam: Family, cap_kg: float) -> bool:
    """In the family's domain, mass under the cap (1e-9 tolerance) and every guard met."""
    if not in_domain(p.params, fam.domain):
        return False
    if p.mass_kg > cap_kg * (1 + 1e-9):
        return False
    return all(p.values.get(g, -math.inf) >= lim * (1 - 1e-9) for g, lim in fam.guards.items())


def best_feasible(points: Sequence[FePoint], fam: Family, cap_kg: float) -> FePoint | None:
    """Feasible point with the largest objective."""
    ok = [p for p in points if feasible(p, fam, cap_kg) and fam.objective in p.values]
    return max(ok, key=lambda p: p.values[fam.objective]) if ok else None


# ---------------------------------------------------------------- models


class CorrectedModel:
    """Surrogate median times a GP correction fitted on FE log residuals.

    Outputs the surrogate does not predict are modelled by a GP on the log FE
    values alone. Predictions are (mean, std) in Hz (log-normal approximation).
    """

    def __init__(self, output: str, surrogate: Any, encode: Callable) -> None:  # noqa: ANN401
        """Model for ``output`` with a surrogate and the feature encoder."""
        self.output = output
        self.surrogate = surrogate
        self.encode = encode
        self.has_prior = output in surrogate.outputs
        self.gp = None
        self.const = 0.0
        self.const_shift = 0.0

    def _prior(self, params: Sequence[Mapping[str, Any]]) -> np.ndarray:
        if not self.has_prior:
            return np.full(len(params), self.const)
        pred = self.surrogate.predict(list(params))
        return np.log(np.maximum(pred.median[:, pred.col(self.output)], 1e-9))

    def fit(self, points: Sequence[FePoint]) -> CorrectedModel:
        """Fit the correction on FE points that have the output."""
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

        pts = [p for p in points if self.output in p.values]
        if not pts:
            return self
        y = np.log([p.values[self.output] for p in pts])
        if not self.has_prior:
            self.const = float(np.mean(y))
        r = y - self._prior([p.params for p in pts])
        if len(pts) < 3:
            self.const_shift = float(np.mean(r))
            return self
        kernel = ConstantKernel(0.01, (1e-5, 1.0)) * Matern(0.3, (0.03, 3.0), nu=2.5) \
            + WhiteKernel(1e-4, (1e-7, 1e-2))  # fmt: skip
        self.gp = GaussianProcessRegressor(kernel, normalize_y=False, n_restarts_optimizer=2,
                                           random_state=0)  # fmt: skip
        self.gp.fit(self.encode([p.params for p in pts]), r - np.mean(r))
        self.const_shift = float(np.mean(r))
        return self

    def predict(self, params: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
        """(mean, std) in Hz."""
        mu = self._prior(params) + self.const_shift
        sd = np.full(len(params), 0.05 if self.has_prior else 0.3)
        if self.gp is not None:
            m, s = self.gp.predict(self.encode(list(params)), return_std=True)
            mu, sd = mu + m, s
        mean = np.exp(mu)
        return mean, mean * sd


# ------------------------------------------------------------ candidates


def _round(p: dict[str, Any]) -> dict[str, Any]:
    """Round free lengths to 0.01 mm / 0.01 ratio; a lip below 8 mm becomes no lip.

    Envelope parameters (outer dimensions, hole diameter) keep their exact
    value: a DOE start design has unrounded dimensions, and rounding them
    would move the design out of its own fixed envelope.
    """
    from benchmarks.tasks import ENVELOPE_KEYS
    from nvh_agent.data.doe import LIP_THRESHOLD

    out = dict(p)
    for k, v in out.items():
        if k in ("rib_count", "hole_count"):
            out[k] = round(v)
        elif k not in ENVELOPE_KEYS:
            out[k] = round(float(v), 2)
    if 0 < out.get("flange_width", 0) < LIP_THRESHOLD:
        out["flange_width"] = 0.0
    return out


def domain_ranges(domain: str | None) -> dict[str, tuple[float, float]]:
    """Continuous parameter ranges of a search domain (mm, ratio)."""
    from nvh_agent.cad.params import PARAM_RANGES
    from nvh_agent.data.doe import DOE_RANGES

    if domain in (None, "doe"):
        return dict(DOE_RANGES)
    out = {k: PARAM_RANGES[k] for k in DOE_RANGES}
    if domain == "cad_min2":
        for k in ("base_thickness", "web_thickness", "rib_thickness"):
            out[k] = (max(out[k][0], MIN2_WALL_MM), out[k][1])
    elif domain != "cad":
        raise ValueError(f"unknown domain {domain!r}")
    return out


def _in_ranges(p: Mapping[str, Any], ranges: Mapping[str, tuple[float, float]]) -> bool:
    return all(lo - 1e-9 <= float(p[k]) <= hi + 1e-9 for k, (lo, hi) in ranges.items())


def valid(p: Mapping[str, Any], domain: str | None = None) -> bool:
    """Inside the domain's ranges and levels and free of design-rule problems.

    The DOE domain (None / ``doe``) applies every DOE design rule. The CAD
    domains drop ``fillet_vs_wall`` (fillet <= 2 x thinnest wall): 1 mm webs
    with 3 mm fillets build, mesh and solve (step-10 studies and probe).
    """
    from nvh_agent.data.doe import DISCRETE, doe_problems

    if not _in_ranges(p, domain_ranges(domain)):
        return False
    if any(p[k] not in levels for k, levels in DISCRETE.items()):
        return False
    problems = doe_problems(dict(p))
    if domain not in (None, "doe"):
        problems = [x for x in problems if not x.startswith("fillet_vs_wall")]
    return not problems


def _key(p: Mapping[str, Any]) -> str:
    return json.dumps(_round(dict(p)), sort_keys=True)


def neighbours(
    incumbent: Mapping[str, Any],
    fixed: Mapping[str, float],
    scale: float,
    rng: np.random.Generator,
    domain: str | None = None,
) -> list[dict[str, Any]]:
    """Local moves around one design (valid, rounded, unique)."""
    free_cont = [k for k in STEPS if k not in fixed]
    out: dict[str, dict[str, Any]] = {}

    def add(p: dict[str, Any]) -> None:
        q = _round(p)
        if valid(q, domain):
            out.setdefault(_key(q), q)

    moves: list[dict[str, Any]] = [dict(incumbent)]
    for k in free_cont:
        for m in (-2, -1, 1, 2):
            moves.append({**incumbent, k: incumbent[k] + m * scale * STEPS[k]})
    if "rib_count" not in fixed:
        for m in (-1, 1):
            moves.append({**incumbent, "rib_count": incumbent["rib_count"] + m})
    if "flange_width" not in fixed:
        moves.append({**incumbent, "flange_width": 0.0 if incumbent["flange_width"] else 12.0})
    bt_free = "base_thickness" not in fixed
    for mv in moves:
        for off in BT_OFFSETS if bt_free else (0.0,):
            add({**mv, "base_thickness": mv["base_thickness"] + off * scale *
                 STEPS["base_thickness"]} if bt_free else mv)  # fmt: skip
    for _ in range(N_RANDOM):
        p = dict(incumbent)
        for k in free_cont:
            if rng.random() < 0.5:
                p[k] = p[k] + rng.normal(0, scale * STEPS[k])
        if "rib_count" not in fixed and rng.random() < 0.2:
            p["rib_count"] = p["rib_count"] + int(rng.choice((-1, 1)))
        add(p)
    return list(out.values())


def cad_mass_kg(params: Mapping[str, Any]) -> float:
    """Exact CAD mass (FreeCAD solid volume x steel density), kg; no files written."""
    from nvh_agent.cad.bracket import build_bracket
    from nvh_agent.cad.params import BracketParams
    from nvh_agent.units import STEEL

    shape = build_bracket(BracketParams(**dict(params)))
    return float(shape.Volume) * STEEL.density * 1000.0


def match_mass(
    params: Mapping[str, Any],
    cap_kg: float,
    mass_fn: Callable[[Mapping[str, Any]], float],
    domain: str | None = None,
) -> dict[str, Any] | None:
    """Raise or lower ``base_thickness`` so the CAD mass just meets the cap.

    Mass is affine in the base thickness (fixed footprint), so one secant step
    lands on the cap; the result is rounded down to 0.01 mm and checked.

    Returns:
        The matched design, or None if it leaves the domain's ranges or rules.

    """
    p = dict(params)
    bt0 = float(p["base_thickness"])
    m0 = mass_fn(p)
    bt_hi = domain_ranges(domain)["base_thickness"][1]
    bt1 = bt0 + 0.3 if bt0 + 0.3 <= bt_hi else bt0 - 0.3
    m1 = mass_fn({**p, "base_thickness": bt1})
    slope = (m1 - m0) / (bt1 - bt0)
    if slope <= 0:
        return None
    goal = cap_kg * (1 - MASS_CAP_REL)
    bt = math.floor((bt0 + (goal - m0) / slope) * 100) / 100
    for _ in range(4):
        q = _round({**p, "base_thickness": bt})
        if not valid(q, domain):
            return None
        if mass_fn(q) <= cap_kg:
            return q
        bt -= 0.01
    return None


def candidates_for(fixed: Mapping[str, float], domain: str | None = None) -> list[dict[str, Any]]:
    """The global LHS envelope candidates of nvh-surrogate, rounded and re-checked."""
    from nvh_agent.surrogate.search import candidates

    out = {}
    for c in candidates(dict(fixed)):
        q = _round(dict(c))
        if valid(q, domain):
            out.setdefault(_key(q), q)
    return list(out.values())


# ------------------------------------------------------------ the search


@dataclass
class SearchState:
    """Persistent state of all families (planned batches, next point index)."""

    next_index: int = 0
    families: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Batches thrown away (family -> point indices and reason), kept for the FE count.
    discarded: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> SearchState:
        """Read the state file (empty state if missing)."""
        if path.is_file():
            return cls(**json.loads(path.read_text(encoding="utf-8")))
        return cls()

    def save(self, path: Path) -> None:
        """Write the state file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=1), encoding="utf-8")


def plan_batch(
    fam: Family,
    points: Sequence[FePoint],
    cap_kg: float,
    surrogate: Any,  # noqa: ANN401
    scale: float,
    rng: np.random.Generator,
    global_candidates: Sequence[Mapping[str, Any]],
    mass_fn: Callable[[Mapping[str, Any]], float] = cad_mass_kg,
) -> list[dict[str, Any]]:
    """Next FE batch for a family (see module docstring, steps 2-4)."""
    from nvh_agent.surrogate.features import encode

    obj = CorrectedModel(fam.objective, surrogate, encode).fit(points)
    guards = {g: CorrectedModel(g, surrogate, encode).fit(points) for g in fam.guards}
    ok = sorted((p for p in points if feasible(p, fam, cap_kg) and fam.objective in p.values),
                key=lambda p: -p.values[fam.objective])  # fmt: skip
    pool: dict[str, dict[str, Any]] = {}
    for inc in ok[:3]:
        for q in neighbours(inc.params, fam.fixed, scale, rng, fam.domain):
            pool.setdefault(_key(q), q)
    for q in global_candidates:
        pool.setdefault(_key(q), q)
    seen = {_key(p.params) for p in points}
    cands = [q for k, q in pool.items() if k not in seen]
    if not cands:
        return []
    pred = surrogate.predict(cands)
    m_pred = pred.median[:, pred.col("mass")]
    mean, sd = obj.predict(cands)
    score = mean + KAPPA * sd
    # the surrogate is trained on the DOE ranges: screen mass loosely outside them
    keep = m_pred <= cap_kg * (1.03 if fam.domain in (None, "doe") else 1.10)
    for g, lim in fam.guards.items():
        gm, gs = guards[g].predict(cands)
        keep &= gm - 0.5 * gs >= lim
    order = [i for i in np.argsort(-score) if keep[i]]
    feats_seen = encode([p.params for p in points]) if points else np.zeros((0, 13))
    chosen: list[dict[str, Any]] = []
    feats_chosen: list[np.ndarray] = []
    n_cad = 0
    for i in order:
        if len(chosen) >= fam.batch or n_cad >= MAX_CAD_EVALS:
            break
        q = cands[i]
        n_cad += 1
        over = mass_fn(q) > cap_kg
        if over and (fam.domain in (None, "doe") or "base_thickness" in fam.fixed):
            continue
        if "base_thickness" not in fam.fixed:  # use the remaining mass for the base
            matched = match_mass(q, cap_kg, mass_fn, fam.domain)
            n_cad += 2
            if matched is not None:
                mq, _ = obj.predict([matched])
                ok_guard = all(guards[g].predict([matched])[0][0] >= lim
                               for g, lim in fam.guards.items())  # fmt: skip
                # named domains: an over-cap candidate is thinned down to the cap
                if (mq[0] > mean[i] or over) and ok_guard:
                    q = matched
            if over and q is cands[i]:
                continue
        f = encode([q])[0]
        near = [np.linalg.norm(f - x) for x in (*feats_chosen, *feats_seen)]
        if near and min(near) < MIN_DISTANCE:
            continue
        chosen.append(q)
        feats_chosen.append(f)
    return chosen


def run_family(
    fam: Family,
    state: SearchState,
    state_path: Path,
    run_batch: Callable[[list[tuple[int, dict[str, Any]]]], None],
    registry: Any,  # noqa: ANN401
    surrogate: Any,  # noqa: ANN401
    base_mass_kg: float,
    say: Callable[[str], None] = print,
    mass_fn: Callable[[Mapping[str, Any]], float] = cad_mass_kg,
) -> dict[str, Any]:
    """Run (or resume) the search of one family and return its result record.

    Args:
        fam: The family.
        state: Persistent search state (updated and saved after every batch).
        state_path: Where the state is saved.
        run_batch: Runs a list of (point index, params) through FE (skips finished ones).
        registry: Run registry (DuckDB).
        surrogate: Fitted surrogate.
        base_mass_kg: Baseline mass, kg.
        say: Progress printer.
        mass_fn: Exact mass of a design, kg.

    Returns:
        Best FE value, its run, the history and the runs this family added.

    """
    cap = mass_cap(base_mass_kg, fam.mass_increase_max_pct)
    st = state.families.setdefault(fam.name, {"batches": [], "scale": 1.0, "history": []})
    rng = np.random.default_rng(20261206 + sorted(state.families).index(fam.name))
    glob = candidates_for(fam.fixed, fam.domain)
    n_batches = fam.fe_budget // fam.batch
    points = envelope_points(registry, fam.fixed)
    # start = best known before this family's first batch (also on a resumed / replayed run)
    gt_index = {p["run_id"]: int(p["point_index"]) for p in registry.list("doe_point")
                if p.get("set_name") == "gt" and p.get("run_id")}  # fmt: skip
    first = min((x["index"] for b in st["batches"] for x in b), default=state.next_index)
    start = best_feasible([p for p in points if gt_index.get(p.run_id, -1) < first], fam, cap)
    say(
        f"{fam.name}: {len(points)} FE points in the envelope; start "
        f"{start.values[fam.objective] if start else None} Hz ({start.run_id if start else '-'})"
    )
    for b in range(n_batches):
        if b < len(st["batches"]):
            batch = st["batches"][b]
        else:
            values = [start.values[fam.objective] if start else -math.inf]
            values += [h["value"] if h["value"] is not None else -math.inf for h in st["history"]]
            if b > 0 and values[b] <= values[b - 1] + 1e-9:  # last batch did not improve
                st["scale"] *= 0.5
            params = plan_batch(fam, points, cap, surrogate, st["scale"], rng, glob, mass_fn)
            batch = []
            for p in params:
                batch.append({"index": state.next_index, "params": p})
                state.next_index += 1
            st["batches"].append(batch)
            state.save(state_path)
        say(f"{fam.name}: batch {b + 1}/{n_batches} ({len(batch)} designs, step scale "
            f"{st['scale']:g})")  # fmt: skip
        run_batch([(x["index"], x["params"]) for x in batch])
        points = envelope_points(registry, fam.fixed)
        best = best_feasible(points, fam, cap)
        rec = {"batch": b + 1, "value": best.values[fam.objective] if best else None,
               "run_id": best.run_id if best else None}  # fmt: skip
        if len(st["history"]) <= b:
            st["history"].append(rec)
        state.save(state_path)
        say(f"{fam.name}: best after batch {b + 1}: {rec['value']} Hz ({rec['run_id']})")
    best = best_feasible(points, fam, cap)
    added = {x["index"] for batch in st["batches"] for x in batch}
    return {
        "family": asdict(fam),
        "baseline_mass_kg": base_mass_kg,
        "mass_cap_kg": round(cap, 6),
        "start": {"run_id": start.run_id, "value": round(start.values[fam.objective], 2)}
        if start else None,
        "best": None if best is None else {
            "run_id": best.run_id, "design_id": best.design_id,
            "value_hz": round(best.values[fam.objective], 2),
            "mass_kg": round(best.mass_kg, 5),
            "mass_change_pct": round(100 * (best.mass_kg / base_mass_kg - 1), 2),
            "guards_hz": {g: round(best.values[g], 2) for g in fam.guards},
            "f1_f6_hz": [round(best.values[f"f{i}"], 2) for i in range(1, 7)],
            "params": best.params,
        },
        "history": st["history"],
        "fe_points_added": sorted(added),
        "n_envelope_points": len(points),
    }  # fmt: skip
