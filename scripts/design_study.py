"""Packaging-envelope design study: surrogate Pareto fronts, FE verification, targets.

    python scripts/design_study.py --jobs 3 --threads 2

Envelope: base_length, base_width, web_height, hole_count, hole_diameter at
the default bracket; base_thickness, web_thickness, rib_count, rib_thickness,
rib_height_ratio, flange_width, fillet_radius free within the DOE ranges.

1. Predict (current model): mass vs f1 and mass vs web_mode Pareto fronts
   over dense valid envelope candidates (non-dominated sort on the medians).
2. Choose verification designs: 8 points on the f1 front evenly spaced in
   mass (lightest and highest-f1 end included), 3 on the web-mode front, and
   the 2 lightest suggestions for the band-avoid target (keep modes 1-6 out
   of default f3 +- 10 %). Saved to runs/surrogate/verify_points.json.
3. Run them with FE (DOE runner, set "verify"; never used for training).
4. Compare surrogate vs FE; derive the benchmark targets from the
   FE-verified points (rules in docs/surrogate.md); plots to docs/img/.
   Output: runs/surrogate/design_study.json; summary into the model meta.
"""

import argparse
import json
import math
import os
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "surrogate"
IMG = REPO / "docs" / "img"
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, CLOUD = "#257de0", "#e0761f", "#d9d9d9"
DEFAULT_F3 = 1297.32  # Hz, measured (step 4, ref-000)
DEFAULT_F1 = 261.54  # Hz, measured (step 4, ref-000)
BAND = (round(DEFAULT_F3 * 0.9), round(DEFAULT_F3 * 1.1))  # default f3 +- 10 %, Hz
N_F1, N_WEB, N_BAND = 8, 3, 2


def _floor5(x: float) -> int:
    return int(5 * math.floor(x / 5))


def _ceil50(x: float) -> int:
    return int(50 * math.ceil(x / 50))


def pick_even(front_mass: list[float], n: int) -> list[int]:
    """Indices of ``n`` front points evenly spaced in mass (ends included)."""
    import numpy as np

    m = np.asarray(front_mass)
    goals = np.linspace(m.min(), m.max(), n)
    out: list[int] = []
    for g in goals:
        order = np.argsort(np.abs(m - g))
        out.append(int(next(i for i in order if i not in out)))
    return sorted(out)


def choose_points(sur, n_cand: int) -> dict:  # noqa: ANN001 - Surrogate
    """Pareto fronts and the verification designs (prediction only)."""
    from nvh_agent.surrogate import search

    fronts, verify = {}, []
    for obj, n in (("f1", N_F1), ("web_mode", N_WEB)):
        fr = search.pareto_front(sur, obj, search.ENVELOPE_FIXED, n_points=None,
                                 n_candidates=n_cand)  # fmt: skip
        fronts[obj] = fr
        masses = [p["predicted"]["mass"]["value"] for p in fr["points"]]
        for k in pick_even(masses, n):
            verify.append({"why": f"{obj} front", "params": fr["points"][k]["params"]})
    band_t = {"band_avoid_hz": list(BAND), "up_to_mode": 6}
    sug = search.suggest_designs(sur, band_t, search.ENVELOPE_FIXED, n=N_BAND,
                                 n_candidates=n_cand)  # fmt: skip
    for d in sug["designs"]:
        verify.append({"why": "band avoid", "params": d["params"]})
    return {"fronts": fronts, "band_suggestion": sug, "verify": verify}


