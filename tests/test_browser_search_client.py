"""
Tests for BrowserSearchClient — all offline.

browser_use.Agent and browser_use.llm.ChatOpenAI are monkeypatched so no
real browser is launched and no API keys are needed.
"""
import pytest

import browser_use
import browser_use.llm

from agent.tools.clients import BrowserSearchClient
from agent.tools.search import _get_search_client, FakeSearchClient


# ---------------------------------------------------------------------------
# Stubs
# ---------------------------------------------------------------------------

class _FakeJob:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _FakeOutput:
    def __init__(self, jobs):
        self.jobs = [_FakeJob(**j) for j in jobs]


class _FakeHistory:
    def __init__(self, jobs):
        self._jobs = jobs

    @property
    def structured_output(self):
        return _FakeOutput(self._jobs) if self._jobs is not None else None


_SAMPLE_JOBS = [
    {
        "job_id": "job_001",
        "title": "AI Engineer",
        "company": "TechCo",
        "location": "Remote",
        "url": "https://www.keejob.com/jobs/job_001",
        "snippet": "Build AI systems.",
    },
    {
        "job_id": "job_002",
        "title": "Data Scientist",
        "company": "DataCorp",
        "location": "Tunis",
        "url": "https://www.keejob.com/jobs/job_002",
        "snippet": "Analyze data.",
    },
]


@pytest.fixture()
def mock_browser_use(monkeypatch):
    """Patch browser_use.Agent and browser_use.llm.ChatOpenAI to avoid real network calls."""

    class _FakeAgent:
        def __init__(self, task, llm, output_model_schema=None, **kwargs):
            pass

        async def run(self, max_steps=20, timeout=120, **kwargs):
            return _FakeHistory(_SAMPLE_JOBS)

    class _FakeChatOpenAI:
        def __init__(self, model="", api_key="", **kwargs):
            pass

    monkeypatch.setattr(browser_use, "Agent", _FakeAgent)
    monkeypatch.setattr(browser_use.llm, "ChatOpenAI", _FakeChatOpenAI)


# ---------------------------------------------------------------------------
# BrowserSearchClient.search
# ---------------------------------------------------------------------------

