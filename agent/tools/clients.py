"""
PostingClient / SearchClient real and fake implementations.

WEB_MODE controls which client is used:
  fake   – FakePostingClient / FakeSearchClient (offline, default)
  replay – FakePostingClient reads from sandbox/snapshots/ for real-site URLs (W7)
  live   – FirecrawlPostingClient (W4) / BrowserSearchClient (W3)

Real clients (Firecrawl, Browser Use, OpenAI) are created ONLY in this file and
are never constructed in tests.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Protocol, runtime_checkable
from urllib.parse import urlencode, urlparse

from agent.config import groq_model_id, model_provider
from agent.errors import make_error, NOT_FOUND, PORTAL_DOWN
from sandbox.faults import check_fault
from sandbox.portal import Portal


@runtime_checkable
class PostingClient(Protocol):
    """Protocol for all posting fetch clients."""

    def fetch(self, url: str) -> dict:
        """
        Fetch a job posting from the given URL.

        Returns one of:
          {"markdown": str, "url": str, ...}  — success (extra keys allowed for internal use)
          {"error": str, "message": str, ...}  — error dict
        """
        ...


def _extract_own_job_id(url: str) -> str | None:
    """Extract the job_id from an own-site /jobs/<job_id> URL, or None."""
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    if len(parts) == 2 and parts[0] == "jobs":
        return parts[1]
    return None


def _posting_to_markdown(posting: dict) -> str:
    """Serialise a sandbox posting dict to simple markdown for the protocol contract."""
    lines = [
        f"# {posting.get('title', 'Unknown Title')}",
        f"**Company:** {posting.get('company', 'Unknown')}",
        "",
        "## Requirements",
    ]
    for req in posting.get("requirements", []):
        lines.append(f"- {req}")
    lines += ["", "## Description", posting.get("text", "")]
    return "\n".join(lines)


class FakePostingClient:
    """
    Offline posting client backed by sandbox/postings/.

    For own-site URLs (http://host/jobs/<job_id>), reads the posting JSON
    from the sandbox and returns it alongside the markdown representation.
    For all other URLs, returns NOT_FOUND (snapshot support added in W7).
    """

    def __init__(self, sandbox_dir: str | None = None):
        self._portal = Portal(sandbox_dir=sandbox_dir)

    def fetch(self, url: str) -> dict:
        fault = check_fault("read", self._portal.state_dir)
        if fault is not None:
            return fault

        job_id = _extract_own_job_id(url)
        if job_id is not None:
            posting = self._portal.get_posting(job_id)
            if posting is None:
                return make_error(NOT_FOUND, f"Job posting {job_id!r} was not found in the sandbox")
            return {
                "markdown": _posting_to_markdown(posting),
                "url": url,
                "_posting": posting,
            }

        # Non-own-site URL: check snapshots/ in replay mode.
        mode = os.environ.get("WEB_MODE", "fake").lower().strip()
        if mode == "replay":
            return self._fetch_snapshot(url)

        return make_error(NOT_FOUND, f"Cannot resolve job posting from URL {url!r}")

    def _fetch_snapshot(self, url: str) -> dict:
        """Load a previously saved snapshot for *url* from sandbox/snapshots/."""
        from agent.sites import url_belongs_to_site, site_names

        h = hashlib.sha256(url.encode()).hexdigest()[:8]
        site = "ext"
        for s in site_names():
            if url_belongs_to_site(url, s):
                site = s
                break
        job_id = f"{site}-{h}"

        snapshots_dir = self._portal.postings_dir.parent / "snapshots"
        snapshot_path = snapshots_dir / f"{job_id}.json"
        if not snapshot_path.exists():
            return make_error(NOT_FOUND, f"No snapshot found for URL {url!r} (expected {snapshot_path})")

        with open(snapshot_path, encoding="utf-8") as fh:
            data = json.load(fh)

        return {"markdown": data.get("markdown", ""), "url": url}


class FirecrawlPostingClient:
    """
    Real posting client using Firecrawl (V1FirecrawlApp) to scrape job pages.

    Env vars:
      FIRECRAWL_API_KEY – required for live runs

    Error mapping:
      404 / no content          → NOT_FOUND
      401 / 403 / login/captcha → SITE_BLOCKED
      429 / 5xx / connection    → PORTAL_DOWN (retryable)
      timeout                   → TIMEOUT (retryable)
      empty markdown            → EMPTY_POSTING
    """

    def fetch(self, url: str) -> dict:
        import os
        from pathlib import Path
        from agent.config import SANDBOX_DIR
        from firecrawl import V1FirecrawlApp
        from agent.errors import PORTAL_DOWN as _PORTAL_DOWN, SITE_BLOCKED as _SITE_BLOCKED, TIMEOUT as _TIMEOUT, EMPTY_POSTING as _EMPTY_POSTING

        fault = check_fault("read", Path(SANDBOX_DIR) / "state")
        if fault is not None:
            return fault

        api_key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
        if model_provider() == "groq" and not api_key:
            from agent.errors import INVALID_ARGUMENTS

            return make_error(INVALID_ARGUMENTS, "Set FIRECRAWL_API_KEY to read live postings.")
        app = V1FirecrawlApp(api_key=api_key)
        try:
            response = app.scrape_url(url, formats=["markdown"])
        except Exception as exc:
            return _map_firecrawl_error(exc, url)

        markdown = response.markdown if response.markdown else ""
        if not markdown.strip():
            return make_error(_EMPTY_POSTING, f"No content scraped from {url!r}")

        return {"markdown": markdown, "url": url}


def _map_firecrawl_error(exc: Exception, url: str) -> dict:
    """Map a firecrawl exception to the agent error contract."""
    from agent.errors import NOT_FOUND, PORTAL_DOWN, SITE_BLOCKED, TIMEOUT, EMPTY_POSTING
    try:
        from firecrawl.v2.utils.error_handler import (
            RateLimitError, InternalServerError, UnauthorizedError,
            RequestTimeoutError, DNSResolutionError, TLSError,
            WebsiteNotSupportedError, ProviderTermsRequiredError, BadRequestError,
        )
        if isinstance(exc, RequestTimeoutError):
            return make_error(TIMEOUT, f"Firecrawl timed out scraping {url!r}: {exc}", retryable=True)
        if isinstance(exc, (UnauthorizedError, WebsiteNotSupportedError, ProviderTermsRequiredError)):
            return make_error(SITE_BLOCKED, f"Site blocked or requires login for {url!r}: {exc}", retryable=False)
        if isinstance(exc, (RateLimitError, InternalServerError)):
            return make_error(PORTAL_DOWN, f"Firecrawl error for {url!r}: {exc}", retryable=True)
        if isinstance(exc, (DNSResolutionError, TLSError)):
            return make_error(PORTAL_DOWN, f"Connection error for {url!r}: {exc}", retryable=True)
        if isinstance(exc, BadRequestError):
            # Check for 404-like message
            msg = str(exc).lower()
            if "404" in msg or "not found" in msg:
                return make_error(NOT_FOUND, f"Page not found: {url!r}", retryable=False)
            return make_error(PORTAL_DOWN, f"Bad request for {url!r}: {exc}", retryable=False)
    except ImportError:
        pass
    # Fallback: check HTTP status code if available
    status = getattr(exc, "status_code", None)
    if status == 404:
        return make_error(NOT_FOUND, f"Page not found (404): {url!r}", retryable=False)
    if status in (401, 403):
        return make_error(SITE_BLOCKED, f"Access denied ({status}): {url!r}", retryable=False)
    if status == 429 or (status and status >= 500):
        return make_error(PORTAL_DOWN, f"Server error ({status}): {url!r}", retryable=True)
    return make_error(PORTAL_DOWN, f"Firecrawl scrape failed for {url!r}: {exc}", retryable=True)


def _browser_agent_options(openai_model_env: str) -> dict:
    if model_provider() == "groq":
        if not os.environ.get("GROQ_API_KEY", "").strip():
            raise EnvironmentError("Set GROQ_API_KEY to use Groq with Browser Use.")
        from browser_use import Browser

        try:
            from browser_use.llm import ChatGroq
        except ImportError:
            # Browser Use 1.x accepts Pydantic AI references instead of ChatGroq.
            try:
                import pydantic_ai.models.groq
            except ImportError as exc:
                raise RuntimeError("Install pydantic-ai-slim[groq] for Browser Use Groq support.") from exc
            return {
                "llm": f"groq:{groq_model_id()}",
                "browser": Browser("chromium", headless=True),
                "use_vision": False,
                "judge": False,
            }
        from browser_use.dom.views import DEFAULT_INCLUDE_ATTRIBUTES

        class BoundedChatGroq(ChatGroq):
            def get_client(self):
                client = super().get_client()
                create = client.chat.completions.create

                async def complete(**kwargs):
                    # Groq counts the requested output allowance against the TPM limit.
                    # Browser Use 0.11 leaves that allowance unset in ChatGroq.
                    kwargs.setdefault("max_completion_tokens", 1400)
                    if self.model in ("openai/gpt-oss-20b", "openai/gpt-oss-120b"):
                        kwargs.setdefault("reasoning_effort", "low")
                    return await create(**kwargs)

                client.chat.completions.create = complete
                return client

        return {
            "llm": BoundedChatGroq(
                model=groq_model_id(), api_key=os.environ["GROQ_API_KEY"].strip(),
                timeout=25, max_retries=2,
            ),
            "browser": Browser(headless=True),
            "use_vision": False,
            "use_judge": False,
            "include_attributes": [*DEFAULT_INCLUDE_ATTRIBUTES, "href"],
            "max_history_items": 6,
        }

    from browser_use.llm import ChatOpenAI

    model = os.environ.get(openai_model_env, "gpt-4o-mini")
    return {"llm": ChatOpenAI(model=model, api_key=os.environ.get("OPENAI_API_KEY", ""))}


class BrowserSearchBlockedError(RuntimeError):
    """The job board denied public browsing."""


class BrowserSearchClient:
    """Search with the configured OpenAI or Groq Browser Use model."""

    def search(self, query: str, site: str) -> list[dict]:
        from agent.sites import host_for

        host = host_for(site)
        search_pages = {
            "tanitjobs": (
                "/jobs/",
                {"action": "search", "keywords[all_words]": query, "listing_type[equal]": "Job"},
            ),
            "keejob": ("/offres-emploi/", {"keywords": query}),
            "weworkremotely": ("/remote-jobs/search", {"term": query}),
        }
        path, params = search_pages.get(site, ("", {}))
        start_url = f"https://{host}{path}"
        if params:
            start_url += "?" + urlencode(params)
        return self._search(query, site, start_url)

    def _search(self, query: str, site: str, start_url: str) -> list[dict]:
        import asyncio
        from pydantic import BaseModel
        from browser_use import Agent

        class _JobResult(BaseModel):
            job_id: str = ""
            title: str = ""
            company: str = ""
            location: str = ""
            employment_type: str = ""
            url: str = ""
            snippet: str = ""

        class _SearchOutput(BaseModel):
            jobs: list[_JobResult] = []
            blocked: bool = False

        task = (
            f"Navigate to {start_url} and search for public job listings matching {query!r}. "
            "Collect matching listings directly if the current page shows them. Return up to "
            "10 jobs with titles, companies, locations, employment types when shown, short snippets, and absolute URLs "
            "from actual posting links. Resolve relative hrefs against the current page. "
            "Return structured results as soon as the listing data is visible. "
            "Do not sign in, open application forms, or submit anything. "
            "If access is blocked by a CAPTCHA, login requirement, or denial page, stop "
            "and return blocked=true with an empty jobs list."
        )

        groq = model_provider() == "groq"

        async def run_search():
            options = _browser_agent_options("SEARCH_LLM_MODEL")
            if groq and not isinstance(options["llm"], str):
                from browser_use import Tools

                # The native Groq adapter sends the browser snapshot and action schema
                # together. Keep both inside the provider's request token budget.
                tools = Tools()
                allowed = {"navigate", "click", "input", "scroll", "send_keys", "go_back", "wait", "done"}
                for action in tools.registry.registry.actions.keys() - allowed:
                    tools.registry.exclude_action(action)
                options.update(
                    tools=tools,
                    flash_mode=True,
                    enable_planning=False,
                    max_clickable_elements_length=8000,
                )
            agent = Agent(task=task, output_model_schema=_SearchOutput, **options)
            return await asyncio.wait_for(agent.run(max_steps=20), timeout=120)

        try:
            history = asyncio.run(run_search())
            output = history.structured_output
        except TimeoutError:
            raise TimeoutError("Browser Use search timed out after 120 seconds.") from None
        except EnvironmentError:
            raise
        except Exception as exc:
            if groq:
                raise RuntimeError(
                    "Browser Use with Groq failed. Check GROQ_API_KEY, GROQ_MODEL, "
                    "provider limits, and local Chromium."
                ) from exc
            raise
        if getattr(output, "blocked", False):
            raise BrowserSearchBlockedError("The site blocked automation or required login.")
        unsuccessful = getattr(history, "is_successful", lambda: None)() is False
        if output is None or (groq and unsuccessful and not output.jobs):
            if getattr(history, "status", None) == "timeout":
                raise TimeoutError("Browser Use search timed out.")
            if groq:
                errors = getattr(history, "errors", lambda: [])()
                if any(
                    "rate_limit_exceeded" in str(error).lower() or "request too large" in str(error).lower()
                    for error in errors
                ):
                    raise RuntimeError("Groq's token rate limit interrupted Browser Use search.")
                raise RuntimeError("Browser Use with Groq did not return structured job results.")
            return []
        return [
            {
                "job_id": job.job_id,
                "title": job.title,
                "company": job.company,
                "location": job.location,
                **({"employment_type": job.employment_type} if getattr(job, "employment_type", "") else {}),
                "url": job.url,
                "site": site,
                "snippet": job.snippet,
            }
            for job in output.jobs
        ]


class BrowserSubmitClient:
    """Drive the existing sandbox apply page after the caller obtains approval."""

    def submit(self, job_id: str, apply_url: str) -> dict:
        import asyncio
        from pydantic import BaseModel
        from browser_use import Agent


        class _SubmitResult(BaseModel):
            status: str = ""
            application_id: str = ""

        task = (
            f"Go to {apply_url}. "
            f"Find the button with id 'submit-application' and click it. "
            f"Wait for the JSON confirmation response. "
            f"Extract the status and application_id from the response."
        )

        agent = Agent(
            task=task,
            output_model_schema=_SubmitResult,
            **_browser_agent_options("SUBMIT_LLM_MODEL"),
        )
        async def run_submit():
            return await asyncio.wait_for(agent.run(max_steps=10), timeout=60)

        history = asyncio.run(run_submit())
        output = history.structured_output

        if output is None or output.status != "submitted":
            return make_error(PORTAL_DOWN, f"Browser submit to {apply_url!r} did not confirm submission")

        return {
            "status": "submitted",
            "application_id": output.application_id or f"app_{job_id}",
        }
