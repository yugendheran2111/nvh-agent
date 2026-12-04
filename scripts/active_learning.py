"""Active learning inside the packaging envelope: 3 rounds x 15 FE runs (resumable).

    python scripts/active_learning.py --rounds 3 --batch 15 --jobs 3 --threads 2

Round r (1..rounds):

1. Acquire: the round-r model (round 1: models/surrogate-v1) scores 20000
   valid envelope candidates (base_length, base_width, web_height,
   hole_count, hole_diameter at default) by predicted uncertainty; a greedy
   batch with a distance penalty is picked (nvh_agent.surrogate.active).
   Saved to runs/surrogate/al_round<r>.json.
2. Run the batch through CAD -> mesh -> ccx with the DOE runner (set "al",
   point ids al-000 .. al-044, DuckDB registry).
3. Record the model's error on the new batch *before* it is added (a true
   out-of-sample test inside the envelope).
4. Retrain on train + al (5-fold CV selection as in train_surrogate.py).
   Rounds < last: runs/surrogate/models/surrogate-al<r>; last round:
   models/surrogate-v2 (made current).

History: runs/surrogate/active_learning.json (also stored in the v2 meta).
The hold-out set is not touched.
"""

import argparse
import json
import os
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "surrogate"
AL_MODELS = OUT / "models"


def main() -> None:
    """Run the rounds."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)  # fmt: skip
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--batch", type=int, default=15)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--start-model", default="surrogate-v1")
    parser.add_argument("--final-name", default="surrogate-v2")
    args = parser.parse_args()

    os.environ.setdefault("NVH_REGISTRY_BACKEND", "duckdb")
    import numpy as np

    from nvh_agent.data.campaign import Task, pending_tasks, run_tasks
    from nvh_agent.data.doe import ELEMENT_SIZE
    from nvh_agent.surrogate import dataset, store
    from nvh_agent.surrogate.active import select_batch
    from nvh_agent.surrogate.models import metrics
    from nvh_agent.surrogate.search import ENVELOPE_FIXED, SEED, candidates
    from nvh_agent.surrogate.workflow import train_and_save

    OUT.mkdir(parents=True, exist_ok=True)
    log = (OUT / "active_learning.log").open("a", encoding="utf-8")

    def say(line: str) -> None:
        print(line, flush=True)
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        log.flush()

    hist_path = OUT / "active_learning.json"
    history = json.loads(hist_path.read_text()) if hist_path.is_file() else {"rounds": []}
    done_rounds = {r["round"] for r in history["rounds"]}
    model_name, model_root = args.start_model, store.models_dir()
    labels = store.read_meta(model_name, model_root)["labels"]
    for r in range(1, args.rounds + 1):
        last = r == args.rounds
        new_name = args.final_name if last else f"surrogate-al{r}"
        new_root = store.models_dir() if last else AL_MODELS
        if r in done_rounds:
            say(f"round {r} already done -> {new_name}")
            model_name, model_root = new_name, new_root
            continue
        t0 = time.time()
        sur = store.load_surrogate(model_name, model_root)
        rfile = OUT / f"al_round{r}.json"
        if rfile.is_file():
            batch = json.loads(rfile.read_text())
        else:
            cands = candidates(ENVELOPE_FIXED, seed=SEED + r)
            idx, score = select_batch(sur, cands, args.batch)
            pts = [cands[i] for i in idx]
            first = args.batch * (r - 1)
            batch = {
                "round": r,
                "model": model_name,
                "n_candidates_valid": len(cands),
                "score_candidates": {
                    "mean": float(score.mean()),
                    "p95": float(np.quantile(score, 0.95)),
                    "max": float(score.max()),
                },
                "points": [
                    {
                        "point_id": f"al-{first + k:03d}",
                        "index": first + k,
                        "params": p,
                        "score": float(score[i]),
                    }
                    for k, (i, p) in enumerate(zip(idx, pts, strict=True))
                ],
            }
            rfile.write_text(json.dumps(batch, indent=1))
        say(f"round {r}: model {model_name}; acquiring {len(batch['points'])} points "
            f"(mean ln-sigma of batch {np.mean([p['score'] for p in batch['points']]):.4f}, "
            f"of all candidates {batch['score_candidates']['mean']:.4f})")  # fmt: skip
        tasks = [Task("al", p["index"], p["params"]) for p in batch["points"]]
        todo = pending_tasks(tasks)
        if todo:
            res = run_tasks(todo, jobs=args.jobs, threads=args.threads, keep_frd=False,
                            element_size_mm=ELEMENT_SIZE, n_modes=10, progress=say)  # fmt: skip
            say(f"round {r}: {res['n_ok']} ok, {res['n_failed']} failed in {res['wall_s']:.0f} s")
        df_all = dataset.load_set("al", labels)
        new_ids = {p["point_id"] for p in batch["points"]}
        new = df_all[df_all["point_id"].isin(new_ids)].reset_index(drop=True)
        pred = sur.predict(new[list(sur.meta["feature_schema"]["params"])].to_dict("records"))
        pre = {}
        for j, o in enumerate(sur.outputs):
            m = metrics(new[o].to_numpy(float), pred.median[:, j], pred.lo[:, j], pred.hi[:, j])
            pre[o] = {k: round(v, 4) for k, v in m.items()}
        say(
            f"round {r}: error of {model_name} on the new batch before retraining: "
            + ", ".join(f"{o} {pre[o]['mape_pct']:.2f} %" for o in ("f1", "f3", "web_mode", "mass"))
        )
        _new_sur, report = train_and_save(
            new_name, ("train", "al"), root=new_root, make_current=last, labels=labels,
            progress=say,
        )  # fmt: skip
        entry = {
            "round": r,
            "acquired_with": model_name,
            "trained_model": new_name,
            "n_new_ok": len(new),
            "n_failed": len(batch["points"]) - len(new),
            "n_per_set": report["n_per_set"],
            "new_batch_error_before_retrain": pre,
            "cv_metrics_chosen": {
                o: report["cv_metrics"][report["chosen"][o]][o] for o in report["chosen"]
            },
            "cv_metrics_al_rows": report.get("cv_metrics_al_rows"),
            "chosen": report["chosen"],
            "wall_s": round(time.time() - t0, 1),
        }
        history["rounds"].append(entry)
        hist_path.write_text(json.dumps(history, indent=1))
        model_name, model_root = new_name, new_root
    meta = store.read_meta(args.final_name)
    meta["active_learning"] = history
    store.write_meta(store.models_dir() / args.final_name, meta)
    say("active learning finished")
    log.close()


if __name__ == "__main__":
    main()
