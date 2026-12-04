"""Study transcript: events recorded from the SDK message stream, rendered as Markdown.

Events are plain dicts so that the renderer is independent of SDK classes:

- ``{"kind": "text", "text": ...}``: assistant text;
- ``{"kind": "thinking", "text": ...}``: thinking summary (often empty);
- ``{"kind": "tool_use", "id", "name", "input"}``;
- ``{"kind": "tool_result", "id", "name", "content", "is_error"}``;
- ``{"kind": "system", "text": ...}``: harness / SDK notes (start-up, MCP status);
- ``{"kind": "result", ...}``: the final ResultMessage fields.
"""

from __future__ import annotations

import json
from typing import Any


def result_text(content: Any) -> str:  # noqa: ANN401 - str or list of blocks
    """Text of a tool result (SDK content: str or list of {"type": "text", ...})."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
        else:
            parts.append(json.dumps(block, default=str))
    return "\n".join(parts)


def result_json(content: Any) -> Any:  # noqa: ANN401 - parsed JSON or None
    """Tool result parsed as JSON, or None."""
    try:
        return json.loads(result_text(content))
    except (json.JSONDecodeError, TypeError):
        return None


def _pretty(text: str) -> str:
    """Pretty-print JSON text; other text unchanged."""
    try:
        return json.dumps(json.loads(text), indent=1)
    except (json.JSONDecodeError, TypeError):
        return text


def render(events: list[dict[str, Any]], header: dict[str, Any]) -> str:
    """Markdown transcript.

    Args:
        events: Recorded events (see module docstring).
        header: Study facts shown at the top (request, model, targets, ...).

    Returns:
        Markdown text.

    """
    out = [f"# Study transcript: {header.get('study_id', '')}", ""]
    for k, v in header.items():
        if k != "study_id":
            val = json.dumps(v) if isinstance(v, dict | list) else v
            out.append(f"- **{k}:** {val}")
    out.append("")
    turn = 0
    for e in events:
        kind = e["kind"]
        if kind == "text":
            turn += 1
            out += [f"## Agent ({turn})", "", e["text"].strip(), ""]
        elif kind == "thinking" and e.get("text", "").strip():
            out += ["<details><summary>thinking</summary>", "", e["text"].strip(), "",
                    "</details>", ""]  # fmt: skip
        elif kind == "tool_use":
            out += [f"### Tool call: `{e['name']}`", "", "```json",
                    json.dumps(e["input"], indent=1), "```", ""]  # fmt: skip
        elif kind == "tool_result":
            tag = "error" if e.get("is_error") else "result"
            out += [f"#### Tool {tag}: `{e.get('name', '')}`", "", "```json",
                    _pretty(result_text(e.get("content"))), "```", ""]  # fmt: skip
        elif kind == "system":
            out += [f"> {e['text']}", ""]
        elif kind == "result":
            out += ["## Session result", "", "```json",
                    json.dumps({k: v for k, v in e.items() if k != "kind"}, indent=1,
                               default=str), "```", ""]  # fmt: skip
    return "\n".join(out)
