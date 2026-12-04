"""Surrogate model families: Gaussian process, MLP ensemble, gradient boosting.

All families share one interface on scaled features ``X`` (``[n, d]``, see
:mod:`nvh_agent.surrogate.features`) and log-transformed outputs ``Y``
(``[n, k]``, ln of Hz or kg; NaN where an output is missing):

- ``fit(X, Y)``
- ``predict(X) -> (mu, lo, hi)``: ln-space median and 95 % interval
  bounds, each ``[m, k]``. Back-transform with ``exp``.

Families:

- :class:`GpModel`: one scikit-learn ``GaussianProcessRegressor`` per output,
  kernel ``C * Matern(nu=2.5, ARD length scales) + White``, normalised
  targets. Interval = predictive mean +- 1.96 sd (noise included).
  :meth:`GpModel.length_scales` returns the learned per-feature length
  scales (short = sensitive).
- :class:`MlpEnsemble`: 5 PyTorch MLPs (CPU) from different seeds, one
  multi-output network each (masked MSE for missing outputs), early stopping
  on a held-back 20 % of the training data. Interval: mean +- 1.96 sd, with
  variance = ensemble spread + the members' mean validation MSE.
- :class:`HgbModel`: scikit-learn ``HistGradientBoostingRegressor`` per output
  (squared error) plus 2.5 % / 97.5 % quantile models for the interval.
"""

from __future__ import annotations

import warnings
from typing import Any, Protocol

import numpy as np

Z95 = 1.959964


class Model(Protocol):
    """Common interface of the model families."""

    family: str

    def fit(self, X: np.ndarray, Y: np.ndarray) -> Model:  # noqa: N803 - ML convention
        """Fit on features ``[n, d]`` and ln outputs ``[n, k]`` (NaN = missing)."""

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # noqa: N803
        """ln-space median, lower and upper 95 % bound, each ``[m, k]``."""


class MeanModel:
    """Baseline: predicts the training mean of every output (no interval width)."""

    family = "mean"

    def fit(self, X: np.ndarray, Y: np.ndarray) -> MeanModel:  # noqa: N803
        """Store the column means (ignoring NaN)."""
        self.mean_ = np.nanmean(Y, axis=0)
        self.sd_ = np.nanstd(Y, axis=0)
        return self

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # noqa: N803
        """Training mean +- 1.96 training sd for every row."""
        mu = np.tile(self.mean_, (len(X), 1))
        return mu, mu - Z95 * self.sd_, mu + Z95 * self.sd_


class GpModel:
    """Independent ARD Matern-2.5 Gaussian processes, one per output.

    Args:
        n_restarts: Extra random restarts of the marginal-likelihood optimiser.
        seed: Seed of the restarts.

    """

    family = "gp"

    def __init__(self, n_restarts: int = 2, seed: int = 0) -> None:
        """Store hyper-parameters."""
        self.n_restarts = n_restarts
        self.seed = seed
        self.models_: list[Any] = []

    def fit(self, X: np.ndarray, Y: np.ndarray) -> GpModel:  # noqa: N803
        """Fit one GP per output column on its non-missing rows."""
        from sklearn.exceptions import ConvergenceWarning
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel

        d = X.shape[1]
        self.models_ = []
        for j in range(Y.shape[1]):
            ok = np.isfinite(Y[:, j])
            kernel = ConstantKernel(1.0, (1e-2, 1e2)) * Matern(
                length_scale=np.full(d, 0.5), length_scale_bounds=(1e-2, 1e3), nu=2.5
            ) + WhiteKernel(1e-3, (1e-8, 1e-1))
            gp = GaussianProcessRegressor(
                kernel=kernel,
                normalize_y=True,
                n_restarts_optimizer=self.n_restarts,
                random_state=self.seed,
            )
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ConvergenceWarning)
                gp.fit(X[ok], Y[ok, j])
            self.models_.append(gp)
        return self

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # noqa: N803
        """Predictive mean +- 1.96 sd per output (ln space)."""
        mus, sds = [], []
        for gp in self.models_:
            mu, sd = gp.predict(X, return_std=True)
            mus.append(mu)
            sds.append(sd)
        mu, sd = np.column_stack(mus), np.column_stack(sds)
        return mu, mu - Z95 * sd, mu + Z95 * sd

    def length_scales(self) -> np.ndarray:
        """Learned ARD length scales ``[k, d]`` (scaled-feature units)."""
        return np.array([gp.kernel_.k1.k2.length_scale for gp in self.models_])


