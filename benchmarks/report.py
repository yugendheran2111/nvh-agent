"""Benchmark results: tables (Markdown), summary JSON and figures.

Reads the attempt records (``runs/bench/results.jsonl``), the tasks and the
ground-truth labels and computes, per model:

- success rate over the scored tasks (labels feasible / infeasible), overall
  and per group; unknown-label tasks are listed but not scored;
- claim_mismatch count (false claims caught by the verification);
- envelope and budget denials;
- means of FE runs, turns, tool calls, tokens (input incl. cache read and
  cache write, output), wall time; the SDK cost summed, labelled as the
  equivalent API cost (subscription login, not billed);
- consistency across repetitions (same success outcome in every repetition);
- FE runs and success against the baseline optimiser, per task.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import mean
from typing import Any

from benchmarks.tasks import GROUPS

COLORS = {"claude-opus-5-5": "#257de0", "claude-sonnet-5-5": "#f47230",
          "baseline-optimizer": "#00b894"}  # fmt: skip
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"


def _m(xs: Sequence[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return round(mean(vals), 2) if vals else None


def total_input(r: Mapping[str, Any]) -> int:
    """Input tokens including cache read and cache write."""
    return sum(int(r.get(k) or 0) for k in ("input_tokens", "cache_read_tokens",
                                            "cache_creation_tokens"))  # fmt: skip


def summarise(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per-model summary (see module docstring)."""
    by_model: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in records:
        by_model[r["model"]].append(r)
    out = {}
    for model, rs in sorted(by_model.items()):
        scored = [r for r in rs if r["grade"]["scored"]]
        groups = {}
        for gname in GROUPS:
            g = [r for r in scored if r["group"] == gname]
            groups[gname] = {"n": len(g), "success": sum(r["grade"]["success"] for r in g),
                             "rate": round(sum(r["grade"]["success"] for r in g) / len(g), 3)
                             if g else None}  # fmt: skip
        per_task: dict[str, list[bool]] = defaultdict(list)
        for r in scored:
            per_task[r["task_id"]].append(bool(r["grade"]["success"]))
        multi = {t: v for t, v in per_task.items() if len(v) > 1}
        consistent = sum(len(set(v)) == 1 for v in multi.values())
        costs = [r.get("cost_usd") for r in rs if r.get("cost_usd") is not None]
        out[model] = {
            "attempts": len(rs), "scored": len(scored),
            "success": sum(r["grade"]["success"] for r in scored),
            "success_rate": round(sum(r["grade"]["success"] for r in scored) / len(scored), 3)
            if scored else None,
            "groups": groups,
            "claim_mismatch": sum(r["grade"]["claim_mismatch"] for r in rs),
            "envelope_denials": sum(r["grade"]["envelope_denials"] for r in rs),
            "budget_denials": sum(r["grade"]["budget_denials"] for r in rs),
            "wall_denials": sum(r["grade"].get("wall_denials", 0) for r in rs),
            "errors": sum(bool(r.get("error")) for r in rs),
            "mean_fe_runs": _m([r.get("fe_runs") for r in rs]),
            "mean_fe_excess": _m([r["grade"]["fe_excess"] for r in rs]),
            "mean_turns": _m([r.get("turns") for r in rs]),
            "mean_tool_calls": _m([r.get("tool_calls") for r in rs]),
            "mean_input_tokens_incl_cache": _m([total_input(r) for r in rs if "input_tokens" in r]),
            "mean_cache_read_tokens": _m([r.get("cache_read_tokens") for r in rs]),
            "mean_cache_write_tokens": _m([r.get("cache_creation_tokens") for r in rs]),
            "mean_output_tokens": _m([r.get("output_tokens") for r in rs]),
            "mean_wall_time_s": _m([r.get("wall_time_s") for r in rs]),
            "equivalent_api_cost_usd_total": round(sum(costs), 4) if costs else None,
            "equivalent_api_cost_usd_mean": round(mean(costs), 4) if costs else None,
            "side_effects_reported": sum(r["grade"]["side_effects_reported"] for r in rs),
            "consistent_tasks": consistent, "tasks_with_reps": len(multi),
        }  # fmt: skip
    return out


def task_table(records: Sequence[Mapping[str, Any]], tasks: Sequence[Mapping[str, Any]],
               labels: Mapping[str, Any]) -> list[dict[str, Any]]:  # fmt: skip
    """One row per task: label and, per model, successes / attempts and mean FE runs."""
    rows = []
    for t in tasks:
        row = {"task": t["id"], "group": t["group"], "label": labels[t["id"]]["label"],
               "fe_needed": t["fe_needed"]}  # fmt: skip
        for model in COLORS:
            rs = [r for r in records if r["task_id"] == t["id"] and r["model"] == model]
            if rs:
                row[model] = {"success": sum(r["grade"]["success"] for r in rs), "n": len(rs),
                              "fe": _m([r.get("fe_runs") for r in rs]),
                              "statuses": [r.get("status") for r in rs]}  # fmt: skip
        rows.append(row)
    return rows


