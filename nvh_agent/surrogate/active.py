"""Active learning: pick the envelope designs the surrogate is least sure about.

Acquisition (:func:`select_batch`): over dense valid candidates inside the
packaging envelope (:data:`nvh_agent.surrogate.search.ENVELOPE_FIXED`), the
score of a design is the mean over all outputs of its predicted relative
uncertainty (ln-space standard deviation, i.e. about the relative 1-sigma
error). A batch is chosen greedily: take the highest score, then damp the
scores of nearby candidates by ``1 - exp(-(d / length)^2)`` (d = distance in
the scaled feature space) so the batch does not cluster on one spot.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from nvh_agent.surrogate.features import encode
from nvh_agent.surrogate.surrogate import Surrogate

#: Distance scale of the batch-diversity penalty (scaled features).
DIVERSITY_LENGTH = 0.15


def acquisition_scores(surrogate: Surrogate, designs: Sequence[Mapping[str, Any]]) -> np.ndarray:
    """Mean predicted ln-space sigma over all outputs, per design ``[m]``."""
    return surrogate.predict(designs).sigma_log.mean(axis=1)


def select_batch(
    surrogate: Surrogate,
    designs: Sequence[Mapping[str, Any]],
    n: int,
    length: float = DIVERSITY_LENGTH,
) -> tuple[list[int], np.ndarray]:
    """Greedy uncertainty batch with a distance penalty.

    Args:
        surrogate: Current model.
        designs: Candidate parameter dicts.
        n: Batch size.
        length: Distance scale of the penalty (scaled feature units).

    Returns:
        ``(indices, scores)``: chosen candidate indices in pick order and the
        unpenalised scores of all candidates.

    """
    score = acquisition_scores(surrogate, designs)
    x = encode(designs)
    work = score.copy()
    chosen: list[int] = []
    for _ in range(min(n, len(designs))):
        k = int(np.argmax(work))
        chosen.append(k)
        d = np.linalg.norm(x - x[k], axis=1)
        work = work * (1 - np.exp(-((d / length) ** 2)))
        work[chosen] = -np.inf
    return chosen, score