class MlpEnsemble:
    """Ensemble of small multi-output PyTorch MLPs with early stopping.

    Args:
        n_members: Ensemble size (one seed each).
        hidden: Width of the two hidden layers.
        max_epochs: Upper limit of full-batch epochs.
        patience: Early-stopping patience in epochs.
        lr: Adam learning rate.
        weight_decay: AdamW weight decay.
        val_frac: Share of the training rows held back for early stopping.
        seed: Base seed (member i uses ``seed + i``).

    """

    family = "mlp"

    def __init__(
        self,
        n_members: int = 5,
        hidden: int = 64,
        max_epochs: int = 4000,
        patience: int = 300,
        lr: float = 3e-3,
        weight_decay: float = 1e-4,
        val_frac: float = 0.2,
        seed: int = 0,
    ) -> None:
        """Store hyper-parameters."""
        self.n_members = n_members
        self.hidden = hidden
        self.max_epochs = max_epochs
        self.patience = patience
        self.lr = lr
        self.weight_decay = weight_decay
        self.val_frac = val_frac
        self.seed = seed
        self.states_: list[dict[str, Any]] = []
        self.val_mse_: np.ndarray | None = None

    def _net(self, d: int, k: int) -> Any:  # noqa: ANN401 - torch module
        import torch

        h = self.hidden
        return torch.nn.Sequential(
            torch.nn.Linear(d, h),
            torch.nn.SiLU(),
            torch.nn.Linear(h, h),
            torch.nn.SiLU(),
            torch.nn.Linear(h, k),
        )

    def fit(self, X: np.ndarray, Y: np.ndarray) -> MlpEnsemble:  # noqa: N803
        """Train the members (standardised targets, masked MSE, early stopping)."""
        import torch

        torch.set_num_threads(4)
        self.d_, self.k_ = X.shape[1], Y.shape[1]
        self.y_mean_ = np.nanmean(Y, axis=0)
        self.y_sd_ = np.nanstd(Y, axis=0) + 1e-12
        z = (Y - self.y_mean_) / self.y_sd_
        mask = np.isfinite(z)
        z = np.where(mask, z, 0.0)
        self.states_, val_mse = [], []
        for i in range(self.n_members):
            rng = np.random.default_rng(self.seed + i)
            perm = rng.permutation(len(X))
            n_val = max(1, round(self.val_frac * len(X)))
            iv, it = perm[:n_val], perm[n_val:]
            torch.manual_seed(self.seed + i)
            net = self._net(self.d_, self.k_)
            opt = torch.optim.AdamW(net.parameters(), lr=self.lr, weight_decay=self.weight_decay)
            xt, yt, mt = (torch.tensor(a[it], dtype=torch.float32) for a in (X, z, mask))
            xv, yv, mv = (torch.tensor(a[iv], dtype=torch.float32) for a in (X, z, mask))
            best, best_state, best_cols, wait = np.inf, None, None, 0
            for _epoch in range(self.max_epochs):
                net.train()
                opt.zero_grad()
                loss = (((net(xt) - yt) ** 2) * mt).sum() / mt.sum()
                loss.backward()
                opt.step()
                net.eval()
                with torch.no_grad():
                    err = ((net(xv) - yv) ** 2) * mv
                    v = float(err.sum() / mv.sum())
                if v < best - 1e-7:
                    best, wait = v, 0
                    best_state = {k: t.detach().clone() for k, t in net.state_dict().items()}
                    best_cols = (err.sum(0) / mv.sum(0).clamp(min=1)).numpy()
                else:
                    wait += 1
                    if wait >= self.patience:
                        break
            self.states_.append({k: t.numpy() for k, t in best_state.items()})
            val_mse.append(best_cols)
        self.val_mse_ = np.mean(val_mse, axis=0)
        return self

    def _member_predictions(self, X: np.ndarray) -> np.ndarray:  # noqa: N803
        """Standardised predictions ``[members, m, k]``."""
        import torch

        out = []
        for state in self.states_:
            net = self._net(self.d_, self.k_)
            net.load_state_dict({k: torch.tensor(v) for k, v in state.items()})
            net.eval()
            with torch.no_grad():
                out.append(net(torch.tensor(X, dtype=torch.float32)).numpy())
        return np.array(out, dtype=float)

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # noqa: N803
        """Ensemble mean +- 1.96 sd (spread + validation error), ln space."""
        z = self._member_predictions(X)
        var = z.var(axis=0) + self.val_mse_
        mu = z.mean(axis=0) * self.y_sd_ + self.y_mean_
        sd = np.sqrt(var) * self.y_sd_
        return mu, mu - Z95 * sd, mu + Z95 * sd