def test_browser_search_returns_list(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("AI engineer", "keejob")
    assert isinstance(results, list)


def test_browser_search_returns_expected_count(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("AI engineer", "keejob")
    assert len(results) == 2


def test_browser_search_result_has_required_keys(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("AI engineer", "keejob")
    required = {"job_id", "title", "company", "location", "url", "site", "snippet"}
    for r in results:
        assert required <= r.keys(), f"Missing keys: {required - r.keys()}"


def test_browser_search_site_field_matches_argument(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("AI engineer", "keejob")
    assert all(r["site"] == "keejob" for r in results)


def test_browser_search_first_title(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("AI engineer", "keejob")
    assert results[0]["title"] == "AI Engineer"


def test_browser_search_second_company(mock_browser_use):
    client = BrowserSearchClient()
    results = client.search("data", "keejob")
    assert results[1]["company"] == "DataCorp"


def test_browser_search_none_output_returns_empty(monkeypatch):
    """When structured_output is None, return an empty list."""

    class _FakeAgentNone:
        def __init__(self, task, llm, **kwargs):
            pass

        async def run(self, **kwargs):
            return _FakeHistory(None)

    class _FakeLLM:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr(browser_use, "Agent", _FakeAgentNone)
    monkeypatch.setattr(browser_use.llm, "ChatOpenAI", _FakeLLM)

    client = BrowserSearchClient()
    results = client.search("anything", "keejob")
    assert results == []


def test_browser_search_empty_jobs_list(monkeypatch):
    """Agent returns structured_output with empty jobs list."""

    class _FakeAgentEmpty:
        def __init__(self, task, llm, **kwargs):
            pass

        async def run(self, **kwargs):
            return _FakeHistory([])

    class _FakeLLM:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr(browser_use, "Agent", _FakeAgentEmpty)
    monkeypatch.setattr(browser_use.llm, "ChatOpenAI", _FakeLLM)

    client = BrowserSearchClient()
    results = client.search("anything", "keejob")
    assert results == []


# ---------------------------------------------------------------------------
# _get_search_client factory
# ---------------------------------------------------------------------------

def test_get_search_client_fake_mode(monkeypatch):
    monkeypatch.setenv("WEB_MODE", "fake")
    client = _get_search_client()
    assert isinstance(client, FakeSearchClient)


def test_get_search_client_default_is_fake(monkeypatch):
    monkeypatch.delenv("WEB_MODE", raising=False)
    client = _get_search_client()
    assert isinstance(client, FakeSearchClient)


def test_get_search_client_live_returns_browser_client(monkeypatch):
    monkeypatch.setenv("WEB_MODE", "live")
    client = _get_search_client()
    assert isinstance(client, BrowserSearchClient)


def test_get_search_client_replay_mode_is_fake(monkeypatch):
    monkeypatch.setenv("WEB_MODE", "replay")
    client = _get_search_client()
    assert isinstance(client, FakeSearchClient)


def test_groq_browser_adapter_returns_structured_jobs(monkeypatch):
    monkeypatch.setenv("CV_AGENT_MODEL", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    class GroqAgent:
        def __init__(self, task, llm, browser, output_model_schema, use_vision, **options):
            assert getattr(llm, "model", llm) in ("openai/gpt-oss-20b", "groq:openai/gpt-oss-20b")
            assert not use_vision
            assert options.get("judge", options.get("use_judge")) is False
            if "use_judge" in options:
                actions = options["tools"].registry.registry.actions
                assert "navigate" in actions and "done" in actions
                assert "upload_file" not in actions and "extract" not in actions
                assert options["max_clickable_elements_length"] == 8000
            self.schema = output_model_schema

        async def run(self, **kwargs):
            from types import SimpleNamespace

            return SimpleNamespace(structured_output=self.schema(jobs=_SAMPLE_JOBS))

    monkeypatch.setattr(browser_use, "Agent", GroqAgent)
    assert len(BrowserSearchClient().search("Python", "keejob")) == 2


def test_groq_search_rejects_offline_fallback(monkeypatch):
    from agent.tools.search import find_jobs

    monkeypatch.setenv("CV_AGENT_MODEL", "groq")
    monkeypatch.setenv("WEB_MODE", "fake")
    result = find_jobs("Python", "keejob")
    assert "error" in result and "WEB_MODE=live" in result["message"]


@pytest.mark.parametrize("failure, code", [
    (TimeoutError(), "TIMEOUT"),
    pytest.param("blocked", "SITE_BLOCKED", id="blocked"),
])
def test_search_reports_browser_failures(failure, code):
    from agent.tools.clients import BrowserSearchBlockedError
    from agent.tools.search import find_jobs

    class FailedClient:
        def search(self, query, site):
            if failure == "blocked":
                raise BrowserSearchBlockedError("The site blocked automation.")
            raise failure

    assert find_jobs("Python", "keejob", _client=FailedClient())["error"] == code


def test_native_groq_browser_limits_requested_tokens(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from agent.tools.clients import _browser_agent_options

    try:
        from browser_use.llm import ChatGroq
    except ImportError:
        pytest.skip("Native ChatGroq is available in Browser Use 0.11.13.")

    monkeypatch.setenv("CV_AGENT_MODEL", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    create = AsyncMock()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(ChatGroq, "get_client", lambda self: client)

    options = _browser_agent_options("SEARCH_LLM_MODEL")
    completions = options["llm"].get_client().chat.completions
    asyncio.run(completions.create(model="openai/gpt-oss-20b", messages=[]))
    assert create.call_args.kwargs["max_completion_tokens"] == 1400
    assert create.call_args.kwargs["reasoning_effort"] == "low"
    assert "href" in options["include_attributes"]


@pytest.mark.parametrize("site, path, field", [
    ("tanitjobs", "/jobs/", "keywords[all_words]"),
    ("keejob", "/offres-emploi/", "keywords"),
    ("weworkremotely", "/remote-jobs/search", "term"),
])
def test_browser_starts_on_public_search_page(monkeypatch, site, path, field):
    from urllib.parse import parse_qs, urlsplit

    from agent.sites import host_for

    client = BrowserSearchClient()
    monkeypatch.setattr(client, "_search", lambda query, source, url: url)
    url = urlsplit(client.search("Python & SQL", site))
    assert url.hostname == host_for(site) and url.path == path
    assert parse_qs(url.query)[field] == ["Python & SQL"]
