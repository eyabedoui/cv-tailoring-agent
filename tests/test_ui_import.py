
"""
Smoke-import tests for the UI modules.

test_logic_imports — always runs (no Chainlit needed).
test_app_imports   — skipped if chainlit is not installed.
"""

import importlib
import pytest


def test_logic_imports():
    mod = importlib.import_module("ui.logic")
    assert hasattr(mod, "render_untrusted")
    assert hasattr(mod, "map_tool_error")
    assert hasattr(mod, "format_stop_message")
    assert hasattr(mod, "format_status_line")
    assert hasattr(mod, "parse_slash_command")
    assert hasattr(mod, "get_output_files")
    assert hasattr(mod, "APPROVAL_PENDING_REPLY")


def test_app_imports():
    pytest.importorskip("chainlit")
    mod = importlib.import_module("ui.app")

    # The module must expose the Chainlit lifecycle handlers.
    assert hasattr(mod, "on_chat_start")
    assert hasattr(mod, "on_message")


def test_chainlit_model_selection(monkeypatch):
    pytest.importorskip("chainlit")
    from agent.fake_model import FakeModel
    from ui import app

    monkeypatch.delenv("CV_AGENT_MODEL", raising=False)

    model, warning = app._build_model()

    assert isinstance(model, FakeModel)
    assert warning is None

    for _ in range(2):
        assert model.call_model([], [])["content"]

    monkeypatch.setenv("CV_AGENT_MODEL", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert "OPENAI_API_KEY" in app._build_model()[1]

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setattr(app, "OpenAIModel", lambda model: model)

    assert app._build_model() == (app.DEFAULT_OPENAI_MODEL, None)


def test_chainlit_groq_selection_requires_groq_key(monkeypatch):
    pytest.importorskip("chainlit")
    from ui import app

    monkeypatch.setenv("CV_AGENT_MODEL", "Groq")
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    model, warning = app._build_model()

    assert model is None
    assert "GROQ_API_KEY" in warning

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        app,
        "OpenAIModel",
        lambda *, provider: provider,
    )

    assert app._build_model() == ("groq", None)


def test_chainlit_ollama_selection_does_not_require_api_key(monkeypatch):
    pytest.importorskip("chainlit")
    from ui import app

    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    calls = []

    def fake_openai_model(*, provider):
        calls.append(provider)
        return "ollama-model"

    monkeypatch.setattr(app, "OpenAIModel", fake_openai_model)

    model, warning = app._build_model()

    assert model == "ollama-model"
    assert warning is None
    assert calls == ["ollama"]


def test_chainlit_ollama_initialization_failure_does_not_fall_back(monkeypatch):
    pytest.importorskip("chainlit")
    from agent.fake_model import FakeModel
    from ui import app

    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")

    def failing_openai_model(*, provider):
        raise ConnectionError("Ollama server unavailable")

    monkeypatch.setattr(app, "OpenAIModel", failing_openai_model)

    model, warning = app._build_model()

    assert model is None
    assert warning is not None
    assert "Ollama initialization failed" in warning
    assert not isinstance(model, FakeModel)


def test_chainlit_ollama_unknown_initialization_error_is_clear(monkeypatch):
    pytest.importorskip("chainlit")
    from ui import app

    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")

    def failing_openai_model(*, provider):
        raise RuntimeError("unexpected initialization error")

    monkeypatch.setattr(app, "OpenAIModel", failing_openai_model)

    model, warning = app._build_model()

    assert model is None
    assert "Ollama initialization failed" in warning
    assert "OLLAMA_BASE_URL" in warning
    assert "OLLAMA_MODEL" in warning
