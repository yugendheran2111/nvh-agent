"""Sensitivity read-outs of a fitted surrogate (cross-check with the step-7 EDA).

- :func:`surrogate_elasticities`: average local elasticity
  ``d ln(output) / d ln(parameter)`` of the surrogate median over a set of
  designs (central differences of +-1 % in the parameter), comparable with the
  step-7 log-log OLS elasticities. Discrete parameters and ``flange_width``
  (zero-inflated) are reported as the change of ln(output) per +1 unit
  (per +1 mm for the lip, only where a lip exists).
- :func:`length_scale_ranking`: GP ARD length scales sorted short to long.
  A short length scale means a strongly *non-linear* response in that
  feature; a long one can still carry a large, nearly linear effect (in the
  log-scaled features most effects are close to power laws). So length
  scales rank non-linearity, the elasticities rank sensitivity.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from nvh_agent.surrogate.features import LOG_PARAMS, PARAM_NAMES
from nvh_agent.surrogate.surrogate import Surrogate


def surrogate_elasticities(
    surrogate: Surrogate, designs: Sequence[Mapping[str, Any]], rel_step: float = 0.01
) -> dict[str, dict[str, float]]:
    """Mean elasticity of every output with respect to every parameter.

    Args:
        surrogate: Fitted surrogate.
        designs: Parameter dicts to average over (e.g. the training designs).
        rel_step: Relative step of the central difference for log parameters.

    Returns:
        {output: {parameter: mean elasticity (log params) or mean
        d ln(output) per unit (rib_count, hole_count, flange_width)}}.

    """
    base = [dict(d) for d in designs]
    out: dict[str, dict[str, float]] = {o: {} for o in surrogate.outputs}
    for name in PARAM_NAMES:
        if name in LOG_PARAMS:
            up = [{**d, name: d[name] * (1 + rel_step)} for d in base]
            dn = [{**d, name: d[name] * (1 - rel_step)} for d in base]
            denom = np.log(1 + rel_step) - np.log(1 - rel_step)
            rows = range(len(base))
        else:
            step = 1.0
            rows = [i for i, d in enumerate(base) if name != "flange_width" or d[name] > 0]
            up = [{**base[i], name: base[i][name] + step / 2} for i in rows]
            dn = [{**base[i], name: base[i][name] - step / 2} for i in rows]
            denom = step
        if not len(rows):
            continue
        hi = np.log(surrogate.predict(up).median)
        lo = np.log(surrogate.predict(dn).median)
        e = (hi - lo) / denom
        for j, o in enumerate(surrogate.outputs):
            out[o][name] = round(float(np.nanmean(e[:, j])), 4)
    return out


def length_scale_ranking(scales: Mapping[str, Mapping[str, float]], output: str) -> list[tuple]:
    """GP length scales of one output, shortest (most non-linear) first."""
    return sorted(scales[output].items(), key=lambda kv: kv[1])


def rank_agreement(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    """Spearman correlation between the |values| of two parameter -> effect maps."""
    from scipy.stats import spearmanr

    keys = sorted(set(a) & set(b))
    if len(keys) < 3:
        return float("nan")
    return float(spearmanr([abs(a[k]) for k in keys], [abs(b[k]) for k in keys]).statistic)