class HgbModel:
    """Histogram gradient boosting per output, with quantile models for the interval.

    Args:
        max_iter: Boosting iterations.
        learning_rate: Shrinkage.
        max_leaf_nodes: Tree size.
        min_samples_leaf: Minimum rows per leaf.
        seed: Random state.

    """

    family = "hgb"

    def __init__(
        self,
        max_iter: int = 600,
        learning_rate: float = 0.05,
        max_leaf_nodes: int = 15,
        min_samples_leaf: int = 8,
        seed: int = 0,
    ) -> None:
        """Store hyper-parameters."""
        self.kw = {
            "max_iter": max_iter,
            "learning_rate": learning_rate,
            "max_leaf_nodes": max_leaf_nodes,
            "min_samples_leaf": min_samples_leaf,
            "random_state": seed,
        }
        self.models_: list[tuple[Any, Any, Any]] = []

    def fit(self, X: np.ndarray, Y: np.ndarray) -> HgbModel:  # noqa: N803
        """Fit mean, 2.5 % and 97.5 % quantile models per output."""
        from sklearn.ensemble import HistGradientBoostingRegressor as Hgb

        self.models_ = []
        for j in range(Y.shape[1]):
            ok = np.isfinite(Y[:, j])
            x, y = X[ok], Y[ok, j]
            mid = Hgb(**self.kw).fit(x, y)
            lo = Hgb(loss="quantile", quantile=0.025, **self.kw).fit(x, y)
            hi = Hgb(loss="quantile", quantile=0.975, **self.kw).fit(x, y)
            self.models_.append((mid, lo, hi))
        return self

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # noqa: N803
        """Point prediction with the quantile interval (widened to contain it)."""
        mu = np.column_stack([m.predict(X) for m, _, _ in self.models_])
        lo = np.column_stack([m.predict(X) for _, m, _ in self.models_])
        hi = np.column_stack([m.predict(X) for _, _, m in self.models_])
        return mu, np.minimum(lo, mu), np.maximum(hi, mu)


FAMILIES: dict[str, type] = {"gp": GpModel, "mlp": MlpEnsemble, "hgb": HgbModel}


def make_model(family: str, **kwargs: Any) -> Model:  # noqa: ANN401
    """New unfitted model of a family (``gp``, ``mlp``, ``hgb`` or ``mean``)."""
    if family == "mean":
        return MeanModel()
    return FAMILIES[family](**kwargs)


def metrics(
    y: np.ndarray, pred: np.ndarray, lo: np.ndarray | None = None, hi: np.ndarray | None = None
) -> dict[str, float]:
    """Accuracy of one output in original units (rows with NaN truth are skipped).

    Args:
        y: True values (Hz or kg).
        pred: Predictions (same unit).
        lo: Lower 95 % bounds (optional).
        hi: Upper 95 % bounds (optional).

    Returns:
        ``n``, ``r2``, ``mae``, ``mape_pct``, ``max_ape_pct`` and, with bounds,
        ``coverage95`` (share of truths inside [lo, hi]) and
        ``mean_halfwidth_pct`` (mean of (hi - lo) / 2 / pred, %).

    """
    ok = np.isfinite(y)
    y, p = y[ok], pred[ok]
    ape = np.abs(p - y) / np.abs(y) * 100
    ss_res = float(((y - p) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    out = {
        "n": int(ok.sum()),
        "r2": 1 - ss_res / ss_tot if ss_tot > 0 else float("nan"),
        "mae": float(np.abs(p - y).mean()),
        "mape_pct": float(ape.mean()),
        "max_ape_pct": float(ape.max()),
    }
    if lo is not None and hi is not None:
        lo, hi = lo[ok], hi[ok]
        out["coverage95"] = float(((y >= lo) & (y <= hi)).mean())
        out["mean_halfwidth_pct"] = float(((hi - lo) / 2 / p * 100).mean())
    return out
