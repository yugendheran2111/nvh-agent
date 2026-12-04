"""End-to-end surrogate workflows used by the scripts: train + save, hold-out test.

- :func:`train_and_save`: load the training sets, CV-select, fit, compute the
  sensitivity cross-check, save the model and a CV report.
- :func:`holdout_test`: the one-time hold-out evaluation of a stored model.
  It refuses to run twice on the same model (the hold-out set must not be
  used for model selection or tuning), unless forced.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from nvh_agent.surrogate import dataset, store
from nvh_agent.surrogate.analysis import (
    length_scale_ranking,
    rank_agreement,
    surrogate_elasticities,
)
from nvh_agent.surrogate.features import PARAM_NAMES, encode_frame
from nvh_agent.surrogate.surrogate import Surrogate
from nvh_agent.surrogate.training import evaluate, train_surrogate

REPO = Path(__file__).resolve().parents[2]
REPORTS = REPO / "runs" / "surrogate"
STEP7_ELASTICITIES = REPO / "runs" / "doe" / "elasticities.json"
_STEP7_KEYS = {"mass": "mass_kg", "f1": "f1", "lateral_1": "f_lateral_1", "web_mode": "f_web"}
_DISCRETE_LIKE = ("rib_count", "hole_count", "flange_width", "lip_present")


class HoldoutAlreadyUsedError(RuntimeError):
    """The model was already evaluated on the hold-out set."""


def step7_elasticities(path: Path = STEP7_ELASTICITIES) -> dict[str, dict[str, float]]:
    """Step-7 log-log OLS elasticities keyed like the surrogate outputs ({} if missing)."""
    if not path.is_file():
        return {}
    coef = json.loads(path.read_text())["coef"]
    rename = {"has_lip": "lip_present"}
    return {
        out: {rename.get(k, k.removeprefix("ln_")): v for k, v in coef[key].items()}
        for out, key in _STEP7_KEYS.items()
        if key in coef
    }


def sensitivity_report(surrogate: Surrogate, designs: Sequence[dict]) -> dict[str, Any]:
    """GP length scales, surrogate elasticities and agreement with step 7.

    Returns:
        {output: {gp_length_scales_short_to_long, surrogate_elasticity,
        top_by_surrogate_elasticity, step7_ols_elasticity, top_by_step7_ols,
        rank_agreement_spearman (elasticity magnitudes, surrogate vs step 7),
        rank_agreement_lengthscale_vs_step7 (1 / length scale vs step 7)}}.

    """
    elast = surrogate_elasticities(surrogate, designs)
    ref = step7_elasticities()
    scales = surrogate.meta.get("gp_length_scales", {})
    out = {}
    for o in ("f1", "lateral_1", "web_mode", "mass"):
        if o not in surrogate.outputs:
            continue
        cont = {k: v for k, v in elast[o].items() if k not in _DISCRETE_LIKE}
        row: dict[str, Any] = {
            "gp_length_scales_short_to_long": length_scale_ranking(scales, o) if scales else [],
            "surrogate_elasticity": elast[o],
            "top_by_surrogate_elasticity": sorted(cont, key=lambda k: -abs(cont[k]))[:5],
        }
        if o in ref:
            r = {k: v for k, v in ref[o].items() if k in cont}
            row["step7_ols_elasticity"] = ref[o]
            row["top_by_step7_ols"] = sorted(r, key=lambda k: -abs(r[k]))[:5]
            row["rank_agreement_spearman"] = round(rank_agreement(cont, r), 3)
            if scales:
                inv = {k: 1 / v for k, v in scales[o].items() if k in r}
                row["rank_agreement_lengthscale_vs_step7"] = round(rank_agreement(inv, r), 3)
        out[o] = row
    return out


def train_and_save(
    name: str,
    sets: Sequence[str] = dataset.TRAIN_SETS,
    source: str | Path | None = None,
    root: Path | None = None,
    make_current: bool = False,
    extra_meta: dict[str, Any] | None = None,
    labels: Sequence[str] | None = None,
    progress: Callable[[str], None] | None = print,
) -> tuple[Surrogate, dict[str, Any]]:
    """Train on the training sets, save under ``<root>/<name>`` and write a CV report.

    Args:
        name: Model version name.
        sets: Training sets (hold-out sets are refused by the loader).
        source: Run store (default :func:`nvh_agent.surrogate.dataset.default_source`).
        root: Models directory (default :func:`nvh_agent.surrogate.store.models_dir`).
        make_current: Point ``current.json`` at the new model.
        extra_meta: Additional metadata to store.
        labels: Label outputs (default: presence >= 95 % in the training set).
        progress: Line printer.

    Returns:
        ``(surrogate, report)``; the report is also written to
        ``runs/surrogate/<name>_cv.json`` and the out-of-fold predictions to
        ``runs/surrogate/<name>_oof.npz``.

    """
    say = progress or (lambda _s: None)
    t0 = time.time()
    df, info = dataset.load_training(source, sets=sets, labels=labels)
    outputs = dataset.output_names(info["labels"])
    say(f"training rows per set: {info['n_per_set']}, data hash {info['data_hash']}")
    say(f"label outputs (presence >= 95 % in train): {info['labels']}")
    sur, cv = train_surrogate(df, outputs, progress=say)
    sur.meta["sensitivity"] = sensitivity_report(sur, df[list(PARAM_NAMES)].to_dict("records"))
    meta = {
        "training_sets": list(sets),
        "n_per_set": info["n_per_set"],
        "data_hash": info["data_hash"],
        "label_presence": info["label_presence"],
        "labels": info["labels"],
        "min_label_presence": dataset.MIN_LABEL_PRESENCE,
        **(extra_meta or {}),
    }
    path = store.save_surrogate(sur, name, root, meta, make_current)
    REPORTS.mkdir(parents=True, exist_ok=True)
    report = {
        "name": name,
        "model_dir": str(path),
        "n_per_set": info["n_per_set"],
        "chosen": sur.chosen,
        "interval_scale": sur.meta["interval_scale"],
        "cv_metrics": sur.meta["cv"]["metrics"],
        "fit_time_s": cv["fit_time_s"],
        "sensitivity": sur.meta["sensitivity"],
        "wall_s": round(time.time() - t0, 1),
    }
    # CV accuracy on the subset of active-learning rows (envelope designs)
    sets_arr = np.array(df["set_name"])
    if (sets_arr == "al").any():
        from nvh_agent.surrogate.models import metrics

        sub = sets_arr == "al"
        report["cv_metrics_al_rows"] = {
            o: {
                k: round(v, 4)
                for k, v in metrics(
                    cv["truth"][sub, j], *(a[sub, j] for a in cv["oof"][sur.chosen[o]])
                ).items()
            }
            for j, o in enumerate(outputs)
        }
    (REPORTS / f"{name}_cv.json").write_text(json.dumps(report, indent=1))
    np.savez_compressed(
        REPORTS / f"{name}_oof.npz",
        outputs=np.array(outputs),
        point_ids=np.array(df["point_id"]),
        set_name=sets_arr,
        truth=cv["truth"],
        **{
            f"{f}_{k}": a for f, arrs in cv["oof"].items() for k, a in zip("mlh", arrs, strict=True)
        },
    )
    say(cv_table(report["cv_metrics"], outputs, sur.chosen))
    say(f"saved {path} in {time.time() - t0:.0f} s")
    return sur, report


def cv_table(cv_metrics: dict, outputs: Sequence[str], chosen: dict[str, str]) -> str:
    """Plain-text table of CV MAPE and coverage per family and output."""
    fams = list(cv_metrics)
    lines = [f"{'output':<12}" + "".join(f"{f:>20}" for f in fams) + "   chosen"]
    for o in outputs:
        cells = "".join(
            f"{cv_metrics[f][o]['mape_pct']:>9.2f} % cov {cv_metrics[f][o]['coverage95']:.2f}"
            for f in fams
        )
        lines.append(f"{o:<12}{cells}   {chosen[o]}")
    return "\n".join(lines)


def holdout_test(
    name: str,
    root: Path | None = None,
    source: str | Path | None = None,
    force: bool = False,
) -> tuple[dict[str, Any], Any]:
    """Evaluate a stored model once on the hold-out set and record the result in its meta.

    Args:
        name: Model version name.
        root: Models directory.
        source: Run store.
        force: Evaluate again although the model was already evaluated.

    Returns:
        ``(holdout_record, frame)``; the frame has the truths and the
        prediction columns ``<output>_pred`` / ``_lo`` / ``_hi``.

    Raises:
        HoldoutAlreadyUsedError: If already evaluated and not ``force``.

    """
    root = root or store.models_dir()
    meta = store.read_meta(name, root)
    if meta.get("holdout") and not force:
        raise HoldoutAlreadyUsedError(
            f"{name} was already evaluated on the hold-out set at "
            f"{meta['holdout'].get('evaluated')}; the hold-out set is used once per model"
        )
    sur = store.load_surrogate(name, root)
    df = dataset.load_holdout(sur.meta["labels"], source)
    leak = set(df["run_id"]) & set(sur.meta.get("training_run_ids", []))
    if leak:
        raise dataset.HoldoutLeakError(f"hold-out runs were in the training data: {sorted(leak)}")
    pred = sur.predict_features(encode_frame(df))
    for j, o in enumerate(sur.outputs):
        df[f"{o}_pred"], df[f"{o}_lo"], df[f"{o}_hi"] = (
            pred.median[:, j],
            pred.lo[:, j],
            pred.hi[:, j],
        )
    rec = {
        "evaluated": datetime.now(UTC).isoformat(timespec="seconds"),
        "n": len(df),
        "metrics": evaluate(sur, df),
    }
    meta["holdout"] = rec
    store.write_meta(root / name, meta)
    return rec, df
