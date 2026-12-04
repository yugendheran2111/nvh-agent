"""Training data of the surrogate: outputs, label presence, hold-out protection.

Uses the committed Parquet exports (data/exports), so no DuckDB file is needed.
"""

import numpy as np
import pandas as pd
import pytest

from nvh_agent.surrogate import dataset as ds
from nvh_agent.surrogate import training

SRC = ds.EXPORTS


@pytest.fixture(scope="module")
def train() -> tuple[pd.DataFrame, dict]:
    return ds.load_training(SRC, sets=("train",))


def test_training_frame_outputs_and_labels(train) -> None:
    df, info = train
    assert len(df) == 300 and set(df["set_name"]) == {"train"}
    assert info["labels"] == ["fore_aft_1", "fore_aft_2", "lateral_1", "lateral_2", "web_mode"]
    pres = info["label_presence"]
    assert pres["fore_aft_1"] == 1.0 and pres["torsion_z_1"] < ds.MIN_LABEL_PRESENCE
    assert all(pres[k] >= 0.95 for k in info["labels"])
    outs = ds.output_names(info["labels"])
    assert outs[:6] == ["f1", "f2", "f3", "f4", "f5", "f6"] and outs[-1] == "mass"
    f = df[["f1", "f2", "f3", "f4", "f5", "f6"]].to_numpy()
    assert (np.diff(f, axis=1) >= 0).all()  # sorted spectrum
    np.testing.assert_allclose(df["fore_aft_1"], df["f1"])  # mode 1 is always fore_aft_1
    assert df["web_mode"].isna().sum() == 12 and df["lateral_2"].isna().sum() == 12
    assert df["mass"].between(0.15, 2.0).all()
    assert info["data_hash"] == ds.data_hash(df, outs)


def test_holdout_never_enters_training(train) -> None:
    df, _ = train
    hold = ds.holdout_ids(SRC)
    assert len(hold["run"]) == 60
    assert not set(df["run_id"]) & hold["run"]
    assert not set(df["design_id"]) & hold["design"]
    assert not set(df["point_id"]) & hold["point"]
    with pytest.raises(ds.HoldoutLeakError, match="refusing"):
        ds.load_training(SRC, sets=("train", "test"))
    with pytest.raises(ds.HoldoutLeakError):
        ds.load_set("test", [], SRC)
    test = ds.load_holdout(["web_mode"], SRC)
    leaked = pd.concat([df, test.iloc[:1]], ignore_index=True)
    with pytest.raises(ds.HoldoutLeakError, match="hold-out data"):
        ds.assert_no_holdout(leaked, SRC)
    with pytest.raises(ds.HoldoutLeakError):
        training.cross_validate(leaked, ["f1"], families=())


def test_cv_folds_use_training_rows_only(train) -> None:
    df, _ = train
    cv = training.cross_validate(df.iloc[:60], ["f1", "mass"], families=(), n_folds=3)
    hold = ds.holdout_ids(SRC)["point"]
    assert set(cv["point_ids"]) == set(df["point_id"].iloc[:60])
    assert not set(cv["point_ids"]) & hold
    assert sorted(set(cv["fold_of_row"])) == [0, 1, 2]
