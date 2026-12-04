"""Feature pipeline and feature-schema checks of the surrogate."""

import numpy as np
import pytest

from nvh_agent.cad.params import BracketParams
from nvh_agent.data.doe import DOE_RANGES
from nvh_agent.surrogate import features as fe


def test_feature_vector_layout_and_scaling() -> None:
    default = BracketParams().to_dict()
    x = fe.encode(default)
    assert x.shape == (1, len(fe.FEATURES)) == (1, 13)
    assert fe.FEATURES[-1] == "lip_present" and x[0, -1] == 1.0
    assert ((x >= 0) & (x <= 1)).all()
    lows = {k: lo for k, (lo, _hi) in DOE_RANGES.items()} | {"rib_count": 0, "hole_count": 2}
    highs = {k: hi for k, (_lo, hi) in DOE_RANGES.items()} | {"rib_count": 6, "hole_count": 4}
    np.testing.assert_allclose(fe.encode(lows)[0, :-1], 0.0, atol=1e-12)
    np.testing.assert_allclose(fe.encode(highs)[0, :-1], 1.0, atol=1e-12)
    # log axis for positive continuous parameters, linear for counts and the lip
    j = fe.FEATURES.index("base_thickness")
    mid_geo = fe.encode({"base_thickness": 4.0})[0, j]  # sqrt(2 * 8) = 4
    assert mid_geo == pytest.approx(0.5)
    assert fe.encode({"rib_count": 3})[0, fe.FEATURES.index("rib_count")] == pytest.approx(0.5)


def test_zero_inflated_lip_and_missing_params() -> None:
    no_lip = fe.encode({"flange_width": 0.0})[0]
    lip = fe.encode({"flange_width": 15.0})[0]
    j = fe.FEATURES.index("flange_width")
    assert no_lip[-1] == 0.0 and lip[-1] == 1.0
    assert no_lip[j] == 0.0 and lip[j] == pytest.approx(0.5)
    # missing names take the CAD defaults
    np.testing.assert_array_equal(fe.encode({}), fe.encode(BracketParams().to_dict()))
    with pytest.raises(KeyError, match="wall_thickness"):
        fe.encode({"wall_thickness": 4})


def test_range_warnings() -> None:
    assert fe.range_warnings({}) == []
    w = fe.range_warnings({"base_thickness": 12, "flange_width": 5, "fillet_radius": 0})
    assert any("base_thickness=12" in m for m in w)
    assert any("flange_width=5" in m for m in w)
    assert any("fillet_radius=0" in m for m in w)
    assert np.isfinite(fe.encode({"fillet_radius": 0})).all()


def test_schema_hash_and_differences() -> None:
    s = fe.feature_schema()
    assert s["params"] == list(fe.PARAM_NAMES) and "base_thickness" in s["params"]
    assert fe.schema_hash(s) == fe.schema_hash(fe.feature_schema())
    old = {**s, "params": [p for p in s["params"] if p not in ("base_thickness", "web_thickness")]
           + ["wall_thickness"]}  # fmt: skip
    assert fe.schema_hash(old) != fe.schema_hash(s)
    diff = " ".join(fe.schema_differences(old, s))
    assert "wall_thickness" in diff and "base_thickness" in diff
