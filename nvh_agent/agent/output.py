"""Structured final answer of the agent: JSON schema and parser.

The schema is passed to the SDK as ``output_format``; the CLI makes the model
return JSON that matches it (``ResultMessage.structured_output``). Free-form
objects are avoided (strict structured outputs need closed objects), so the
target dict travels as a JSON string (``targets_json``).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

import jsonschema

STATUSES = ("success", "infeasible", "budget_exhausted", "error")

_NUM_OR_NULL = {"type": ["number", "null"]}
FINAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "status", "chosen_run_id", "baseline_run_id", "targets_json", "claimed_results",
        "report_path", "summary_markdown",
    ],
    "properties": {
        "status": {"type": "string", "enum": list(STATUSES),
                   "description": "success only if an FE run passed every target"},
        "chosen_run_id": {"type": ["string", "null"],
                          "description": "recommended FE run (modal-<12 hex>), null if none"},
        "baseline_run_id": {"type": "string"},
        "targets_json": {"type": "string",
                         "description": "the target dict that was evaluated, as JSON text"},
        "claimed_results": {
            "type": "object",
            "additionalProperties": False,
            "required": ["passed", "frequencies_hz", "mass_kg", "mass_increase_pct"],
            "properties": {
                "passed": {"type": ["boolean", "null"],
                           "description": "FE target evaluation of the chosen run"},
                "frequencies_hz": {"type": "array", "items": {"type": "number"},
                                   "description": "FE f1..f6 of the chosen run"},
                "mass_kg": _NUM_OR_NULL,
                "mass_increase_pct": _NUM_OR_NULL,
            },
        },
        "report_path": {"type": ["string", "null"]},
        "summary_markdown": {"type": "string"},
    },
}  # fmt: skip


class FinalAnswerError(ValueError):
    """The structured output is missing or does not match the schema."""


@dataclass
class FinalAnswer:
    """Parsed final answer (the agent's claim)."""

    status: str
    chosen_run_id: str | None
    baseline_run_id: str
    targets: dict[str, Any]
    passed: bool | None
    frequencies_hz: list[float] = field(default_factory=list)
    mass_kg: float | None = None
    mass_increase_pct: float | None = None
    report_path: str | None = None
    summary_markdown: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (for JSON)."""
        return asdict(self)


def parse_final(data: Any) -> FinalAnswer:  # noqa: ANN401 - raw SDK value
    """Validate and parse ``ResultMessage.structured_output``.

    Args:
        data: Dict, or a JSON string of it.

    Returns:
        The final answer.

    Raises:
        FinalAnswerError: Missing, not JSON, schema violation or bad targets_json.

    """
    if data is None:
        raise FinalAnswerError("the agent returned no structured final answer")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise FinalAnswerError(f"final answer is not JSON: {exc}") from None
    try:
        jsonschema.validate(data, FINAL_SCHEMA)
    except jsonschema.ValidationError as exc:
        path = "/".join(str(p) for p in exc.absolute_path) or "<root>"
        raise FinalAnswerError(
            f"final answer violates the schema at {path}: {exc.message}"
        ) from None
    try:
        targets = json.loads(data["targets_json"]) if data["targets_json"].strip() else {}
    except json.JSONDecodeError as exc:
        raise FinalAnswerError(f"targets_json is not JSON: {exc}") from None
    if not isinstance(targets, dict):
        raise FinalAnswerError("targets_json must encode an object")
    c = data["claimed_results"]
    return FinalAnswer(
        status=data["status"],
        chosen_run_id=data["chosen_run_id"] or None,
        baseline_run_id=data["baseline_run_id"],
        targets=targets,
        passed=c["passed"],
        frequencies_hz=[float(f) for f in c["frequencies_hz"]],
        mass_kg=c["mass_kg"],
        mass_increase_pct=c["mass_increase_pct"],
        report_path=data["report_path"] or None,
        summary_markdown=data["summary_markdown"],
    )