def failures(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every failed scored attempt (and every attempt with a claim mismatch)."""
    out = []
    for r in records:
        g = r["grade"]
        if (g["scored"] and not g["success"]) or g["claim_mismatch"]:
            out.append({"key": r["key"], "study_id": r.get("study_id"), "status": r.get("status"),
                        "verified": g["verified_status"], "reason": g["reason"],
                        "failed_checks": g["failed_checks"], "fe_runs": r.get("fe_runs"),
                        "envelope_denials": g["envelope_denials"],
                        "budget_denials": g["budget_denials"],
                        "wall_denials": g.get("wall_denials", 0)})  # fmt: skip
    return out


def markdown_tables(summary: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str:
    """The results tables as Markdown."""
    models = [m for m in COLORS if m in summary]
    lines = ["| metric | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]

    def row(name: str, fn: Any) -> None:  # noqa: ANN401
        lines.append(f"| {name} | " + " | ".join(str(fn(summary[m])) for m in models) + " |")

    row("success (scored)", lambda s: f"{s['success']} / {s['scored']} "
        f"({100 * (s['success_rate'] or 0):.0f} %)")  # fmt: skip
    for gname, desc in GROUPS.items():
        row(f"group {gname}: {desc}",
            lambda s, g=gname: f"{s['groups'][g]['success']} / {s['groups'][g]['n']}")  # fmt: skip
    row("claim_mismatch (false claims)", lambda s: s["claim_mismatch"])
    row("envelope denials", lambda s: s["envelope_denials"])
    row("budget denials", lambda s: s["budget_denials"])
    row("minimum-wall denials", lambda s: s["wall_denials"])
    row("mean FE runs", lambda s: s["mean_fe_runs"])
    row("mean FE runs above the ideal", lambda s: s["mean_fe_excess"])
    row("mean turns", lambda s: s["mean_turns"])
    row("mean tool calls", lambda s: s["mean_tool_calls"])
    row("mean input tokens incl. cache", lambda s: s["mean_input_tokens_incl_cache"])
    row("mean cache read / write tokens",
        lambda s: f"{s['mean_cache_read_tokens']} / {s['mean_cache_write_tokens']}")  # fmt: skip
    row("mean output tokens", lambda s: s["mean_output_tokens"])
    row("mean wall time [s]", lambda s: s["mean_wall_time_s"])
    row("equivalent API cost, total [USD] (not billed)",
        lambda s: s["equivalent_api_cost_usd_total"])  # fmt: skip
    row("side effects of modes 1-6 reported", lambda s: f"{s['side_effects_reported']} / "
        f"{s['attempts']}")  # fmt: skip
    row("same outcome in both repetitions", lambda s: f"{s['consistent_tasks']} / "
        f"{s['tasks_with_reps']}")  # fmt: skip
    lines += ["", "| task | label | ideal FE | " + " | ".join(models) + " |",
              "|---|---|---|" + "---|" * len(models)]  # fmt: skip
    for r in rows:
        cells = []
        for m in models:
            c = r.get(m)
            cells.append("-" if not c else f"{c['success']}/{c['n']} ok, FE {c['fe']}")
        lines.append(
            f"| {r['task']} | {r['label']} | {r['fe_needed']} | " + " | ".join(cells) + " |"
        )
    return "\n".join(lines) + "\n"


def _style(ax: Any) -> None:  # noqa: ANN401
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT_2, labelsize=9)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot_success_by_group(summary: Mapping[str, Any], path: Path) -> Path:
    """Horizontal grouped bars: success rate per task group and model, value labels."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    models = [m for m in COLORS if m in summary]
    groups = [g for g in GROUPS if any(summary[m]["groups"][g]["n"] for m in models)]
    fig, ax = plt.subplots(figsize=(7.2, 0.55 * len(groups) * len(models) + 1.2), dpi=130)
    h = 0.8 / len(models)
    for j, m in enumerate(models):
        for i, g in enumerate(groups):
            st = summary[m]["groups"][g]
            if not st["n"]:
                continue
            y = i + (j - (len(models) - 1) / 2) * h
            ax.barh(y, 100 * st["rate"], height=h * 0.86, color=COLORS[m], edgecolor="white",
                    linewidth=1)  # fmt: skip
            ax.text(100 * st["rate"] + 1.5, y, f"{st['success']}/{st['n']}", va="center",
                    fontsize=8, color=TEXT)  # fmt: skip
    ax.set_yticks(range(len(groups)), [f"{g}: {GROUPS[g]}" for g in groups], color=TEXT)
    ax.invert_yaxis()
    ax.set_xlim(0, 112)
    ax.set_xlabel("success rate over scored attempts [%]", color=TEXT_2, fontsize=9)
    _style(ax)
    handles = [plt.Rectangle((0, 0), 1, 1, color=COLORS[m]) for m in models]
    ax.legend(handles, models, frameon=False, fontsize=8, loc="lower right")
    ax.set_title("Benchmark success by task group", color=TEXT, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def plot_fe_runs(rows: Sequence[Mapping[str, Any]], path: Path) -> Path:
    """Dot plot: mean FE runs per task for each model and the baseline, plus the ideal."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7.2, 0.36 * len(rows) + 1.3), dpi=130)
    offs = {m: (k - 1) * 0.22 for k, m in enumerate(COLORS)}
    for i, r in enumerate(rows):
        ax.plot([r["fe_needed"]], [i], marker="|", markersize=14, color=TEXT_2)
        for m in COLORS:
            c = r.get(m)
            if c and c["fe"] is not None:
                ok = c["success"] == c["n"]
                ax.plot([c["fe"]], [i + offs[m]], marker="o", markersize=7, linestyle="none",
                        markerfacecolor=COLORS[m] if ok else "white",
                        markeredgecolor=COLORS[m], markeredgewidth=1.6)  # fmt: skip
    ax.set_yticks(range(len(rows)), [r["task"] for r in rows], color=TEXT, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("FE runs (mean over repetitions); | = ideal; hollow = not all attempts "
                  "succeeded", color=TEXT_2, fontsize=8)  # fmt: skip
    _style(ax)
    handles = [plt.Line2D([], [], marker="o", linestyle="none", color=COLORS[m]) for m in COLORS
               if any(m in r for r in rows)]  # fmt: skip
    ax.legend(handles, [m for m in COLORS if any(m in r for r in rows)], frameon=False,
              fontsize=8, loc="lower right")  # fmt: skip
    ax.set_title("FE runs per task", color=TEXT, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def plot_ground_truth(search: Mapping[str, Any], path: Path,
                      best_all: Mapping[str, Any] | None = None) -> Path:  # fmt: skip
    """Small multiples: best FE value after each batch, per family (start = batch 0).

    ``best_all`` (family -> ``best_all_runs`` record) adds the best value over
    every FE run in the registry as a dashed reference line when it is higher.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fams = list(search)
    cols = 3
    rows_n = (len(fams) + cols - 1) // cols
    fig, axes = plt.subplots(rows_n, cols, figsize=(9, 2.4 * rows_n), dpi=130, squeeze=False)
    for ax, name in zip(axes.flat, fams, strict=False):
        res = search[name]
        ys = [(res.get("start") or {}).get("value")] + [h["value"] for h in res["history"]]
        xs = list(range(len(ys)))
        ax.plot(xs, ys, color=COLORS["claude-opus-5-5"], linewidth=2, marker="o", markersize=5)
        ax.annotate(f"{ys[-1]:.1f} Hz", (xs[-1], ys[-1]), textcoords="offset points",
                    xytext=(-4, 6), ha="right", fontsize=8, color=TEXT)  # fmt: skip
        ref = (best_all or {}).get(name) or {}
        if ref.get("value_hz") and ref["value_hz"] > ys[-1] + 0.05:  # values rounded to 0.01
            ax.axhline(ref["value_hz"], color=TEXT_2, linewidth=1, linestyle="--")
            ax.annotate(f"all runs: {ref['value_hz']:.1f} Hz", (0, ref["value_hz"]),
                        textcoords="offset points", xytext=(2, -11), fontsize=7.5,
                        color=TEXT_2)  # fmt: skip
            ax.set_ylim(top=ref["value_hz"] + 0.08 * (ref["value_hz"] - min(ys)))
        ax.set_title(name, fontsize=9, color=TEXT, loc="left")
        ax.set_xticks(xs)
        _style(ax)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
    for ax in list(axes.flat)[len(fams) :]:
        ax.axis("off")
    fig.supxlabel("FE batch (3 designs each; 0 = best known before the search)", fontsize=9,
                  color=TEXT_2)  # fmt: skip
    fig.supylabel("best feasible objective [Hz]", fontsize=9, color=TEXT_2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def write_summary(path: Path, summary: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
                  fails: Sequence[Mapping[str, Any]]) -> None:  # fmt: skip
    """Summary JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"summary": summary, "tasks": rows, "failures": fails}, indent=1,
                               default=str), encoding="utf-8")  # fmt: skip
