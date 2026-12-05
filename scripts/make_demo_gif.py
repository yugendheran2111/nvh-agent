"""Terminal-style replay of a recorded agent study as an animated GIF.

    python scripts/make_demo_gif.py [--example agent_easy] [--out docs/img/demo_study.gif]

This is a *replay*, not a screen capture: every line is taken from the
committed transcript ``docs/examples/<example>/transcript.md`` and the study
summary ``docs/examples/agent_studies_summary.json`` (step-9 easy study,
claude-opus-5-5, ``--auth login``). The tool-call JSON is condensed to the
fields an engineer reads (targets, design, FE result); timing is compressed.
No model call and no FE run.
"""

import argparse
import json
import re
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
W, H = 980, 600  # pixels
PAD, LINE_H, FONT_SIZE = 18, 21, 15
BG, FG, DIM, OK, ACC, PROMPT = "#14161a", "#d7dae0", "#8b919a", "#7fc27f", "#7fb0e6", "#e0c070"


def blocks(md: str) -> list[tuple[str, str, dict | str]]:
    """(kind, tool, payload) for every tool call / result block and agent text, in order."""
    out = []
    pat = re.compile(
        r"^#{3,4} Tool (call|result): `([^`]+)`\n\n```json\n(.*?)\n```"
        r"|^## Agent \([0-9]+\)\n\n(.*?)\n\n",
        re.S | re.M,
    )
    for m in pat.finditer(md):
        if m.group(4) is not None:
            out.append(("text", "agent", m.group(4).strip()))
            continue
        try:
            payload = json.loads(m.group(3))
        except json.JSONDecodeError:
            payload = m.group(3)
        out.append((m.group(1), m.group(2).split("__")[-1], payload))
    return out


def script_lines(example: str) -> list[tuple[str, str]]:
    """(colour, text) lines of the replay, all values from the committed files."""
    md = (REPO / "docs" / "examples" / example / "transcript.md").read_text(encoding="utf-8")
    summ = json.loads((REPO / "docs/examples/agent_studies_summary.json").read_text("utf-8"))
    key = example.removeprefix("agent_")
    s = summ[key]
    head = dict(re.findall(r"^- \*\*([a-z_]+):\*\* (.*)$", md, re.M))
    ready = re.search(r"MCP servers ready after ([0-9.]+) s", md)
    session = json.loads(re.search(r"## Session result\n\n```json\n(.*?)\n```", md, re.S).group(1))
    lines: list[tuple[str, str]] = [
        (PROMPT, "$ nvh-agent --auth login --solver-budget 8 --max-cost 3 \\"),
        *[(PROMPT, "    " + t) for t in textwrap.wrap(f'"{s["request"]}"', 96)],
        (DIM, f"targets {head['targets']}"),
        (DIM, f"fixed   {head['fixed_params']}"),
        (DIM, f"model {s['model']}, MCP servers ready after {ready.group(1)} s"),
        (FG, ""),
    ]
    for kind, tool, p in blocks(md):
        if tool == "StructuredOutput":
            continue
        if kind == "text":
            lines += [(PROMPT, "  agent: " + t) for t in textwrap.wrap(p, 90)]
            continue
        if kind == "call":
            lines.append((ACC, f"> {tool}"))
            if tool == "evaluate_design":
                prm = p["params"]
                lines.append(
                    (
                        FG,
                        "    base {base_thickness} web {web_thickness} ribs {rib_count} x "
                        "{rib_thickness} lip {flange_width} fillet {fillet_radius} "
                        "[mm]".format(**prm),
                    )
                )
        elif tool == "suggest_designs":
            d = p["designs"][0]
            f1 = d["predicted"]["f1"]
            lines.append(
                (
                    FG,
                    f"    {p['n_candidates_valid']} valid candidates, {p['n_safe']} "
                    "meet the targets with 95 % margin",
                )
            )
            lines.append(
                (
                    FG,
                    f"    best: f1 {f1['value']} Hz (95 %: {f1['lo95']}-{f1['hi95']}), "
                    f"mass {d['mass_increase_pct']:+} %  [surrogate]",
                )
            )
        elif tool == "evaluate_design":
            f = p["frequencies_hz"][:6]
            lines.append(
                (
                    OK,
                    f"    FE {p['run_id']}: f1 {f[0]} Hz, mass {p['mass_kg']} kg, "
                    f"passed={p['passed']}",
                )
            )
            lines.append((FG, f"    f1-f6 {', '.join(str(x) for x in f)} Hz"))
            lines.append(
                (DIM, "    cad {cad} s, mesh {mesh} s, solve {solve} s".format(**p["time_s"]))
            )
        elif tool == "generate_report":
            lines.append(
                (
                    FG,
                    f"    report {p['reports'][0]['report_id']}, "
                    f"passed={p['reports'][0]['passed']}",
                )
            )
    claimed = re.search(r'"claimed_results".*?"mass_increase_pct": (-?[0-9.]+)', md, re.S).group(1)
    lines += [
        (FG, ""),
        (OK, f"status {s['status']}, independent check: {s['verified_status']}"),
        (
            FG,
            f"FE solves {s['solver_runs']} of 8, tool calls {s['tool_calls']}, "
            f"turns {session['num_turns']}, claimed mass change {claimed} %",
        ),
        (
            DIM,
            f"equivalent API cost {session['total_cost_usd']:.2f} USD "
            "(run on subscription login, not billed)",
        ),
    ]
    return lines


def render(lines: list[tuple[str, str]], out: Path) -> int:
    """Type the lines out frame by frame; returns the frame count."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("consola.ttf", FONT_SIZE)
    except OSError:
        font = ImageFont.load_default()
    max_rows = (H - 2 * PAD - 26) // LINE_H
    frames, durations = [], []

    def frame(shown: list[tuple[str, str]], hold: int) -> None:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, 26), fill="#22252b")
        for i, c in enumerate(("#e06c60", "#e0c070", "#7fc27f")):
            d.ellipse((12 + 20 * i, 8, 24 + 20 * i, 20), fill=c)
        d.text((W // 2 - 190, 5), "nvh-agent: replay of a recorded study", fill=DIM, font=font)
        for r, (col, txt) in enumerate(shown[-max_rows:]):
            d.text((PAD, 26 + PAD // 2 + r * LINE_H), txt[:110], fill=col, font=font)
        frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=32))
        durations.append(hold)

    shown: list[tuple[str, str]] = []
    for col, txt in lines:
        shown.append((col, txt))
        hold = 900 if col in (OK, ACC) else 260
        frame(shown, hold)
    durations[-1] = 6000
    out.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        out, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True
    )
    return len(frames)


def main() -> None:
    """Build the replay."""
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--example", default="agent_easy")
    p.add_argument("--out", type=Path, default=REPO / "docs" / "img" / "demo_study.gif")
    args = p.parse_args()
    lines = script_lines(args.example)
    n = render(lines, args.out)
    print(f"{args.out.name}: {n} frames, {args.out.stat().st_size / 1e6:.2f} MB")
    for _, t in lines:
        print(t)


if __name__ == "__main__":
    main()
