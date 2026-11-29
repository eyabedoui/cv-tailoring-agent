
import os
from pathlib import Path

import pytest

from eval import runner

ROOT = Path(__file__).resolve().parent.parent
def test_build_model_uses_ollama_provider(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")

    class FakeOpenAIModel:
        def __init__(self, *, provider):
            self.provider = provider

    monkeypatch.setattr("agent.model.OpenAIModel", FakeOpenAIModel)

    model = runner.build_model(
        {"id": "t", "job_id": "job_001"},
        "real",
    )

    assert model.provider == "ollama"


def test_build_model_uses_groq_provider(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "groq")

    class FakeOpenAIModel:
        def __init__(self, *, provider):
            self.provider = provider

    monkeypatch.setattr("agent.model.OpenAIModel", FakeOpenAIModel)

    model = runner.build_model(
        {"id": "t", "job_id": "job_001"},
        "real",
    )

    assert model.provider == "groq"


def test_build_model_uses_openai_provider(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "openai")

    class FakeOpenAIModel:
        def __init__(self, *, provider):
            self.provider = provider

    monkeypatch.setattr("agent.model.OpenAIModel", FakeOpenAIModel)

    model = runner.build_model(
        {"id": "t", "job_id": "job_001"},
        "real",
    )

    assert model.provider == "openai"


def test_ollama_real_provider_does_not_require_api_key(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "ollama")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    assert runner._validate_real_provider_configuration() is None


def test_groq_real_provider_requires_groq_key(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "groq")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    assert "GROQ_API_KEY" in runner._validate_real_provider_configuration()


def test_openai_real_provider_requires_openai_key(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert "OPENAI_API_KEY" in runner._validate_real_provider_configuration()


def test_unknown_real_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "unknown-provider")

    assert "Unsupported" in runner._validate_real_provider_configuration()