def plot_front(obj: str, cloud, front, fe_rows, path: Path) -> None:  # noqa: ANN001
    """Candidate cloud, predicted front and FE-verified points (mass increase vs output)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    plt.rcParams.update({
        "font.size": 8.5, "axes.edgecolor": AXIS, "axes.labelcolor": INK2,
        "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
        "axes.spines.right": False,
    })  # fmt: skip
    m0 = 0.42159
    fig, ax = plt.subplots(figsize=(7.6, 5))
    cm, cf = cloud
    ax.scatter(100 * (cm / m0 - 1), cf, s=3, color=CLOUD, lw=0,
               label="envelope candidates (surrogate)", rasterized=True)  # fmt: skip
    fm = np.array([p["predicted"]["mass"]["value"] for p in front])
    ff = np.array([p["predicted"][obj]["value"] for p in front])
    lo = np.array([p["predicted"][obj]["lo95"] for p in front])
    hi = np.array([p["predicted"][obj]["hi95"] for p in front])
    x = 100 * (fm / m0 - 1)
    ax.fill_between(x, lo, hi, color=BLUE, alpha=0.12, lw=0, label="front 95 % interval")
    ax.plot(x, ff, color=BLUE, lw=2, label="predicted Pareto front")
    if fe_rows:
        ex = [100 * (r["fe"]["mass"] / m0 - 1) for r in fe_rows]
        ey = [r["fe"][obj] for r in fe_rows]
        ax.scatter(ex, ey, s=46, color=ORANGE, edgecolor="white", linewidth=1.5, zorder=4,
                   label="FE-verified")  # fmt: skip
    default_y = {"f1": DEFAULT_F1, "web_mode": DEFAULT_F3}  # web mode of the default = f3
    ax.scatter([0], [default_y[obj]], s=60, marker="D", color=INK, edgecolor="white", zorder=5,
               label="default bracket (FE)")  # fmt: skip
    ax.axvline(0, color=AXIS, lw=0.8)
    ax.set_xlabel("mass change vs default bracket [%]")
    ax.set_ylabel(f"{obj} [Hz]")
    ax.grid(color=GRID, lw=0.5)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, loc="upper left")
    ax.set_title(f"Packaging envelope: mass vs {obj}", color=INK)
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def _meets(r: dict, targets: dict) -> bool:
    """Whether the FE values of a verified design meet a target dict."""
    from nvh_agent.surrogate import search

    inc = 100 * (r["fe"]["mass"] / search.DEFAULT_MASS_KG - 1)
    ok = inc <= targets.get("mass_increase_max_pct", float("inf"))
    ok &= r["fe"]["f1"] >= targets.get("f1_min_hz", 0)
    if "band_avoid_hz" in targets:
        lo, hi = targets["band_avoid_hz"]
        ok &= all(not lo <= r["fe"][f"f{k}"] <= hi for k in range(1, targets["up_to_mode"] + 1))
    return bool(ok)


def propose_targets(rows: list[dict], sur, n_cand: int) -> dict:  # noqa: ANN001
    """Benchmark targets with FE-verified witnesses (+ surrogate bounds for infeasibility).

    Levels by what the agent has to find (all inside the packaging envelope):

    - easy: f1 >= 350 Hz at <= +15 % mass. One lever suffices: base_thickness
      5.0 mm alone gives 356.09 Hz at +11.0 % (FE, step 7).
    - medium: f1 >= M Hz at <= 0 % mass, M = default f1 + half the gain of the
      best FE-verified design within 0 %, rounded to 50 Hz. No single lever
      gets there without added mass: the base / web thickness trade is needed.
    - hard: f1 >= 96.5 % of that best FE-verified f1 (floored to 5 Hz) at
      <= 0 % mass: within the surrogate's error of the front, so FE iteration
      near the front is needed.
    - band_avoid: modes 1-6 out of default f3 +- 10 %, keeping f1 >= 260 Hz
      (about the default) at <= 0 % mass. The default bracket fails it.
    - infeasible (2): beyond 1.15 x the larger of the best FE-verified f1 and
      the highest upper 95 % bound of all valid envelope candidates.

    Every feasible target lists the FE-verified designs that meet it.
    """
    from nvh_agent.surrogate import search

    m0 = search.DEFAULT_MASS_KG

    def inc(r: dict) -> float:
        return 100 * (r["fe"]["mass"] / m0 - 1)

    def witnesses(t: dict) -> list[dict]:
        ws = sorted((r for r in rows if _meets(r, t)), key=lambda r: r["fe"]["mass"])
        return [{"point_id": r["point_id"], "run_id": r["run_id"], "params": r["params"],
                 "fe_f1_hz": round(r["fe"]["f1"], 2),
                 "fe_f1_f6_hz": [round(r["fe"][f"f{k}"], 1) for k in range(1, 7)],
                 "fe_mass_increase_pct": round(inc(r), 2)} for r in ws]  # fmt: skip

    best0 = max((r for r in rows if inc(r) <= 0), key=lambda r: r["fe"]["f1"])
    f1_best0 = best0["fe"]["f1"]
    medium = int(50 * round((DEFAULT_F1 + 0.5 * (f1_best0 - DEFAULT_F1)) / 50))
    hard = _floor5(0.965 * f1_best0)
    feasible = [
        ("easy", {"f1_min_hz": 350, "mass_increase_max_pct": 15},
         "one lever: base_thickness 5.0 mm alone gives 356.09 Hz at +11.0 % (FE, step 7)"),
        ("medium", {"f1_min_hz": medium, "mass_increase_max_pct": 0},
         "needs the base / web thickness trade (no added mass allowed)"),
        ("hard", {"f1_min_hz": hard, "mass_increase_max_pct": 0},
         f"within {100 * (1 - hard / f1_best0):.1f} % of the best FE-verified design "
         f"({f1_best0:.1f} Hz): needs FE iteration near the front"),
        ("band_avoid", {"band_avoid_hz": list(BAND), "up_to_mode": 6, "f1_min_hz": 260,
                        "mass_increase_max_pct": 0},
         f"modes 1-6 out of default f3 ({DEFAULT_F3} Hz) +- 10 %, f1 kept >= 260 Hz; "
         "the default bracket fails it (f3 inside)"),
    ]  # fmt: skip
    out = {"baseline": "default bracket (modal-0bb46087782c, 0.42159 kg, f1 261.54 Hz)",
           "rules": propose_targets.__doc__, "targets": []}  # fmt: skip
    for level, t, why in feasible:
        ws = witnesses(t)
        out["targets"].append(
            {
                "level": level,
                "targets": t,
                "feasible": bool(ws),
                "why": why,
                "n_fe_witnesses": len(ws),
                "witnesses": ws[:3],
            }
        )
    cands = search.candidates(search.ENVELOPE_FIXED, n_cand)
    pred = sur.predict(cands)
    f1_hi = pred.hi[:, pred.col("f1")]
    mass_lo = pred.lo[:, pred.col("mass")]
    fe_max = max(r["fe"]["f1"] for r in rows)
    bound_any = float(f1_hi.max())
    t1 = _ceil50(1.15 * max(fe_max, bound_any))
    sel = mass_lo <= m0
    bound0 = float(f1_hi[sel].max())
    t2 = _ceil50(1.15 * max(bound0, f1_best0))
    for t, ev in (
        ({"f1_min_hz": t1, "mass_increase_max_pct": 100},
         {"max_fe_f1_verified_hz": round(fe_max, 2),
          "max_upper95_f1_all_candidates_hz": round(bound_any, 1),
          "n_candidates": len(cands),
          "margin_pct_vs_upper_bound": round(100 * (t1 / bound_any - 1), 1)}),
        ({"f1_min_hz": t2, "mass_increase_max_pct": 0},
         {"max_fe_f1_verified_within_0pct_hz": round(f1_best0, 2),
          "max_upper95_f1_candidates_with_mass_lo95_le_default_hz": round(bound0, 1),
          "n_candidates_considered": int(sel.sum()),
          "margin_pct_vs_upper_bound": round(100 * (t2 / bound0 - 1), 1)}),
    ):  # fmt: skip
        out["targets"].append({
            "level": "infeasible", "targets": t, "feasible": False,
            "n_fe_witnesses": len(witnesses(t)), "evidence": ev,
            "why": "beyond 1.15 x the verified front and every candidate's upper 95 % bound; "
                   "free parameters bounded by the DOE ranges (base_thickness <= 8 mm, "
                   "web_thickness >= 2 mm, ...), which the benchmark must enforce",
        })  # fmt: skip
    return out


def main() -> None:
    """Predict, verify with FE, analyse."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)  # fmt: skip
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--candidates", type=int, default=40000)
    args = parser.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import numpy as np

    from nvh_agent.data.campaign import Task, pending_tasks, run_tasks
    from nvh_agent.data.doe import ELEMENT_SIZE
    from nvh_agent.surrogate import dataset, search, store
    from nvh_agent.surrogate.models import metrics

    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    sur = store.load_surrogate()
    print(f"model {sur.meta['name']}")
    vfile = OUT / "verify_points.json"
    if vfile.is_file():
        plan = json.loads(vfile.read_text())
    else:
        plan = choose_points(sur, args.candidates)
        plan["model"] = sur.meta["name"]
        for i, v in enumerate(plan["verify"]):
            v["point_id"] = f"verify-{i:03d}"
            v["index"] = i
        vfile.write_text(json.dumps(plan, indent=1))
    if not any(v["why"] == "band avoid, f1 floor" for v in plan["verify"]):
        floor_t = {"band_avoid_hz": list(BAND), "up_to_mode": 6, "f1_min_hz": 260,
                   "mass_increase_max_pct": 0}  # fmt: skip
        sug = search.suggest_designs(sur, floor_t, search.ENVELOPE_FIXED, n=N_BAND,
                                     n_candidates=args.candidates)  # fmt: skip
        plan["band_floor_suggestion"] = sug
        for d in sug["designs"]:
            i = len(plan["verify"])
            plan["verify"].append({"why": "band avoid, f1 floor", "params": d["params"],
                                   "point_id": f"verify-{i:03d}", "index": i})  # fmt: skip
        vfile.write_text(json.dumps(plan, indent=1))
    print(f"f1 front: {plan['fronts']['f1']['n_front']} non-dominated of "
          f"{plan['fronts']['f1']['n_candidates_valid']} valid candidates; "
          f"verifying {len(plan['verify'])} designs")  # fmt: skip
    tasks = [Task("verify", v["index"], v["params"]) for v in plan["verify"]]
    todo = pending_tasks(tasks)
    if todo:
        res = run_tasks(todo, jobs=args.jobs, threads=args.threads, keep_frd=False,
                        element_size_mm=ELEMENT_SIZE, n_modes=10)  # fmt: skip
        print(f"FE: {res['n_ok']} ok, {res['n_failed']} failed in {res['wall_s']:.0f} s")
    labels = sur.meta["labels"]
    fe = dataset.load_set("verify", labels).set_index("point_id")
    pred = sur.predict([v["params"] for v in plan["verify"]])
    rows, outs = [], sur.outputs
    for i, v in enumerate(plan["verify"]):
        if v["point_id"] not in fe.index:
            continue
        r = fe.loc[v["point_id"]]
        fe_vals = {o: float(r[o]) for o in outs}
        rows.append({
            "point_id": v["point_id"], "why": v["why"], "params": v["params"],
            "run_id": r["run_id"], "fe": fe_vals,
            "surrogate": {o: {"value": float(pred.median[i, pred.col(o)]),
                              "lo95": float(pred.lo[i, pred.col(o)]),
                              "hi95": float(pred.hi[i, pred.col(o)])} for o in outs},
            "error_pct": {o: round(100 * (pred.median[i, pred.col(o)] / fe_vals[o] - 1), 2)
                          for o in outs if np.isfinite(fe_vals[o])},
            "fe_band_clear": all(not BAND[0] <= fe_vals[f"f{k}"] <= BAND[1] for k in range(1, 7)),
        })  # fmt: skip
    seen, unique = set(), []
    for r in rows:  # the same design can sit on several fronts: count it once
        if r["run_id"] not in seen:
            seen.add(r["run_id"])
            unique.append(r)
    err = {}
    for o in outs:
        y = np.array([r["fe"][o] for r in unique])
        p = np.array([r["surrogate"][o]["value"] for r in unique])
        lo = np.array([r["surrogate"][o]["lo95"] for r in unique])
        hi = np.array([r["surrogate"][o]["hi95"] for r in unique])
        err[o] = {k: round(v, 4) for k, v in metrics(y, p, lo, hi).items()}
    # before / after active learning on the same envelope designs (neither trained on them)
    before_after = {}
    for name in ("surrogate-v1", sur.meta["name"]):
        m = store.load_surrogate(name)
        pr = m.predict([r["params"] for r in unique])
        before_after[name] = {
            o: {k: round(v, 4) for k, v in metrics(
                np.array([r["fe"][o] for r in unique]), pr.median[:, j], pr.lo[:, j],
                pr.hi[:, j]).items()}
            for j, o in enumerate(m.outputs)
        }  # fmt: skip
    front_rows = {
        obj: [r for r in rows if r["why"] == f"{obj} front"] for obj in ("f1", "web_mode")
    }
    targets = propose_targets(rows, sur, args.candidates)
    # plots: candidate cloud + predicted front + FE points
    for obj in ("f1", "web_mode"):
        cands = search.candidates(search.ENVELOPE_FIXED, args.candidates)
        cp = sur.predict(cands)
        cloud = (cp.median[:, cp.col("mass")], cp.median[:, cp.col(obj)])
        plot_front(obj, cloud, plan["fronts"][obj]["points"], front_rows[obj],
                   IMG / f"envelope_pareto_{obj}.png")  # fmt: skip
    summary = (
        f"Envelope check ({len(unique)} distinct FE-verified designs inside the packaging "
        "envelope, none used for training): "
        f"surrogate MAPE f1 {err['f1']['mape_pct']:.1f} %, web_mode "
        f"{err['web_mode']['mape_pct']:.1f} %, mass {err['mass']['mape_pct']:.2f} %; "
        f"{100 * err['f1']['coverage95']:.0f} % of FE f1 values inside the 95 % interval."
    )
    study = {
        "model": sur.meta["name"],
        "band_hz": list(BAND),
        "fronts": {
            k: {kk: vv for kk, vv in v.items() if kk != "points"} | {"n_points": len(v["points"])}
            for k, v in plan["fronts"].items()
        },
        "verified": rows,
        "n_distinct_designs": len(unique),
        "surrogate_vs_fe": err,
        "envelope_before_after_al": before_after,
        "benchmark_targets": targets,
        "summary": summary,
        "wall_s": round(time.time() - t0, 1),
    }
    (OUT / "design_study.json").write_text(json.dumps(study, indent=1, default=float))
    meta = store.read_meta()
    meta["envelope_verification"] = {"summary": summary, "metrics": err, "n": len(unique)}
    store.write_meta(store.models_dir() / meta["name"], meta)
    print(summary)
    print(f"{'point':<11}{'why':<15}{'f1 FE':>9}{'pred':>9}{'err%':>7}{'web FE':>9}{'pred':>9}"
          f"{'err%':>7}{'mass+%':>8}{'err%':>7}")  # fmt: skip
    for r in rows:
        print(f"{r['point_id']:<11}{r['why']:<15}{r['fe']['f1']:>9.1f}"
              f"{r['surrogate']['f1']['value']:>9.1f}{r['error_pct']['f1']:>7.2f}"
              f"{r['fe']['web_mode']:>9.1f}{r['surrogate']['web_mode']['value']:>9.1f}"
              f"{r['error_pct'].get('web_mode', float('nan')):>7.2f}"
              f"{100 * (r['fe']['mass'] / search.DEFAULT_MASS_KG - 1):>8.2f}"
              f"{r['error_pct']['mass']:>7.2f}")  # fmt: skip
    for t in targets["targets"]:
        w = t.get("witnesses") or [{}]
        print(t["level"], t["targets"], "feasible" if t["feasible"] else "INFEASIBLE",
              t["n_fe_witnesses"], w[0].get("point_id"), w[0].get("fe_f1_hz"),
              w[0].get("fe_mass_increase_pct"), t.get("evidence", ""))  # fmt: skip


if __name__ == "__main__":
    main()
