"""Cross-validated model selection and final fit of the surrogate.

:func:`train_surrogate`:

1. Features (:func:`~nvh_agent.surrogate.features.encode_frame`) and ln
   outputs of the training frame (training sets only, see
   :func:`~nvh_agent.surrogate.dataset.load_training`).
2. k-fold cross-validation (default 5 folds, shuffled, fixed seed) of every
   family (GP, MLP ensemble, gradient boosting) and of the mean predictor:
   out-of-fold predictions -> R^2, MAE, MAPE, 95 % interval coverage per
   output, in Hz / kg.
3. Per output, the family with the lowest CV MAPE is chosen.
4. Interval calibration (training data only): per output, the factor on
   the chosen family's ln-space interval half-width that puts 95 % of the
   out-of-fold truths inside (:func:`interval_scales`).
5. Final fit of the chosen families on all training rows. The GP is always
   fitted on every output so its ARD length scales are available as a
   sensitivity cross-check; only the GP columns that serve an output are kept.

The hold-out set never enters this module.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
import pandas as pd

from nvh_agent.surrogate.dataset import HOLDOUT_SETS, HoldoutLeakError
from nvh_agent.surrogate.features import FEATURES, encode_frame
from nvh_agent.surrogate.models import GpModel, make_model, metrics
from nvh_agent.surrogate.surrogate import Component, Surrogate

FAMILIES: tuple[str, ...] = ("gp", "mlp", "hgb")
N_FOLDS = 5
CV_SEED = 0


def _check_frame(df: pd.DataFrame) -> None:
    """Refuse frames containing hold-out rows."""
    if "set_name" in df and df["set_name"].isin(HOLDOUT_SETS).any():
        raise HoldoutLeakError("training frame contains hold-out rows")


def log_targets(df: pd.DataFrame, outputs: Sequence[str]) -> np.ndarray:
    """Ln of the outputs ``[n, k]`` (NaN stays NaN)."""
    return np.log(df[list(outputs)].to_numpy(dtype=float))


def cross_validate(
    df: pd.DataFrame,
    outputs: Sequence[str],
    families: Sequence[str] = FAMILIES,
    n_folds: int = N_FOLDS,
    seed: int = CV_SEED,
    model_kwargs: dict[str, dict[str, Any]] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """k-fold CV of every family on the training frame.

    Args:
        df: Training frame (parameters + outputs); hold-out rows are refused.
        outputs: Outputs to model.
        families: Families to compare (``mean`` is always added).
        n_folds: Number of folds.
        seed: Shuffle seed of the folds.
        model_kwargs: Family -> constructor arguments.
        progress: Line printer.

    Returns:
        ``metrics`` {family: {output: metrics}}, ``oof`` {family: (mu, lo, hi)
        in Hz / kg}, ``fold_of_row``, ``point_ids``, ``fit_time_s`` {family}.

    """
    from sklearn.model_selection import KFold

    _check_frame(df)
    say = progress or (lambda _s: None)
    kw = model_kwargs or {}
    X, Y = encode_frame(df), log_targets(df, outputs)  # noqa: N806
    fams = [*families, "mean"]
    oof = {f: [np.full(Y.shape, np.nan) for _ in range(3)] for f in fams}
    fold_of_row = np.full(len(df), -1)
    fit_time = dict.fromkeys(fams, 0.0)
    folds = KFold(n_folds, shuffle=True, random_state=seed).split(X)
    for k, (tr, te) in enumerate(folds):
        fold_of_row[te] = k
        for fam in fams:
            t0 = time.perf_counter()
            model = make_model(fam, **kw.get(fam, {})).fit(X[tr], Y[tr])
            fit_time[fam] += time.perf_counter() - t0
            for arr, val in zip(oof[fam], model.predict(X[te]), strict=True):
                arr[te] = val
        say(f"cv fold {k + 1}/{n_folds} done")
    truth = np.exp(Y)
    out_metrics: dict[str, dict[str, dict[str, float]]] = {}
    oof_units = {}
    for fam in fams:
        mu, lo, hi = (np.exp(a) for a in oof[fam])
        oof_units[fam] = (mu, lo, hi)
        out_metrics[fam] = {
            o: metrics(truth[:, j], mu[:, j], lo[:, j], hi[:, j]) for j, o in enumerate(outputs)
        }
    return {
        "metrics": out_metrics,
        "oof": oof_units,
        "truth": truth,
        "fold_of_row": fold_of_row,
        "point_ids": list(df["point_id"]) if "point_id" in df else None,
        "fit_time_s": {f: round(t, 2) for f, t in fit_time.items()},
        "n_folds": n_folds,
        "seed": seed,
    }


def choose_families(cv_metrics: dict[str, dict[str, dict[str, float]]], outputs: Sequence[str],
                    families: Sequence[str] = FAMILIES) -> dict[str, str]:  # fmt: skip
    """Per output, the family with the lowest CV MAPE (ties: order of ``families``)."""
    return {o: min(families, key=lambda f: cv_metrics[f][o]["mape_pct"]) for o in outputs}


def interval_scales(cv: dict[str, Any], outputs: Sequence[str],
                    chosen: dict[str, str]) -> dict[str, float]:  # fmt: skip
    """Per output: factor k so that ``mu +- k * halfwidth`` covers 95 % of OOF truths.

    The half-width is taken in ln space on the side of the error (asymmetric
    intervals of gradient boosting are kept asymmetric).
    """
    out = {}
    for j, o in enumerate(outputs):
        mu, lo, hi = (np.log(a[:, j]) for a in cv["oof"][chosen[o]])
        y = np.log(cv["truth"][:, j])
        ok = np.isfinite(y)
        half = np.where(y[ok] >= mu[ok], hi[ok] - mu[ok], mu[ok] - lo[ok])
        z = np.abs(y[ok] - mu[ok]) / np.maximum(half, 1e-12)
        out[o] = round(float(np.quantile(z, 0.95)), 4)
    return out


def fit_final(
    df: pd.DataFrame,
    outputs: Sequence[str],
    chosen: dict[str, str],
    model_kwargs: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[Component], dict[str, dict[str, float]]]:
    """Fit the chosen families on all rows.

    Returns:
        ``(components, gp_length_scales)``; length scales as
        {output: {feature: value}} from a GP fitted on every output.

    """
    _check_frame(df)
    kw = model_kwargs or {}
    X, Y = encode_frame(df), log_targets(df, outputs)  # noqa: N806
    comps = []
    gp = GpModel(**kw.get("gp", {})).fit(X, Y)
    scales = {
        o: {f: round(float(v), 4) for f, v in zip(FEATURES, row, strict=True)}
        for o, row in zip(outputs, gp.length_scales(), strict=True)
    }
    for fam in dict.fromkeys(chosen.values()):
        serves = [o for o in outputs if chosen[o] == fam]
        if fam == "gp":
            gp.models_ = [gp.models_[list(outputs).index(o)] for o in serves]
            comps.append(Component("gp", gp, serves, serves))
        elif fam == "mlp":  # multi-output network: fit jointly on every output
            model = make_model("mlp", **kw.get("mlp", {})).fit(X, Y)
            comps.append(Component("mlp", model, list(outputs), serves))
        else:
            cols = [list(outputs).index(o) for o in serves]
            model = make_model(fam, **kw.get(fam, {})).fit(X, Y[:, cols])
            comps.append(Component(fam, model, serves, serves))
    return comps, scales


def train_surrogate(
    df: pd.DataFrame,
    outputs: Sequence[str],
    families: Sequence[str] = FAMILIES,
    n_folds: int = N_FOLDS,
    seed: int = CV_SEED,
    model_kwargs: dict[str, dict[str, Any]] | None = None,
    progress: Callable[[str], None] | None = None,
) -> tuple[Surrogate, dict[str, Any]]:
    """CV -> per-output family choice -> final fit.

    Args:
        df: Training frame (no hold-out rows).
        outputs: Outputs to model, in order.
        families: Candidate families.
        n_folds: CV folds.
        seed: CV shuffle seed.
        model_kwargs: Family -> constructor arguments.
        progress: Line printer.

    Returns:
        ``(surrogate, cv)`` where ``cv`` is the :func:`cross_validate` result.
        ``surrogate.meta`` holds ``chosen``, ``cv_metrics``, ``gp_length_scales``,
        ``training_point_ids`` / ``training_run_ids`` and times.

    """
    say = progress or (lambda _s: None)
    t0 = time.perf_counter()
    cv = cross_validate(df, outputs, families, n_folds, seed, model_kwargs, progress)
    chosen = choose_families(cv["metrics"], outputs, families)
    say(f"chosen per output: {chosen}")
    scales_k = interval_scales(cv, outputs, chosen)
    say(f"interval scale factors (95 % OOF coverage): {scales_k}")
    t1 = time.perf_counter()
    comps, scales = fit_final(df, outputs, chosen, model_kwargs)
    meta = {
        "outputs": list(outputs),
        "chosen": chosen,
        "cv": {
            "n_folds": n_folds,
            "seed": seed,
            "metrics": _rounded(cv["metrics"]),
            "fit_time_s": cv["fit_time_s"],
        },
        "gp_length_scales": scales,
        "interval_scale": scales_k,
        "training_point_ids": list(df["point_id"]) if "point_id" in df else [],
        "training_run_ids": list(df["run_id"]) if "run_id" in df else [],
        "n_train": len(df),
        "time_s": {"cv": round(t1 - t0, 1), "final_fit": round(time.perf_counter() - t1, 1)},
    }
    return Surrogate(outputs, chosen, comps, meta, scales_k), cv


def _rounded(obj: Any, nd: int = 5) -> Any:  # noqa: ANN401 - nested JSON
    """Round floats in a nested dict for JSON."""
    if isinstance(obj, dict):
        return {k: _rounded(v, nd) for k, v in obj.items()}
    if isinstance(obj, float):
        return round(obj, nd)
    return obj


def evaluate(surrogate: Surrogate, df: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Accuracy of a fitted surrogate on a frame with true outputs (Hz / kg).

    Returns:
        {output: metrics} (see :func:`nvh_agent.surrogate.models.metrics`).

    """
    pred = surrogate.predict_features(encode_frame(df))
    out = {}
    for j, o in enumerate(surrogate.outputs):
        y = df[o].to_numpy(dtype=float)
        out[o] = metrics(y, pred.median[:, j], pred.lo[:, j], pred.hi[:, j])
    return _rounded(out)
