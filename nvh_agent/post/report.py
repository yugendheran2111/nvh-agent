"""Self-contained HTML report (Jinja2) for a variant compared with a baseline.

Three layers, so the rendering can be tested without the solver:

- :func:`run_summary` / :func:`build_context`: pure, turn run results,
  tracking pairs and target results into a plain dict;
- :func:`render_report`: pure, dict -> HTML string (images are embedded as
  base64 ``data:`` URIs, no external files);
- :func:`make_report`: I/O, loads runs, renders images and writes the file.

Units in the report: Hz, kg, mm, s; effective mass in % of part mass.
"""

import base64
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from nvh_agent.post.mac import ModePair
from nvh_agent.post.run_data import RunModes
from nvh_agent.post.targets import TargetEvaluation, part_mass_kg
from nvh_agent.solver.modal import RunResult

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATE = "report.html.j2"
_MIME = {".png": "image/png", ".gif": "image/gif"}


def data_uri(path: str | Path) -> str:
    """Return a file as a base64 ``data:`` URI (PNG or GIF)."""
    path = Path(path)
    mime = _MIME[path.suffix.lower()]
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def run_summary(run: RunResult, name: str, n_modes: int = 6) -> dict[str, Any]:
    """Collect the report fields of one run.

    Args:
        run: Run result (with ``mode_labels`` if labelled).
        name: Display name of the design.
        n_modes: Modes listed in the frequency table.

    Returns:
        Plain dict: design, mass, mesh, solver and mode rows.

    """
    meta = run.meta
    labels = {lab["mode"]: lab for lab in run.mode_labels}
    rows = []
    for k, f in enumerate(run.frequencies[:n_modes], start=1):
        lab = labels.get(k, {})
        rows.append(
            {
                "mode": k,
                "hz": f,
                "label": lab.get("label", "-"),
                "description": lab.get("description", ""),
                "eff": lab.get("eff_mass_pct"),
                "cum": lab.get("cum_eff_mass_pct"),
            }
        )
    return {
        "name": name,
        "run_id": run.run_id,
        "status": run.status,
        "design": dict(meta.get("design", {})),
        "mass_kg": part_mass_kg(run),
        "mass_cad_kg": None if run.mass_expected_t is None else 1000.0 * run.mass_expected_t,
        "mass_rel_error_pct": None if run.mass_rel_error is None else 100.0 * run.mass_rel_error,
        "mesh": {
            "element_type": meta.get("element_type"),
            "element_size_mm": meta.get("element_size_mm"),
            "refinement": meta.get("refinement"),
            "n_nodes": meta.get("n_nodes"),
            "n_elements": meta.get("n_elements"),
            "fixed_nset": meta.get("fixed_nset"),
        },
        "solver": {
            "wall_time_s": run.wall_time_s,
            "threads": run.threads,
            "n_modes": run.n_modes,
        },
        "modes": rows,
    }


def build_context(
    baseline: RunResult,
    variant: RunResult,
    names: tuple[str, str],
    pairs: Sequence[ModePair],
    evaluation: TargetEvaluation,
    targets: dict[str, Any],
    images: dict[str, Any],
    n_modes: int = 6,
    title: str = "NVH modal report",
) -> dict[str, Any]:
    """Assemble the template context.

    Args:
        baseline: Baseline run.
        variant: Evaluated variant run.
        names: Display names (baseline, variant).
        pairs: Mode tracking pairs (baseline -> variant).
        evaluation: Target evaluation of the variant.
        targets: The target dict as given.
        images: ``data:`` URIs: ``mac``, ``bars``, optional ``gif`` and
            ``baseline_modes`` / ``variant_modes`` (lists of
            ``{"mode", "caption", "src"}``).
        n_modes: Modes in the tables.
        title: Report title.

    Returns:
        The context dict for :func:`render_report`.

    """
    base, var = run_summary(baseline, names[0], n_modes), run_summary(variant, names[1], n_modes)
    keys = list(dict.fromkeys([*base["design"], *var["design"]]))
    design_rows = [
        {
            "name": k,
            "baseline": base["design"].get(k),
            "variant": var["design"].get(k),
            "changed": base["design"].get(k) != var["design"].get(k),
        }
        for k in keys
    ]
    return {
        "title": title,
        "date": date.today().isoformat(),
        "baseline": base,
        "variant": var,
        "design_rows": design_rows,
        "pairs": [p.to_dict() for p in pairs],
        "n_switched": sum(p.switched for p in pairs),
        "n_poor": sum(not p.good for p in pairs),
        "evaluation": evaluation.to_dict(),
        "targets_json": json.dumps(targets),
        "images": {
            "baseline_modes": [],
            "variant_modes": [],
            "gif": None,
            "mac": None,
            "bars": None,
            **images,
        },
    }


def render_report(context: dict[str, Any]) -> str:
    """Render the HTML report from a context dict (no file or solver access)."""
    env = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return env.get_template(TEMPLATE).render(**context)


