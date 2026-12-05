"""Structured output, claim verification, study logging and a mocked end-to-end study.

No API calls: the model is replaced by a scripted fake SDK client that drives
the real PreToolUse hook and emits real SDK message objects.
"""

import asyncio
import json
import os

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from nvh_agent.agent.config import (
    BASELINE_RUN_ID,
    REPO_ROOT,
    SERVER_NAMES,
    AuthError,
    StudyConfig,
    auth_env,
    read_dotenv,
)
from nvh_agent.agent.output import FinalAnswerError, parse_final
from nvh_agent.agent.prompt import build_system_prompt, load_skills
from nvh_agent.agent.studylog import log_study, read_studies
from nvh_agent.agent.verify import verify_claim

ENV = {"base_length": 80.0, "base_width": 80.0, "web_height": 70.0, "hole_count": 2,
       "hole_diameter": 8.5}  # fmt: skip
TARGETS = {"f1_min_hz": 350, "mass_increase_max_pct": 15}


def _answer(**kw) -> dict:
    base = {
        "status": "success", "chosen_run_id": "modal-aaa", "baseline_run_id": BASELINE_RUN_ID,
        "targets_json": json.dumps(TARGETS),
        "claimed_results": {"passed": True, "frequencies_hz": [400.0, 600.0],
                            "mass_kg": 0.45, "mass_increase_pct": 6.74},
        "report_path": None, "summary_markdown": "ok",
    }  # fmt: skip
    for k, v in kw.items():
        if k in base["claimed_results"]:
            base["claimed_results"][k] = v
        else:
            base[k] = v
    return base


# fake registry: baseline + two study runs (aaa passes, bbb fails f1)
RUNS = {
    BASELINE_RUN_ID: {"status": "ok", "frequencies_hz": [261.54, 479.47], "mass_kg": 0.42159,
                      "design_id": "d0"},
    "modal-aaa": {"status": "ok", "frequencies_hz": [400.0, 600.0], "mass_kg": 0.45,
                  "design_id": "d1"},
    "modal-bbb": {"status": "ok", "frequencies_hz": [330.0, 560.0], "mass_kg": 0.44,
                  "design_id": "d2"},
}  # fmt: skip
PARAMS = {"d0": {}, "d1": {"base_thickness": 5.5}, "d2": {"base_thickness": 5.0}}


def get_run(rid: str) -> dict:
    return RUNS[rid]


def evaluate(rid: str, targets: dict, base: str | None) -> dict:
    r = RUNS[rid]
    f1_ok = r["frequencies_hz"][0] >= targets.get("f1_min_hz", 0)
    pct = 100 * (r["mass_kg"] / RUNS[base]["mass_kg"] - 1)
    m_ok = pct <= targets.get("mass_increase_max_pct", 1e9)
    return {
        "passed": f1_ok and m_ok,
        "criteria": [
            {
                "name": "f1_min_hz",
                "value": r["frequencies_hz"][0],
                "unit": "Hz",
                "limit": targets.get("f1_min_hz"),
                "status": "pass" if f1_ok else "fail",
                "margin": 0,
            }
        ],
    }


def _verify(answer: dict, runs=("modal-aaa", "modal-bbb"), fe_calls=2, budget=8):
    return verify_claim(parse_final(answer), TARGETS, ENV, BASELINE_RUN_ID, list(runs),
                        fe_calls, budget, get_run, evaluate, PARAMS.get)  # fmt: skip


def test_structured_output_parsing() -> None:
    a = parse_final(json.dumps(_answer()))
    assert a.status == "success" and a.targets == TARGETS and a.frequencies_hz == [400.0, 600.0]
    with pytest.raises(FinalAnswerError, match="no structured"):
        parse_final(None)
    with pytest.raises(FinalAnswerError, match="status"):
        parse_final(_answer(status="done"))
    with pytest.raises(FinalAnswerError, match="targets_json"):
        parse_final(_answer(targets_json="{not json"))
    bad = _answer()
    del bad["claimed_results"]["mass_kg"]
    with pytest.raises(FinalAnswerError, match="mass_kg"):
        parse_final(bad)


def test_verification_accepts_a_true_claim() -> None:
    v = _verify(_answer())
    assert v.status == "verified", v.checks
    assert v.chosen_passed is True and v.passing_runs == ["modal-aaa"]


@pytest.mark.parametrize(
    ("answer", "failed_check"),
    [
        (_answer(frequencies_hz=[450.0, 600.0]), "claimed_frequencies"),  # inflated f1
        (_answer(chosen_run_id="modal-bbb", frequencies_hz=[330.0, 560.0], mass_kg=0.44,
                 mass_increase_pct=4.37), "success_passes_fe"),  # claims success, fails f1
        (_answer(status="infeasible", chosen_run_id="modal-bbb", passed=False,
                 frequencies_hz=[330.0, 560.0], mass_kg=0.44, mass_increase_pct=4.37),
         "no_missed_pass"),  # hides the passing run aaa
        (_answer(mass_increase_pct=1.0), "claimed_mass_increase"),
        (_answer(status="budget_exhausted", chosen_run_id="modal-bbb", passed=False,
                 frequencies_hz=[330.0, 560.0], mass_kg=0.44, mass_increase_pct=4.37),
         "no_missed_pass"),
    ],
)  # fmt: skip
def test_verification_detects_wrong_claims(answer: dict, failed_check: str) -> None:
    v = _verify(answer)
    assert v.status == "claim_mismatch"
    assert failed_check in [c["check"] for c in v.checks if not c["ok"]], v.checks


def test_verification_run_not_from_study_and_envelope() -> None:
    v = _verify(_answer(), runs=["modal-bbb"])
    assert v.status == "claim_mismatch"
    assert "chosen_run_from_study" in [c["check"] for c in v.checks if not c["ok"]]
    PARAMS["d9"] = {"web_height": 60}
    RUNS["modal-ccc"] = {**RUNS["modal-aaa"], "design_id": "d9"}
    v = _verify(_answer(chosen_run_id="modal-ccc"), runs=["modal-ccc"])
    assert "chosen_in_envelope" in [c["check"] for c in v.checks if not c["ok"]]
    assert verify_claim(None, TARGETS, ENV, BASELINE_RUN_ID, [], 0, 8, get_run, evaluate,
                        PARAMS.get).status == "unverifiable"  # fmt: skip


@pytest.mark.skipif(
    not (REPO_ROOT / "runs" / "mcp" / "runs" / BASELINE_RUN_ID / "result.json").is_file(),
    reason="no baseline run folder (runs/ is not in git)",
)
def test_verification_on_the_real_baseline_run() -> None:
    from nvh_agent.agent.verify import registry_access

    access = registry_access()
    targets = {"f1_min_hz": 250}
    ok = _answer(
        chosen_run_id=BASELINE_RUN_ID,
        targets_json=json.dumps(targets),
        frequencies_hz=[261.54, 479.47],
        mass_kg=0.42159,
        mass_increase_pct=0.0,
    )
    v = verify_claim(parse_final(ok), targets, ENV, BASELINE_RUN_ID, [], 0, 8, *access)
    assert v.status == "verified", v.checks
    wrong = _answer(
        chosen_run_id=BASELINE_RUN_ID,
        targets_json=json.dumps(targets),
        frequencies_hz=[300.0, 479.47],
        mass_kg=0.42159,
        mass_increase_pct=0.0,
    )
    v = verify_claim(parse_final(wrong), targets, ENV, BASELINE_RUN_ID, [], 0, 8, *access)
    assert v.status == "claim_mismatch"


def test_study_logging_round_trip(tmp_path) -> None:
    db = tmp_path / "s.duckdb"
    row = {"study_id": "study-x", "request": "r", "model": "m", "status": "success",
           "verified_status": "verified", "turns": 7, "tool_calls": 9, "solver_runs": 3,
           "input_tokens": 10, "output_tokens": 20, "cost_usd": 0.5, "wall_time_s": 12.5,
           "targets": TARGETS, "claim": {"a": [1, 2]}}  # fmt: skip
    log_study(row, db)
    log_study({**row, "turns": 8}, db)  # same id: replaced
    rows = read_studies(db)
    assert len(rows) == 1 and rows[0]["turns"] == 8 and rows[0]["targets"] == TARGETS
    assert rows[0]["claim"] == {"a": [1, 2]} and rows[0]["created"] is not None
    with pytest.raises(KeyError, match="unknown study columns"):
        log_study({"study_id": "y", "bogus": 1}, db)


def test_auth_and_prompt(tmp_path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("# comment\nexport ANTHROPIC_API_KEY='k-123'\n", encoding="utf-8")
    assert read_dotenv(dotenv) == {"ANTHROPIC_API_KEY": "k-123"}
    assert auth_env("api-key", {}, dotenv) == {"ANTHROPIC_API_KEY": "k-123"}
    assert auth_env("api-key", {"ANTHROPIC_API_KEY": "e"}, dotenv) == {"ANTHROPIC_API_KEY": "e"}
    with pytest.raises(AuthError, match="no ANTHROPIC_API_KEY"):
        auth_env("api-key", {}, tmp_path / "none")
    # login mode never hands a key to the CLI (keys in the env are scrubbed, .env ignored)
    assert auth_env("login", {}, dotenv) == {}
    assert auth_env("login", {"ANTHROPIC_API_KEY": "e"}, dotenv) == {}
    skills = load_skills()
    assert all(f'<skill name="{n}">' in skills for n in ("modal-check", "design-change", "report"))
    assert "---\nname:" not in skills
    prompt = build_system_prompt("# Study context\n- x")
    assert prompt.index("<skill") < prompt.index("parameter-sensitivity") < prompt.index("# Study")
    assert "modal analysis only - no stress, durability or manufacturability check" in prompt


# ------------------------------------------------------------ mocked end-to-end study


class FakeClient:
    """Scripted stand-in for ClaudeSDKClient: runs the real hook on every tool call."""

    def __init__(
        self, options, script: list[tuple[str, dict, dict]], final: dict, extra: list | None = None
    ) -> None:
        self.options, self.script, self.final = options, script, final
        self.extra = extra or []
        self.environ_at_spawn = dict(os.environ)  # what the CLI subprocess would inherit

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    status = "connected"
    polls = 0

    async def get_mcp_status(self) -> dict:
        # first poll: still pending (like the real CLI while nvh-surrogate loads)
        self.polls += 1
        state = "pending" if self.polls == 1 else self.status
        return {"mcpServers": [{"name": n, "status": state} for n in SERVER_NAMES]}

    async def query(self, prompt: str) -> None:
        self.prompt = prompt

    async def receive_response(self):
        hook = self.options.hooks["PreToolUse"][0].hooks[0]
        yield SystemMessage("init", {"mcp_servers": [{"name": "nvh-post", "status": "connected"}]})
        yield AssistantMessage([TextBlock("Screening with the surrogate.")], "fake")
        for i, (tool, args, result) in enumerate(self.script):
            tid = f"t{i}"
            yield AssistantMessage([ToolUseBlock(tid, tool, args)], "fake")
            out = (await hook({"tool_name": tool, "tool_input": args}, tid, None))[
                "hookSpecificOutput"]  # fmt: skip
            if out["permissionDecision"] == "deny":
                yield UserMessage([ToolResultBlock(tid, out["permissionDecisionReason"], True)])
            else:
                text = [{"type": "text", "text": json.dumps(result)}]
                yield UserMessage([ToolResultBlock(tid, text, False)])
        for m in self.extra:
            yield m
        yield ResultMessage("success", 1000, 900, False, 6, "sess", total_cost_usd=0.42,
                            usage={"input_tokens": 100, "output_tokens": 50,
                                   "cache_read_input_tokens": 1000,
                                   "cache_creation_input_tokens": 200},
                            structured_output=self.final)  # fmt: skip


def test_mocked_study_end_to_end(tmp_path) -> None:
    from nvh_agent.agent.harness import run_study

    ev = "mcp__nvh-post__evaluate_design"
    script = [
        ("mcp__nvh-surrogate__suggest_designs", {"targets": TARGETS, "fixed_params": ENV},
         {"feasible": True}),
        (ev, {"params": {**ENV, "web_height": 60}}, {}),  # denied: envelope
        (ev, {"params": {"base_thickness": 5.0}},
         {"run_id": "modal-bbb", "passed": False, "frequencies_hz": [330.0],
          "cached": {"run": False}}),
        (ev, {"params": {"base_thickness": 5.5}},
         {"run_id": "modal-aaa", "passed": True, "frequencies_hz": [400.0],
          "cached": {"run": False}}),
        (ev, {"params": {"base_thickness": 6.0}}, {}),  # denied: budget of 2 used
        ("mcp__nvh-post__generate_report", {"run_ids": [BASELINE_RUN_ID, "modal-aaa"]},
         {"reports": []}),
    ]  # fmt: skip
    final = _answer()
    cfg = StudyConfig(request="raise f1 to at least 350 Hz with at most 15% added mass, "
                              "packaging envelope fixed", solver_budget=2,
                      study_id="study-test")  # fmt: skip
    lines: list[str] = []
    res = asyncio.run(run_study(
        cfg, client_factory=lambda opts: FakeClient(opts, script, final), echo=lines.append,
        studies_dir=tmp_path, db_path=tmp_path / "s.duckdb", lookups=(PARAMS.get, {}.get),
        access=(get_run, evaluate, PARAMS.get), env={},
    ))  # fmt: skip
    assert res.status == "success" and res.verified_status == "verified", res.verification
    assert res.solver_runs == 2 and res.denied_calls == 2 and res.tool_calls == 6
    assert res.study_runs == ["modal-bbb", "modal-aaa"] and res.new_solves == 2
    assert res.turns == 6 and res.cost_usd == 0.42
    assert res.usage["cache_read_tokens"] == 1000
    out = tmp_path / "study-test"
    transcript = (out / "transcript.md").read_text(encoding="utf-8")
    assert (
        "solver budget used (2 of 2" in transcript and "packaging envelope is fixed" in transcript
    )
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "Harness verification" in report and "**verified**" in report
    assert json.loads((out / "study.json").read_text())["verified_status"] == "verified"
    rows = read_studies(tmp_path / "s.duckdb")
    assert rows[0]["study_id"] == "study-test" and rows[0]["solver_runs"] == 2
    assert rows[0]["verified_status"] == "verified" and rows[0]["cost_usd"] == 0.42
    assert any("starting 5 MCP servers" in line for line in lines)


def test_mocked_study_with_a_false_claim_is_flagged(tmp_path) -> None:
    from nvh_agent.agent.harness import run_study

    script = [
        (
            "mcp__nvh-post__evaluate_design",
            {"params": {"base_thickness": 5.0}},
            {"run_id": "modal-bbb", "passed": False, "frequencies_hz": [330.0]},
        )
    ]
    final = _answer(chosen_run_id="modal-bbb")  # claims success with f1 = 400 Hz
    res = asyncio.run(run_study(
        StudyConfig(request="f1 >= 350 Hz, mass <= +15 %, envelope fixed", study_id="s2"),
        client_factory=lambda opts: FakeClient(opts, script, final), echo=lambda s: None,
        studies_dir=tmp_path, db_path=tmp_path / "s.duckdb", lookups=(PARAMS.get, {}.get),
        access=(get_run, evaluate, PARAMS.get), env={},
    ))  # fmt: skip
    assert res.status == "success" and res.verified_status == "claim_mismatch"
    failed = {c["check"] for c in res.verification["checks"] if not c["ok"]}
    assert {"success_passes_fe", "claimed_frequencies"} <= failed


def test_failed_mcp_server_stops_the_study_before_any_model_call(tmp_path) -> None:
    from nvh_agent.agent.harness import run_study

    fake: dict = {}

    def factory(opts):
        fake["c"] = FakeClient(opts, [], _answer())
        fake["c"].status = "failed"
        return fake["c"]

    res = asyncio.run(run_study(
        StudyConfig(request="f1 >= 350 Hz", study_id="s3"), client_factory=factory,
        echo=lambda s: None, studies_dir=tmp_path, db_path=tmp_path / "s.duckdb",
        lookups=(PARAMS.get, {}.get), access=(get_run, evaluate, PARAMS.get), env={},
    ))  # fmt: skip
    assert res.status == "error" and "ServerStartError" in res.error
    assert not hasattr(fake["c"], "prompt")  # the prompt was never sent
    assert res.tool_calls == 0 and res.solver_runs == 0


SECRETS = {
    "ANTHROPIC_API_KEY": "sk-test",
    "ANTHROPIC_AUTH_TOKEN": "tok",
    "ANTHROPIC_BASE_URL": "http://elsewhere",
    "CLAUDE_CODE_USE_BEDROCK": "1",
}
HOST_SESSION = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_EFFORT": "max"}


def test_login_mode_scrubs_every_api_key_variable() -> None:
    from nvh_agent.agent.config import scrubbed_environ, vars_to_scrub

    env = {**SECRETS, **HOST_SESSION, "CLAUDE_CODE_OAUTH_TOKEN": "login", "PATH": "p"}
    with scrubbed_environ("login", env) as removed:
        assert not set(SECRETS) & set(env) and not set(HOST_SESSION) & set(env)
        assert env == {"CLAUDE_CODE_OAUTH_TOKEN": "login", "PATH": "p"}
        assert set(removed) == set(SECRETS) | set(HOST_SESSION)
    assert env["ANTHROPIC_API_KEY"] == "sk-test" and env["CLAUDE_EFFORT"] == "max"  # restored
    # api-key mode keeps the key but still drops the host session's variables
    kept = vars_to_scrub("api-key", {**SECRETS, **HOST_SESSION})
    assert set(kept) == {"CLAUDE_CODE_USE_BEDROCK", *HOST_SESSION}


def test_login_study_spawns_the_cli_without_api_keys(tmp_path, monkeypatch) -> None:
    from nvh_agent.agent.harness import run_study

    for k, v in {**SECRETS, **HOST_SESSION}.items():
        monkeypatch.setenv(k, v)
    fake: dict = {}

    def factory(opts):
        fake["c"] = FakeClient(opts, [], _answer(status="error", chosen_run_id=None))
        return fake["c"]

    res = asyncio.run(run_study(
        StudyConfig(request="f1 >= 350 Hz", study_id="s4", auth="login"), client_factory=factory,
        echo=lambda s: None, studies_dir=tmp_path, db_path=tmp_path / "s.duckdb",
        lookups=(PARAMS.get, {}.get), access=(get_run, evaluate, PARAMS.get),
    ))  # fmt: skip
    spawned = fake["c"].environ_at_spawn
    assert not [k for k in spawned if k.startswith("ANTHROPIC_")]
    assert "CLAUDE_CODE_USE_BEDROCK" not in spawned and "CLAUDE_CODE_SESSION_ID" not in spawned
    assert not any(k in fake["c"].options.env for k in SECRETS)
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test"  # restored after the session
    assert (
        "ANTHROPIC_API_KEY"
        in json.loads((tmp_path / "s4" / "study.json").read_text())["header"]["scrubbed_env_vars"]
    )
    assert "sk-test" not in (tmp_path / "s4" / "transcript.md").read_text(encoding="utf-8")
    assert res.verified_status == "unverifiable"


def test_plan_limit_stops_the_study_and_is_reported(tmp_path) -> None:
    from claude_agent_sdk import RateLimitEvent, RateLimitInfo

    from nvh_agent.agent.harness import run_study

    limit = RateLimitEvent(RateLimitInfo("rejected", resets_at=1, rate_limit_type="five_hour"),
                           "u", "sess")  # fmt: skip
    res = asyncio.run(run_study(
        StudyConfig(request="f1 >= 350 Hz", study_id="s5"),
        client_factory=lambda o: FakeClient(o, [], None, extra=[limit]), echo=lambda s: None,
        studies_dir=tmp_path, db_path=tmp_path / "s.duckdb", lookups=(PARAMS.get, {}.get),
        access=(get_run, evaluate, PARAMS.get), env={},
    ))  # fmt: skip
    assert res.status == "error" and "plan usage / rate limit reached" in res.error
    assert "five_hour" in res.error
    assert read_studies(tmp_path / "s.duckdb")[0]["error"].startswith("plan usage")
