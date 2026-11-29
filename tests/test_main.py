
"""
Tests for agent/__main__.py: CLI flags, .env loading,
walkthrough paths, and model provider selection.
"""

import os
import unittest.mock as mock

import pytest

from agent.__main__ import (
    main as agent_main,
    FAKE_WALKTHROUGH_RESPONSES,
    _load_dotenv,
)
from agent.loop import AgentLoop
from agent.sites import own_job_url
from agent.tools.writes import save_tailored_cv
from sandbox.portal import Portal


# ---------------------------------------------------------------------------
# main(["--model", "fake", "--auto-approve"]) finishes with stop_reason "done"
# ---------------------------------------------------------------------------

def test_main_fake_auto_approve_stop_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = agent_main([
        "--model",
        "fake",
        "--auto-approve",
    ])

    assert result["stop_reason"] == "done"


# ---------------------------------------------------------------------------
# --request replaces the generated message
# ---------------------------------------------------------------------------

def test_request_flag_replaces_generated_message(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    captured_messages = []
    original_run = AgentLoop.run

    def spy_run(self, initial_messages=None):
        captured_messages.extend(initial_messages or [])
        return original_run(
            self,
            initial_messages=initial_messages,
        )

    monkeypatch.setattr(AgentLoop, "run", spy_run)

    custom = "My completely custom request text."

    agent_main([
        "--model",
        "fake",
        "--auto-approve",
        "--request",
        custom,
    ])

    assert any(
        m.get("content") == custom
        for m in captured_messages
    )


def test_request_flag_ignores_job_url(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    captured_messages = []
    original_run = AgentLoop.run

    def spy_run(self, initial_messages=None):
        captured_messages.extend(initial_messages or [])
        return original_run(
            self,
            initial_messages=initial_messages,
        )

    monkeypatch.setattr(AgentLoop, "run", spy_run)

    agent_main([
        "--model",
        "fake",
        "--auto-approve",
        "--job-url",
        own_job_url("job_002"),
        "--request",
        "Override request.",
    ])

    contents = [
        m.get("content", "")
        for m in captured_messages
    ]

    assert any("Override request." in c for c in contents)
    assert not any("job_002" in c for c in contents)


def test_no_request_flag_uses_job_url(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    captured_messages = []
    original_run = AgentLoop.run

    def spy_run(self, initial_messages=None):
        captured_messages.extend(initial_messages or [])
        return original_run(
            self,
            initial_messages=initial_messages,
        )

    monkeypatch.setattr(AgentLoop, "run", spy_run)

    agent_main([
        "--model",
        "fake",
        "--auto-approve",
        "--job-url",
        own_job_url("job_001"),
    ])

    contents = [
        m.get("content", "")
        for m in captured_messages
    ]

    assert any(
        own_job_url("job_001") in c
        for c in contents
    )


# ---------------------------------------------------------------------------
# .env helper
# ---------------------------------------------------------------------------

def test_load_dotenv_sets_missing_variable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MY_TEST_KEY", raising=False)

    (tmp_path / ".env").write_text(
        "MY_TEST_KEY=hello_world\n",
        encoding="utf-8",
    )

    _load_dotenv()

    assert os.environ.get("MY_TEST_KEY") == "hello_world"


def test_load_dotenv_does_not_override_existing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MY_TEST_KEY2", "original")

    (tmp_path / ".env").write_text(
        "MY_TEST_KEY2=overridden\n",
        encoding="utf-8",
    )

    _load_dotenv()

    assert os.environ.get("MY_TEST_KEY2") == "original"


def test_load_dotenv_ignores_blank_lines_and_comments(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DOTENV_REAL", raising=False)

    (tmp_path / ".env").write_text(
        "# this is a comment\n"
        "\n"
        "DOTENV_REAL=value\n",
        encoding="utf-8",
    )

    _load_dotenv()

    assert os.environ.get("DOTENV_REAL") == "value"


def test_load_dotenv_strips_quotes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("QUOTED_KEY", raising=False)

    (tmp_path / ".env").write_text(
        'QUOTED_KEY="my secret"\n',
        encoding="utf-8",
    )

    _load_dotenv()

    assert os.environ.get("QUOTED_KEY") == "my secret"


def test_load_dotenv_no_file_does_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    env_file = tmp_path / ".env"

    if env_file.exists():
        env_file.unlink()

    _load_dotenv()


# ---------------------------------------------------------------------------
# Fake walkthrough submit paths match save_tailored_cv output paths
# ---------------------------------------------------------------------------

def test_fake_walkthrough_cv_path_matches_save_tailored_cv(tmp_path):
    """The fake walkthrough CV path must match the generated CV filename."""
    import pathlib

    portal = Portal(sandbox_dir=str(tmp_path))

    submit_step = next(
        s for s in FAKE_WALKTHROUGH_RESPONSES
        if s.get("tool_name") == "submit_application"
    )

    save_cv_step = next(
        s for s in FAKE_WALKTHROUGH_RESPONSES
        if s.get("tool_name") == "save_tailored_cv"
        and s["arguments"].get("kind") == "cv"
    )

    args = save_cv_step["arguments"]

    result = save_tailored_cv(
        text=args["text"],
        job_id=args["job_id"],
        kind=args["kind"],
        _portal=portal,
    )

    assert not result.get("error"), (
        f"save_tailored_cv failed: {result}"
    )

    actual_name = pathlib.Path(result["path"]).name
    expected_name = pathlib.Path(
        submit_step["arguments"]["cv_path"]
    ).name

    assert actual_name == expected_name, (
        f"cv_path in FAKE_WALKTHROUGH_RESPONSES has filename "
        f"{expected_name!r} but save_tailored_cv writes "
        f"{actual_name!r}"
    )


def test_fake_walkthrough_cover_letter_path_matches_save_tailored_cv(tmp_path):
    """The fake walkthrough cover letter path must match the generated filename."""
    import pathlib

    portal = Portal(sandbox_dir=str(tmp_path))

    submit_step = next(
        s for s in FAKE_WALKTHROUGH_RESPONSES
        if s.get("tool_name") == "submit_application"
    )

    save_cl_step = next(
        s for s in FAKE_WALKTHROUGH_RESPONSES
        if s.get("tool_name") == "save_tailored_cv"
        and s["arguments"].get("kind") == "cover_letter"
    )

    args = save_cl_step["arguments"]

    result = save_tailored_cv(
        text=args["text"],
        job_id=args["job_id"],
        kind=args["kind"],
        _portal=portal,
    )

    assert not result.get("error"), (
        f"save_tailored_cv failed: {result}"
    )

    actual_name = pathlib.Path(result["path"]).name
    expected_name = pathlib.Path(
        submit_step["arguments"]["cover_letter_path"]
    ).name

    assert actual_name == expected_name, (
        f"cover_letter_path in FAKE_WALKTHROUGH_RESPONSES has "
        f"filename {expected_name!r} but save_tailored_cv writes "
        f"{actual_name!r}"
    )


# ---------------------------------------------------------------------------
# ModelUnavailableError: prints message and exits with code 2
# ---------------------------------------------------------------------------

def test_model_unavailable_exits_with_code_2(
    tmp_path,
    monkeypatch,
    capsys,
):
    monkeypatch.chdir(tmp_path)

    from agent.model import ModelUnavailableError

    def _raise(self, *args, **kwargs):
        raise ModelUnavailableError("No credits available.")

    monkeypatch.setattr(AgentLoop, "run", _raise)

    with pytest.raises(SystemExit) as exc_info:
        agent_main([
            "--model",
            "fake",
            "--auto-approve",
        ])

    assert exc_info.value.code == 2

    captured = capsys.readouterr()

    assert "Model unavailable" in captured.out
    assert "No credits available." in captured.out


# ---------------------------------------------------------------------------
# Groq provider selection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--model", "groq"],
    ],
)
def test_cli_groq_missing_key_is_actionable(
    tmp_path,
    monkeypatch,
    capsys,
    args,
):
    monkeypatch.chdir(tmp_path)

    monkeypatch.setenv(
        "CV_AGENT_MODEL",
        "openai" if args else "groq",
    )

    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc:
        agent_main(args)

    assert exc.value.code == 2
    assert "GROQ_API_KEY" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Ollama provider selection
# ---------------------------------------------------------------------------

def _mock_ollama_cli_initialization(monkeypatch):
    """
    Replace the real model and agent execution so provider selection
    can be tested without sending a request to Ollama.
    """
    captured = {}

    def fake_model_factory(**kwargs):
        captured.update(kwargs)
        return mock.MagicMock(name="ollama_model")

    def fake_agent_run(self, initial_messages=None):
        captured["initial_messages"] = initial_messages

        return {
            "answer": "Ollama CLI test completed.",
            "stop_reason": "done",
            "step_count": 0,
        }

    model_factory = mock.Mock(
        side_effect=fake_model_factory
    )

    budget_factory = mock.Mock()

    monkeypatch.setattr(
        "agent.__main__.OpenAIModel",
        model_factory,
    )

    monkeypatch.setattr(
        "agent.__main__.BudgetTracker",
        budget_factory,
    )

    monkeypatch.setattr(
        AgentLoop,
        "run",
        fake_agent_run,
    )

    return captured, model_factory, budget_factory


def test_cli_ollama_flag_initializes_without_budget(
    tmp_path,
    monkeypatch,
):
    monkeypatch.chdir(tmp_path)

    # Ollama must not require an API key.
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    captured, model_factory, budget_factory = (
        _mock_ollama_cli_initialization(monkeypatch)
    )

    result = agent_main([
        "--model",
        "ollama",
        "--request",
        "Test local Ollama.",
    ])

    model_factory.assert_called_once_with(
        provider="ollama",
    )

    budget_factory.assert_not_called()

    assert captured["initial_messages"][0]["content"] == (
        "Test local Ollama."
    )

    assert result["stop_reason"] == "done"


def test_cli_ollama_environment_selection(
    tmp_path,
    monkeypatch,
):
    monkeypatch.chdir(tmp_path)

    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    captured, model_factory, budget_factory = (
        _mock_ollama_cli_initialization(monkeypatch)
    )

    result = agent_main([
        "--request",
        "Test Ollama from environment configuration.",
    ])

    model_factory.assert_called_once_with(
        provider="ollama",
    )

    budget_factory.assert_not_called()

    assert captured["initial_messages"][0]["content"] == (
        "Test Ollama from environment configuration."
    )

    assert result["stop_reason"] == "done"


def test_cli_parser_accepts_ollama():
    from agent.__main__ import _build_parser

    parser = _build_parser()

    args = parser.parse_args([
        "--model",
        "ollama",
    ])

    assert args.model == "ollama"