def make_report(
    baseline_dir: str | Path,
    variant_dir: str | Path,
    names: tuple[str, str],
    targets: dict[str, Any],
    out_dir: str | Path,
    n_modes: int = 6,
    gif_mode: int | None = 1,
) -> dict[str, Any]:
    """Label, compare, evaluate and write ``report.html`` plus its images.

    Args:
        baseline_dir: Run folder of the baseline.
        variant_dir: Run folder of the variant.
        names: Display names (baseline, variant).
        targets: Target dict for :func:`evaluate_targets`.
        out_dir: Output folder (``report.html``, ``img/``, ``summary.json``).
        n_modes: Modes compared and plotted.
        gif_mode: Baseline mode animated as GIF (None: no GIF).

    Returns:
        Summary dict (also written to ``summary.json``): labels, MAC
        matrix, pairs, target evaluation and file paths.

    """
    from nvh_agent.post.mac import mac_matrix, plot_mac_heatmap, sample_shapes, sensor_grid
    from nvh_agent.post.mac import track_modes as _track
    from nvh_agent.post.mode_plots import (
        plot_frequency_bars,
        render_mode_gif,
        render_mode_shape,
    )
    from nvh_agent.post.modes import label_modes
    from nvh_agent.post.run_data import load_run_modes, save_run
    from nvh_agent.post.targets import evaluate_targets

    out_dir = Path(out_dir)
    img = out_dir / "img"
    img.mkdir(parents=True, exist_ok=True)
    loaded = [load_run_modes(baseline_dir), load_run_modes(variant_dir)]
    for m in loaded:
        m.result.mode_labels = [lab.to_dict() for lab in label_modes(m)]
        save_run(m.result)
    base, var = loaded
    sampled = []
    for m in loaded:
        shapes, valid = sample_shapes(m, sensor_grid(m.design).points)
        if not valid.all():
            raise ValueError(f"{m.result.run_id}: {int((~valid).sum())} sensor points outside")
        sampled.append(shapes[:n_modes])
    mac = mac_matrix(*sampled)
    pairs = _track(mac, base.frequencies[:n_modes], var.frequencies[:n_modes])
    evaluation = evaluate_targets(var.result, targets, baseline=base.result)

    def tick(m: RunModes, k: int) -> str:
        return f"{k + 1} {m.result.mode_labels[k]['label']} ({m.frequencies[k]:.0f})"

    files: dict[str, Any] = {
        "mac": plot_mac_heatmap(
            mac,
            img / "mac.png",
            [tick(base, k) for k in range(n_modes)],
            [tick(var, k) for k in range(n_modes)],
            f"MAC, virtual sensor grid\n{names[0]} (rows) vs {names[1]} (columns)",
            pairs,
            xlabel=f"{names[1]} mode, label (Hz)",
            ylabel=f"{names[0]} mode, label (Hz)",
        ),
        "bars": plot_frequency_bars(
            list(names),
            [base.frequencies, var.frequencies],
            img / "frequencies.png",
            "Natural frequencies f1-f6 [Hz]",
            n_modes=n_modes,
        ),
    }
    images: dict[str, Any] = {"mac": data_uri(files["mac"]), "bars": data_uri(files["bars"])}
    for key, m, name in (("baseline_modes", base, names[0]), ("variant_modes", var, names[1])):
        images[key] = []
        for k in range(n_modes):
            lab = m.result.mode_labels[k]
            cap = f"{name}  mode {k + 1}: {m.frequencies[k]:.1f} Hz  {lab['label']}"
            png = render_mode_shape(m, k + 1, img / f"{name}_mode{k + 1}.png", cap)
            images[key].append({"mode": k + 1, "caption": cap, "src": data_uri(png)})
    if gif_mode is not None:
        cap = f"{names[0]}  mode {gif_mode}: {base.frequencies[gif_mode - 1]:.1f} Hz"
        files["gif"] = render_mode_gif(base, gif_mode, img / f"{names[0]}_mode{gif_mode}.gif", cap)
        images["gif"] = data_uri(files["gif"])
    context = build_context(
        base.result, var.result, names, pairs, evaluation, targets, images, n_modes=n_modes
    )
    html = out_dir / "report.html"
    html.write_text(render_report(context), encoding="utf-8")
    summary = {
        "baseline": {
            "name": names[0],
            "run_id": base.result.run_id,
            "mode_labels": base.result.mode_labels[:n_modes],
        },
        "variant": {
            "name": names[1],
            "run_id": var.result.run_id,
            "mode_labels": var.result.mode_labels[:n_modes],
        },
        "mac": mac.tolist(),
        "mac_diagonal": [float(mac[k, k]) for k in range(min(mac.shape))],
        "pairs": [p.to_dict() for p in pairs],
        "targets": targets,
        "evaluation": evaluation.to_dict(),
        "files": {k: str(v) for k, v in {**files, "html": html}.items()},
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary
