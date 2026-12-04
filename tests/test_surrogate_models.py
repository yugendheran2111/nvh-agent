"""Model families beat the mean predictor; saved models round-trip; schema guard.

Fit on 240 training designs and score on the other 60 *training* designs
(the hold-out set is never touched here). Small, fast model settings.
"""

import json

import numpy as np
import pytest

from nvh_agent.surrogate import dataset as ds
from nvh_agent.surrogate import store, training, workflow
from nvh_agent.surrogate.features import PARAM_NAMES, encode_frame
from nvh_agent.surrogate.models import make_model, metrics

FAST = {
    "gp": {"n_restarts": 0},
    "mlp": {"n_members": 2, "max_epochs": 1500, "patience": 150},
    "hgb": {"max_iter": 150},
}
OUTS = ["f1", "f3", "mass"]


@pytest.fixture(scope="module")
def split():
    df, _info = ds.load_training(ds.EXPORTS, sets=("train",))
    rng = np.random.default_rng(1)
    idx = rng.permutation(len(df))
    return df.iloc[idx[:240]].reset_index(drop=True), df.iloc[idx[240:]].reset_index(drop=True)


@pytest.mark.parametrize("family", ["gp", "mlp", "hgb"])
def test_each_family_beats_the_mean_predictor(split, family) -> None:
    tr, te = split
    x_tr, x_te = encode_frame(tr), encode_frame(te)
    y_tr = training.log_targets(tr, OUTS)
    model = make_model(family, **FAST[family]).fit(x_tr, y_tr)
    base = make_model("mean").fit(x_tr, y_tr)
    mu, lo, hi = model.predict(x_te)
    mu0 = base.predict(x_te)[0]
    assert (lo <= mu + 1e-12).all() and (mu <= hi + 1e-12).all()
    for j, o in enumerate(OUTS):
        y = te[o].to_numpy(float)
        m = metrics(y, np.exp(mu[:, j]))
        m0 = metrics(y, np.exp(mu0[:, j]))
        assert m["mape_pct"] < 0.6 * m0["mape_pct"], (family, o, m, m0)
        assert m["r2"] > 0.5


def _small_surrogate(split):
    tr, _ = split
    sur, cv = training.train_surrogate(tr.iloc[:120], ["f1", "mass"], families=("gp", "hgb"),
                                       n_folds=3, model_kwargs=FAST)  # fmt: skip
    return sur, cv


def test_train_selects_per_output_and_calibrates(split) -> None:
    sur, cv = _small_surrogate(split)
    assert set(sur.chosen) == {"f1", "mass"}
    for o, fam in sur.chosen.items():
        assert cv["metrics"][fam][o]["mape_pct"] <= min(
            cv["metrics"][f][o]["mape_pct"] for f in ("gp", "hgb")
        )
        assert cv["metrics"][fam][o]["mape_pct"] < cv["metrics"]["mean"][o]["mape_pct"]
    assert all(k > 0 for k in sur.interval_scale.values())
    assert set(sur.meta["gp_length_scales"]["f1"]) >= {"base_thickness", "lip_present"}


def test_saved_model_round_trip_and_schema_guard(split, tmp_path) -> None:
    sur, _ = _small_surrogate(split)
    _, te = split
    path = store.save_surrogate(sur, "unit-v1", root=tmp_path, make_current=True,
                                extra_meta={"labels": []})  # fmt: skip
    assert (path / "model.joblib").is_file() and store.current_name(tmp_path) == "unit-v1"
    meta = store.read_meta(root=tmp_path)
    assert meta["feature_schema_hash"] and meta["git_commit"] and meta["holdout"] is None
    loaded = store.load_surrogate(root=tmp_path)
    rows = te[list(PARAM_NAMES)].to_dict("records")[:10]
    a = sur.predict(rows)
    b = loaded.predict(rows)
    np.testing.assert_array_equal(a.median, b.median)
    np.testing.assert_array_equal(a.hi, b.hi)
    # a model trained on the pre-split parameter model is refused
    meta["feature_schema"]["params"] = [
        p for p in meta["feature_schema"]["params"] if p not in ("base_thickness", "web_thickness")
    ] + ["wall_thickness"]
    store.write_meta(path, meta)
    with pytest.raises(store.SchemaMismatchError, match="wall_thickness"):
        store.load_surrogate("unit-v1", tmp_path)
    with pytest.raises(store.ModelNotFoundError):
        store.load_surrogate("nope", tmp_path)


def test_holdout_test_runs_once(split, tmp_path) -> None:
    sur, _ = _small_surrogate(split)
    store.save_surrogate(sur, "unit-h", root=tmp_path, extra_meta={"labels": []})
    rec, _df = workflow.holdout_test("unit-h", root=tmp_path, source=ds.EXPORTS)
    assert rec["n"] == 60 and set(rec["metrics"]) == {"f1", "mass"}
    assert json.loads((tmp_path / "unit-h" / "meta.json").read_text())["holdout"]["n"] == 60
    with pytest.raises(workflow.HoldoutAlreadyUsedError):
        workflow.holdout_test("unit-h", root=tmp_path, source=ds.EXPORTS)


@pytest.mark.parametrize("name", ["surrogate-v1", "surrogate-v2"])
def test_committed_models_never_saw_the_holdout(name) -> None:
    root = store.models_dir()
    if not (root / name / "meta.json").is_file():
        pytest.skip(f"{name} not trained")
    meta = store.read_meta(name, root)
    hold = ds.holdout_ids(ds.EXPORTS)
    assert meta["training_run_ids"] and not set(meta["training_run_ids"]) & hold["run"]
    assert not set(meta["training_point_ids"]) & hold["point"]
    assert "test" not in meta["training_sets"]
    store.check_schema(meta)  # trained on the current parameter model
