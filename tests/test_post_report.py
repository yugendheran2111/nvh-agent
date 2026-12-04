"""The HTML report renders from fixtures, without FE tools or solver runs."""

import re
from pathlib import Path

import pytest

from nvh_agent.cad.params import BracketParams
from nvh_agent.post.mac import ModePair
from nvh_agent.post.report import build_context, data_uri, render_report, run_summary
from nvh_agent.post.targets import evaluate_targets
from nvh_agent.solver.modal import RunResult

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def _run(run_id: str, freqs: list[float], mass_t: float, design: dict) -> RunResult:
    p = Path("x")
    labels = [
        {
            "mode": k + 1,
            "label": f"fam_{k + 1}",
            "description": f"desc {k + 1}",
            "eff_mass_pct": [1.0, 2.0, 3.0],
            "cum_eff_mass_pct": [1.0, 2.0, 3.0],
        }
        for k in range(len(freqs))
    ]
    return RunResult(
        run_id=run_id,
        status="ok",
        n_modes=len(freqs),
        frequencies=freqs,
        wall_time_s=9.0,
        run_dir=p,
        dat_path=p,
        frd_path=p,
        sta_path=p,
        log_path=p,
        modes_path=p,
        threads=5,
        mass_ccx_t=mass_t,
        mass_expected_t=mass_t,
        mass_rel_error=1e-7,
        meta={
            "design": design,
            "element_type": "C3D10",
            "element_size_mm": 3.0,
            "refinement": 0.5,
            "n_nodes": 100,
            "n_elements": 40,
            "fixed_nset": "BOLT_HOLES",
        },
        mode_labels=labels,
    )


@pytest.fixture
def context(tmp_path) -> dict:
    base = _run("modal-base", [261.5, 479.5, 1297.3], 4.216e-4, BracketParams().to_dict())
    thick = BracketParams(base_thickness=6.0, web_thickness=6.0, rib_count=4).to_dict()
    var = _run("modal-var", [403.8, 743.0, 1988.4], 6.249e-4, thick)
    pairs = [
        ModePair(1, 1, 0.9997, 261.5, 403.8, 54.4, True, False),
        ModePair(2, 3, 0.95, 479.5, 1988.4, 314.7, True, True),
        ModePair(3, 2, 0.5, 1297.3, 743.0, -42.7, False, True),
    ]
    targets = {"f1_min_hz": 320, "mass_increase_max_pct": 15}
    ev = evaluate_targets(var, targets, baseline=base)
    png = tmp_path / "a.png"
    png.write_bytes(PNG_1PX)
    uri = data_uri(png)
    images = {
        "mac": uri,
        "bars": uri,
        "baseline_modes": [{"mode": 1, "caption": "base mode 1", "src": uri}],
        "variant_modes": [{"mode": 1, "caption": "var mode 1", "src": uri}],
    }
    return build_context(base, var, ("default", "thick"), pairs, ev, targets, images, n_modes=3)


def test_data_uri_embeds_png(tmp_path) -> None:
    p = tmp_path / "x.png"
    p.write_bytes(PNG_1PX)
    assert data_uri(p).startswith("data:image/png;base64,iVBORw0KGgo")


def test_run_summary_converts_units() -> None:
    s = run_summary(_run("r", [100.0], 4.0e-4, {"a": 1}), "n")
    assert s["mass_kg"] == pytest.approx(0.4)
    assert s["mass_rel_error_pct"] == pytest.approx(1e-5)
    assert s["modes"][0]["label"] == "fam_1"


def test_report_renders_all_sections(context) -> None:
    html = render_report(context)
    for text in (
        "Target evaluation",
        "Design parameters",
        "Frequencies and mode labels",
        "Mode tracking",
        "Mode shapes",
        "modal-base",
        "modal-var",
        "mode 1 &gt;= 320 Hz",
        "fam_2",
        "BOLT_HOLES",
        "base_thickness (changed)",
        "no good match",
        "switched",
    ):
        assert text in html, text
    assert re.search(r"Overall:\s*<span class=\"fail\">FAIL</span>", html)
    assert "needs a baseline" not in html


def test_report_is_self_contained(context) -> None:
    html = render_report(context)
    srcs = re.findall(r'src="([^"]+)"', html)
    assert srcs and all(s.startswith("data:image/") for s in srcs)
    assert "<link" not in html and "http" not in html


def test_report_renders_without_images(context) -> None:
    context["images"] = {
        "baseline_modes": [],
        "variant_modes": [],
        "gif": None,
        "mac": None,
        "bars": None,
    }
    html = render_report(context)
    assert "<img" not in html and "Mode tracking" in html
