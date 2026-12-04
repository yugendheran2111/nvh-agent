"""The fitted surrogate: one chosen model family per output, prediction in Hz / kg.

A :class:`Surrogate` maps bracket parameter dicts to predictions of every
output (f1..f6, the label outputs, mass) with a 95 % interval. Each output is
served by the family that won its cross-validation (see
:mod:`nvh_agent.surrogate.training`); models work in ln space and the
predictions are back-transformed with ``exp`` (median and interval bounds).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from nvh_agent.surrogate.dataset import MASS, output_unit
from nvh_agent.surrogate.features import encode, range_warnings
from nvh_agent.surrogate.models import Z95


@dataclass
class Component:
    """One fitted model family and the output columns it serves.

    Attributes:
        family: ``gp``, ``mlp`` or ``hgb``.
        model: The fitted model (see :mod:`nvh_agent.surrogate.models`).
        fitted_outputs: Outputs in the model's own column order.
        serves: Outputs this component is chosen for.

    """

    family: str
    model: Any
    fitted_outputs: list[str]
    serves: list[str]


@dataclass
class Prediction:
    """Predictions for ``m`` designs, original units (Hz, kg).

    Attributes:
        outputs: Output names.
        median: ``[m, k]`` back-transformed medians.
        lo: ``[m, k]`` lower 95 % bounds.
        hi: ``[m, k]`` upper 95 % bounds.
        sigma_log: ``[m, k]`` ln-space standard deviation (relative uncertainty).

    """

    outputs: list[str]
    median: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    sigma_log: np.ndarray = field(repr=False)

    def col(self, name: str) -> int:
        """Column index of an output."""
        return self.outputs.index(name)

    def row(self, i: int, digits: int = 4) -> dict[str, dict[str, Any]]:
        """Design ``i`` as ``{output: {value, lo95, hi95, unit, rel_unc_pct}}``."""
        out = {}
        for j, name in enumerate(self.outputs):
            nd = digits if name == MASS else 1
            out[name] = {
                "value": round(float(self.median[i, j]), nd),
                "lo95": round(float(self.lo[i, j]), nd),
                "hi95": round(float(self.hi[i, j]), nd),
                "unit": output_unit(name),
                "rel_unc_pct": round(float(100 * Z95 * self.sigma_log[i, j]), 1),
            }
        return out


class Surrogate:
    """Per-output chosen models behind one prediction call.

    Args:
        outputs: Output names in order.
        chosen: Output -> family that serves it.
        components: Fitted components covering every output.
        meta: Metadata (written to ``meta.json`` by the store).
        interval_scale: Output -> factor on the ln-space interval half-width,
            fitted so that 95 % of the out-of-fold CV truths fall inside
            (default 1 = the model's own interval).

    """

    def __init__(
        self,
        outputs: Sequence[str],
        chosen: Mapping[str, str],
        components: Sequence[Component],
        meta: dict[str, Any] | None = None,
        interval_scale: Mapping[str, float] | None = None,
    ) -> None:
        """Check that every output is served exactly once."""
        self.interval_scale = dict(interval_scale or {})
        self.outputs = list(outputs)
        self.chosen = dict(chosen)
        self.components = list(components)
        self.meta = meta or {}
        served = [o for c in self.components for o in c.serves]
        if sorted(served) != sorted(self.outputs):
            raise ValueError(f"components serve {served}, outputs are {self.outputs}")

    def predict_features(self, X: np.ndarray) -> Prediction:  # noqa: N803 - ML convention
        """Predict from scaled features ``[m, d]``."""
        m, k = len(X), len(self.outputs)
        mu, lo, hi = (np.full((m, k), np.nan) for _ in range(3))
        for comp in self.components:
            cm, cl, ch = comp.model.predict(X)
            for name in comp.serves:
                src, dst = comp.fitted_outputs.index(name), self.outputs.index(name)
                k_s = self.interval_scale.get(name, 1.0)
                mu[:, dst] = cm[:, src]
                lo[:, dst] = cm[:, src] - k_s * (cm[:, src] - cl[:, src])
                hi[:, dst] = cm[:, src] + k_s * (ch[:, src] - cm[:, src])
        sigma = (hi - lo) / (2 * Z95)
        return Prediction(self.outputs, np.exp(mu), np.exp(lo), np.exp(hi), sigma)

    def predict(self, params: Sequence[Mapping[str, Any]] | Mapping[str, Any]) -> Prediction:
        """Predict for parameter dict(s) (lengths in mm; missing names = defaults)."""
        return self.predict_features(encode(params))

    def predict_one(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """One design: predictions with 95 % intervals and range warnings."""
        pred = self.predict(params)
        return {"predictions": pred.row(0), "warnings": range_warnings(params)}
