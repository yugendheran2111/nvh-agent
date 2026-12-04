"""Train the surrogate on the training sets (train [+ al]) and save it under models/.

    python scripts/train_surrogate.py --name surrogate-v1 --sets train --current

Steps (nvh_agent.surrogate.workflow.train_and_save): load the training frame
from the run store (never the hold-out set), 5-fold CV of GP / MLP ensemble /
gradient boosting (+ mean predictor), choose per output by CV MAPE, calibrate
the 95 % intervals on the out-of-fold predictions, fit the chosen models on
all rows, save model + meta. Writes runs/surrogate/<name>_cv.json (CV metrics
of every family, GP length scales and elasticities vs the step-7 EDA) and
runs/surrogate/<name>_oof.npz.
"""

import argparse


def main() -> None:
    """Parse arguments and train."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)  # fmt: skip
    parser.add_argument("--name", required=True)
    parser.add_argument("--sets", default="train,al", help="comma-separated training sets")
    parser.add_argument("--source", default=None, help=".duckdb file or Parquet dir")
    parser.add_argument("--current", action="store_true", help="make it the current model")
    args = parser.parse_args()

    from nvh_agent.surrogate.workflow import train_and_save

    sets = [s for s in args.sets.split(",") if s]
    _sur, report = train_and_save(args.name, sets, args.source, make_current=args.current)
    for o, v in report["sensitivity"].items():
        print(
            f"{o}: top |elasticity| {v['top_by_surrogate_elasticity']}; step 7 "
            f"{v.get('top_by_step7_ols')}; rank agreement {v.get('rank_agreement_spearman')} "
            f"(1/length scale vs step 7: {v.get('rank_agreement_lengthscale_vs_step7')})"
        )


if __name__ == "__main__":
    main()
