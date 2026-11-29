
"""
Chainlit UI for the CV-tailoring agent.

Run:
    python -m chainlit run ui/app.py

Models:
    CV_AGENT_MODEL=fake
    CV_AGENT_MODEL=openai
    CV_AGENT_MODEL=groq
    CV_AGENT_MODEL=ollama
"""

import asyncio
import concurrent.futures
import contextvars
import os
import re
from pathlib import Path

from chainlit import on_chat_start as register_chat_start

from ui.workflow_ui import active_workspace, cl, publish

from agent.chat_checkpoint import ChatCheckpoint
from agent.config import (
    CHECKPOINT_TIMEOUT_SECONDS,
    DEFAULT_OPENAI_MODEL,
    MAX_STEPS_PER_SESSION,
    SANDBOX_DIR,
    model_provider,
    web_mode,
)
from agent.fake_model import FakeModel
from agent.cv_upload import (
    CvUploadError,
    MAX_PDF_BYTES,
    save_session_cv,
)
from agent.logger import AgentLogger
from agent.model import OpenAIModel
from agent.session import Session
from agent.tools.reads import (
    CV_PATH_OVERRIDE,
    JOB_POSTING_OVERRIDE,
)
from agent.tools.writes import DRAFT_DIR_OVERRIDE
from ui.logic import (
    APPROVAL_PENDING_REPLY,
    check_credentials,
    format_status_line,
    format_stop_message,
    get_output_files,
    map_tool_error,
    parse_slash_command,
    render_untrusted,
)


# ============================================================
# Model selection
# ============================================================

def _fake_model():
    response = {
        "type": "final",
        "content": (
            "Offline mode is active. Use `/jobs Python` to select a fixture job, "
            "then upload your CV and use `/match`."
        ),
    }
    return FakeModel([response] * MAX_STEPS_PER_SESSION)


def _build_model():
    provider = model_provider(default="fake")

    if provider == "fake":
        return _fake_model(), None

    if provider == "ollama":
        # Ollama runs locally and does not require an OpenAI API key.
        # Do not silently fall back to fake mode if it is unavailable.
        try:
            return OpenAIModel(provider="ollama"), None
        except (EnvironmentError, ImportError, ValueError) as exc:
            return None, f"Ollama initialization failed: {exc}"
        except Exception:
            return None, (
                "Ollama initialization failed. Check that Ollama is running "
                "and verify OLLAMA_BASE_URL and OLLAMA_MODEL, then restart Chainlit."
            )

    if provider == "groq":
        try:
            return OpenAIModel(provider="groq"), None
        except (EnvironmentError, ImportError) as exc:
            return None, str(exc)
        except Exception:
            return None, (
                "Groq initialization failed. Check GROQ_API_KEY and GROQ_MODEL, "
                "then restart Chainlit."
            )

    if provider != "openai":
        return _fake_model(), (
            "Set CV_AGENT_MODEL to fake, openai, groq, or ollama. "
            "Using offline mode."
        )

    if not os.environ.get("OPENAI_API_KEY", "").strip():
        return _fake_model(), (
            "Set OPENAI_API_KEY and restart Chainlit to enable OpenAI. "
            "Using offline mode."
        )

    model_id = os.environ.get("OPENAI_MODEL", "").strip() or DEFAULT_OPENAI_MODEL

    try:
        return OpenAIModel(model=model_id), None
    except ImportError as exc:
        return _fake_model(), f"{exc}. Using offline mode."
    except Exception:
        return _fake_model(), (
            "OpenAI initialization failed. Check OPENAI_API_KEY and OPENAI_MODEL, "
            "then restart Chainlit. Using offline mode."
        )


# ============================================================
# Authentication
# ============================================================

if (
    os.environ.get("APP_USERNAME")
    and os.environ.get("APP_PASSWORD")
):

    @cl.password_auth_callback
    def auth_callback(username: str, password: str):

        valid = check_credentials(
            username,
            password,
            os.environ.get("APP_USERNAME"),
            os.environ.get("APP_PASSWORD"),
        )

        if valid:
            return cl.User(
                identifier=username,
                metadata={"role": "candidate"},
            )

        return None


# ============================================================
# Chat initialization
# ============================================================

# Chainlit's CLI requires a lifecycle callback even with a custom frontend.
@register_chat_start
async def on_chat_start():

    model, warning = _build_model()

    # Reuse the existing model for document generation.
    cl.user_session.set("generation_model", model)
    cl.user_session.set("message_lock", asyncio.Lock())

    if warning:
        await cl.Message(
            content=f"⚠️ {warning}"
        ).send()

    loop = asyncio.get_running_loop()
    ctx_holder = {"ctx": None}

    cl.user_session.set("ctx_holder", ctx_holder)
    cl.user_session.set("approval_pending", False)
    cl.user_session.set("approval_msg", None)

    cl.user_session.set("selected_job", None)
    cl.user_session.set("selected_job_description", None)
    cl.user_session.set("selected_job_markdown", None)
    cl.user_session.set("cv_path", None)

    cl.user_session.set("generated_cv", None)
    cl.user_session.set("generated_cover_letter", None)

    # --------------------------------------------------------
    # Human approval callback
    # --------------------------------------------------------

    def present_fn(review_text: str) -> None:

        ctx = ctx_holder.get("ctx")
        done = concurrent.futures.Future()

        async def _post():

            cl.user_session.set(
                "approval_pending", True
            )

            done.set_result(None)

            try:
                approved = await _ask_approval(
                    review_text
                )
            except Exception:
                approved = False
            finally:
                cl.user_session.set(
                    "approval_pending", False
                )

            if approved:
                await cl.Message(
                    content="✅ **Approved.** Submitting…"
                ).send()
            else:
                await cl.Message(
                    content=(
                        "❌ **Not approved.** "
                        "Submission cancelled."
                    )
                ).send()

            checkpoint.submit_decision(approved)

        if ctx is not None:

            loop.call_soon_threadsafe(
                lambda: loop.create_task(
                    _post(),
                    context=ctx,
                )
            )

        else:

            asyncio.run_coroutine_threadsafe(
                _post(),
                loop,
            )

        done.result(timeout=30)

    checkpoint = ChatCheckpoint(
        present_fn=present_fn,
        timeout_seconds=CHECKPOINT_TIMEOUT_SECONDS,
    )

    session = Session(
        model=model,
        checkpoint=checkpoint,
        logger=AgentLogger(),
    )

    cl.user_session.set("session", session)
    cl.user_session.set("checkpoint", checkpoint)
    cl.user_session.set("loop", loop)


# ============================================================
# Approval dialog
# ============================================================

async def _ask_approval(review_text: str) -> bool:

    safe_review = render_untrusted(
        review_text,
        max_chars=24000,
    )

    response = await cl.AskActionMessage(
        content=(
            "**Application Review**\n\n"
            + safe_review
            + "\n\n"
            "Use the buttons below to approve "
            "or reject this submission."
        ),
        actions=[
            cl.Action(
                name="ask_approve",
                payload={"value": "approve"},
                label="✅ Approve",
            ),
            cl.Action(
                name="ask_reject",
                payload={"value": "reject"},
                label="❌ Reject",
            ),
        ],
        timeout=int(CHECKPOINT_TIMEOUT_SECONDS) + 5,
        raise_on_timeout=False,
    ).send()

    return (
        bool(response)
        and response.get("name") == "ask_approve"
    )


# ============================================================
# Job search and posting extraction
# ============================================================

_JOB_SOURCES = {
    "tanitjobs": "Tanitjobs",
    "keejob": "Keejob",
    "weworkremotely": "We Work Remotely",
}


async def _handle_job_search(query: str) -> None:

    if cl.user_session.get(
        "approval_pending", False
    ):
        await cl.Message(
            content=APPROVAL_PENDING_REPLY
        ).send()
        return

    query = query.strip()

    if not query or len(query) > 200:
        await cl.Message(
            content="Use `/jobs Python` to search for jobs."
        ).send()
        return

    provider = model_provider()
    groq = provider == "groq"

    try:
        live = web_mode() == "live"
    except ValueError as exc:
        await cl.Message(content=str(exc)).send()
        return

    # Live browser-based search is not part of the initial Ollama integration.
    if live and provider == "ollama":
        await cl.Message(
            content=(
                "Live job search is not yet configured for the Ollama provider. "
                "Set WEB_MODE=fake for fixture-based job search."
            )
        ).send()
        return

    key_name = "GROQ_API_KEY" if groq else "OPENAI_API_KEY"

    if live and not os.environ.get(key_name, "").strip():
        await cl.Message(
            content=f"Set {key_name} and restart Chainlit to use live job search."
        ).send()
        return

    from agent.tools.search import find_jobs

    publish("status", text="Searching job platforms...")

    await cl.Message(
        content=f"?? Searching Tanitjobs, Keejob, and We Work Remotely for **{query}**..."
    ).send()

    results = await asyncio.gather(
        *(asyncio.to_thread(find_jobs, query, site) for site in _JOB_SOURCES),
        return_exceptions=True,
    )

    jobs = []
    unavailable = []
    source_errors = []

    for site, result in zip(_JOB_SOURCES, results):
        if isinstance(result, Exception) or "error" in result:
            unavailable.append(_JOB_SOURCES[site])
            reason = result["message"] if isinstance(result, dict) else "Search failed."
            source_errors.append(f"{_JOB_SOURCES[site]} - {reason}")
        else:
            jobs.extend(result.get("jobs", [])[:5])

    if unavailable:
        detail = "Search unavailable for " + ", ".join(unavailable) + "."
        detail += "\n\n" + "\n\n".join(source_errors)
        await cl.Message(content=detail).send()

    if not jobs:
        await cl.Message(
            content="No jobs found. Try another keyword."
        ).send()
        return

    publish("jobs", jobs=jobs)


async def _select_job(selected_job, live):
    from agent.sites import url_belongs_to_site

    if not url_belongs_to_site(
        selected_job["url"],
        selected_job["site"],
    ):
        await cl.Message(
            content="Invalid or unauthorized job URL."
        ).send()
        return

    if live and not os.environ.get("FIRECRAWL_API_KEY", "").strip():
        await cl.Message(
            content="Set FIRECRAWL_API_KEY and restart Chainlit to read live job postings."
        ).send()
        return

    await cl.Message(
        content=(
            f"✅ **Selected job:** {selected_job['title']}\n\n"
            f"**Company:** {selected_job['company']}\n\n"
            f"**URL:** {selected_job['url']}\n\n"
            "Reading the job description..."
        )
    ).send()

    # --------------------------------------------------------
    # Posting extraction
    # --------------------------------------------------------

    publish("status", text="Reading job description...")

    from agent.tools.reads import fetch_job_posting, read_job_posting

    try:
        extraction = await asyncio.to_thread(
            fetch_job_posting,
            selected_job["url"],
        )

    except Exception as exc:
        await cl.Message(
            content=f"Job posting could not be read: {exc}"
        ).send()
        return

    if "error" in extraction:
        await cl.Message(
            content=(
                "Job posting could not be read: "
                + str(
                    extraction.get(
                        "message", "Unknown error"
                    )
                )
            )
        ).send()
        return

    markdown = extraction.get("markdown", "")
    token = JOB_POSTING_OVERRIDE.set((selected_job["url"], markdown))
    try:
        posting = read_job_posting(selected_job["url"])
    finally:
        JOB_POSTING_OVERRIDE.reset(token)

    if "error" in posting:
        await cl.Message(content=posting["message"]).send()
        return

    job_description = posting["text"]
    selected_job = {**selected_job, "job_id": posting["job_id"]}
    cl.user_session.set("selected_job", selected_job)
    cl.user_session.set("generated_cv", None)
    cl.user_session.set("generated_cover_letter", None)

    cl.user_session.set(
        "selected_job_description",
        job_description,
    )
    cl.user_session.set(
        "selected_job_markdown",
        markdown,
    )

    publish("selected", job=selected_job, description=job_description)


# ============================================================
# Direct CV-to-job matching
# ============================================================

async def _handle_skill_match() -> None:

    if cl.user_session.get(
        "approval_pending", False
    ):
        await cl.Message(
            content=APPROVAL_PENDING_REPLY
        ).send()
        return

    selected_job = cl.user_session.get("selected_job")
    markdown = cl.user_session.get(
        "selected_job_markdown"
    )
    cv_path = cl.user_session.get("cv_path")

    if (
        not isinstance(selected_job, dict)
        or not isinstance(markdown, str)
        or not markdown.strip()
    ):
        await cl.Message(
            content="Select a job first using `/jobs Python`."
        ).send()
        return

    if not cv_path:
        await cl.Message(
            content=(
                "Upload your `.md`, `.txt`, or text-based `.pdf` CV first. "
                "Attach the actual file, not only its name."
            )
        ).send()
        return

    from agent.sites import url_belongs_to_site
    from agent.tools.reads import (
        read_job_posting,
        read_master_cv,
        match_skills,
    )

    url = selected_job.get("url", "")

    if not url_belongs_to_site(url, selected_job["site"]):
        await cl.Message(
            content="The selected job URL is not authorized."
        ).send()
        return

    publish("status", text="Analyzing your CV and comparing skills...")

    def run_matching():

        cv_token = CV_PATH_OVERRIDE.set(
            Path(cv_path)
        )

        job_token = JOB_POSTING_OVERRIDE.set(
            (url, markdown)
        )

        try:
            job = read_job_posting(url)

            if not isinstance(job, dict):
                return {
                    "error": "Invalid job posting response."
                }

            if "error" in job:
                return {"error": f"Job: {job}"}

            cv = read_master_cv()

            if not isinstance(cv, dict):
                return {"error": "Invalid CV response."}

            if "error" in cv:
                return {"error": f"CV: {cv}"}

            if not job.get("requirements"):
                return {
                    "error": "No job requirements were extracted."
                }

            if not isinstance(cv.get("text"), str):
                return {
                    "error": "CV text could not be read."
                }

            matching = match_skills(
                cv["text"], job
            )

            if not isinstance(matching, dict):
                return {
                    "error": "Invalid matching response."
                }

            if "error" in matching:
                return {
                    "error": f"Matching: {matching}"
                }

            return {
                "job": job,
                "matching": matching,
            }

        finally:
            JOB_POSTING_OVERRIDE.reset(job_token)
            CV_PATH_OVERRIDE.reset(cv_token)

    try:
        result = await asyncio.to_thread(
            run_matching
        )

    except Exception as exc:
        await cl.Message(
            content=(
                "Matching failed: "
                f"{type(exc).__name__}: {exc}"
            )
        ).send()
        return

    if "error" in result:
        await cl.Message(
            content=f"Matching failed: {result['error']}"
        ).send()
        return

    job = result["job"]
    matching = result["matching"]
    publish("match", job=selected_job, matching=matching if job.get("requirements") else {
        "matched": [], "missing": [], "score": None,
    })


# ============================================================
# Document generation
# ============================================================

async def _handle_generate(kind: str, *, shorten: bool = False) -> None:
    """
    Generate and save one draft document.

    Supported:
        /generate cv
        /generate letter

    This function does NOT submit an application.
    """

    if cl.user_session.get(
        "approval_pending", False
    ):
        await cl.Message(
            content=APPROVAL_PENDING_REPLY
        ).send()
        return

    kind = kind.strip().lower()

    if kind == "letter":
        kind = "cover_letter"

    if kind not in ("cv", "cover_letter"):
        await cl.Message(
            content=(
                "Use `/generate cv` or `/generate letter`."
            )
        ).send()
        return

    selected_job = cl.user_session.get(
        "selected_job"
    )

    markdown = cl.user_session.get(
        "selected_job_markdown"
    )

    cv_path = cl.user_session.get("cv_path")

    model = cl.user_session.get(
        "generation_model"
    )

    if model is None:
        await cl.Message(
            content=(
                "The configured model is unavailable. "
                "Check your model provider configuration and restart Chainlit."
            )
        ).send()
        return

    if (
        not isinstance(selected_job, dict)
        or not isinstance(markdown, str)
        or not markdown.strip()
    ):
        await cl.Message(
            content=(
                "Select a job first using `/jobs Python`."
            )
        ).send()
        return

    if not cv_path:
        await cl.Message(
            content=(
                "Upload your CV before generating documents."
            )
        ).send()
        return

    from agent.sites import url_belongs_to_site

    previous_letter = None

    if shorten:
        path = cl.user_session.get("generated_cover_letter")
        if not path or not Path(path).is_file():
            await cl.Message(
                content="Generate the cover letter first with `/generate letter`."
            ).send()
            return
        previous_letter = Path(path).read_text(encoding="utf-8")

    job_url = selected_job.get("url", "")

    if not url_belongs_to_site(
        job_url, selected_job["site"]
    ):
        await cl.Message(
            content="Selected job URL is not authorized."
        ).send()
        return

    job_id = str(
        selected_job.get("job_id", "")
    )

    from agent.document_generator import generate_document

    document_name = (
        "tailored CV"
        if kind == "cv"
        else "cover letter"
    )

    action = "Shortening the" if shorten else "Generating a"

    await cl.Message(
        content=(
            f"{action} {document_name} draft for "
            f"**{selected_job.get('company', '')}**.\n\n"
            "The document will be saved for review only."
        )
    ).send()

    # --------------------------------------------------------
    # Run generation with uploaded CV and selected posting
    # --------------------------------------------------------

    publish(
        "status",
        text="Generating tailored CV..." if kind == "cv" else "Preparing cover letter...",
    )

    def run_generation():

        cv_token = CV_PATH_OVERRIDE.set(
            Path(cv_path)
        )

        job_token = JOB_POSTING_OVERRIDE.set(
            (job_url, markdown)
        )

        try:
            return generate_document(
                model=None if isinstance(model, FakeModel) else model,
                job_url=job_url,
                job_id=job_id,
                kind=kind,
                previous_letter=previous_letter,
            )

        finally:
            JOB_POSTING_OVERRIDE.reset(job_token)
            CV_PATH_OVERRIDE.reset(cv_token)

    try:
        result = await asyncio.to_thread(
            run_generation
        )

    except Exception as exc:
        await cl.Message(
            content=(
                "Generation failed: "
                f"{type(exc).__name__}: {exc}"
            )
        ).send()
        return

    if not isinstance(result, dict):
        await cl.Message(
            content="Generation failed: Invalid result."
        ).send()
        return

    if "error" in result:
        await cl.Message(
            content=(
                f"Generation failed: {result['error']}"
            )
        ).send()
        return

    # --------------------------------------------------------
    # Store generated document reference
    # --------------------------------------------------------

    cl.user_session.set(
        f"generated_{kind}",
        result.get("path"),
    )

    # --------------------------------------------------------
    # Display generated document
    # --------------------------------------------------------

    publish(
        "draft",
        job=selected_job,
        kind_name=kind,
        filename=Path(result["path"]).name,
        text=result["text"],
    )


# ============================================================
# Main Chainlit message handler
# ============================================================

async def on_message(message):
    if cl.user_session.get("approval_pending", False):
        await cl.Message(content=APPROVAL_PENDING_REPLY).send()
        return

    async with cl.user_session.get("message_lock"):
        token = DRAFT_DIR_OVERRIDE.set(cl.user_session.get("draft_dir"))
        try:
            await _handle_message(message)
        finally:
            DRAFT_DIR_OVERRIDE.reset(token)


async def _handle_message(message):

    text = (message.content or "").strip()

    # --------------------------------------------------------
    # 1. Keejob search
    # --------------------------------------------------------

    if text == "/jobs" or text.startswith("/jobs "):
        await _handle_job_search(text[5:])
        return

    # --------------------------------------------------------
    # 2. Generic slash commands
    #
    # IMPORTANT:
    # /match and /generate must bypass this handler.
    # --------------------------------------------------------

    command, args = parse_slash_command(text)

    if command and command not in (
        "match",
        "generate",
    ):
        await _handle_slash(command, args)
        return

    # --------------------------------------------------------
    # 3. Prevent text-based approval
    # --------------------------------------------------------

    if cl.user_session.get(
        "approval_pending", False
    ):
        await cl.Message(
            content=APPROVAL_PENDING_REPLY
        ).send()
        return

    # --------------------------------------------------------
    # 4. Process uploaded CV files FIRST
    # --------------------------------------------------------

    uploaded = [
        element
        for element in (message.elements or [])
        if getattr(element, "path", None)
    ]

    if uploaded:

        try:
            try:
                with open(uploaded[0].path, "rb") as file:
                    data = file.read(MAX_PDF_BYTES + 1)
            except OSError:
                raise CvUploadError(
                    "The attachment could not be read. Please upload it again."
                ) from None

            cv_path = await asyncio.to_thread(
                save_session_cv,
                cl.user_session.get("chat_storage_id"),
                uploaded[0].name,
                data,
            )

            cl.user_session.set(
                "cv_path", str(cv_path)
            )

            active_workspace.get().uploaded(
                uploaded[0].name,
                data,
                Path(cv_path),
            )

            # Clear document references when the CV changes.
            cl.user_session.set("generated_cv", None)
            cl.user_session.set(
                "generated_cover_letter", None
            )

            await cl.Message(
                content=(
                    f"✅ CV `{uploaded[0].name}` received. "
                    "I will use it as your master CV "
                    "in this chat only."
                )
            ).send()

        except CvUploadError as exc:
            await cl.Message(
                content=f"⚠️ CV not used: {exc}"
            ).send()
            return

        if not text:
            return

    # --------------------------------------------------------
    # 5. Match skills after CV upload
    # --------------------------------------------------------

    if text == "/match":
        await _handle_skill_match()
        return

    # --------------------------------------------------------
    # 6. Generate documents after CV upload
    # --------------------------------------------------------

    if text == "/generate" or text.startswith(
        "/generate "
    ):
        kind = text[len("/generate"):].strip()
        await _handle_generate(kind)
        return

    if re.fullmatch(
        r"(?:please\s+)?(?:make (?:the|my) cover letter shorter|shorten (?:the|my) cover letter)[.!]?",
        text, re.IGNORECASE,
    ):
        await _handle_generate("cover_letter", shorten=True)
        return

    # --------------------------------------------------------
    # 7. Normal agent workflow
    # --------------------------------------------------------

    if cl.user_session.get("generation_model") is None:
        await cl.Message(
            content=(
                "The configured model is unavailable. "
                "Check your model provider configuration and restart Chainlit."
            )
        ).send()
        return

    session: Session = cl.user_session.get(
        "session"
    )

    loop = cl.user_session.get("loop")

    ctx_holder = cl.user_session.get(
        "ctx_holder"
    )

    ctx_holder["ctx"] = contextvars.copy_context()

    step_queue = asyncio.Queue()

    def on_step_fn(event: dict) -> None:
        loop.call_soon_threadsafe(
            step_queue.put_nowait,
            event,
        )

    session._on_step = on_step_fn

    cv_override = cl.user_session.get("cv_path")

    selected_job = cl.user_session.get(
        "selected_job"
    )

    selected_markdown = cl.user_session.get(
        "selected_job_markdown"
    )

    has_selected_job = (
        isinstance(selected_job, dict)
        and isinstance(
            selected_job.get("url"), str
        )
        and isinstance(
            selected_markdown, str
        )
        and bool(selected_markdown.strip())
    )

    print("\n===== CHAINLIT JOB DEBUG =====")
    print(
        "Selected job:",
        selected_job.get("title")
        if isinstance(selected_job, dict)
        else None,
    )
    print(
        "Markdown available:",
        has_selected_job,
    )
    print("=============================\n")

    send_ctx = contextvars.copy_context()

    # --------------------------------------------------------
    # Worker context
    # --------------------------------------------------------

    def run_agent():

        cv_token = CV_PATH_OVERRIDE.set(
            Path(cv_override)
            if cv_override
            else None
        )

        job_token = JOB_POSTING_OVERRIDE.set(
            (
                selected_job["url"],
                selected_markdown,
            )
            if has_selected_job
            else None
        )

        try:
            agent_text = text

            if has_selected_job:

                selected_title = selected_job.get(
                    "title", ""
                )

                selected_company = selected_job.get(
                    "company", ""
                )

                selected_url = selected_job["url"]

                agent_text = (
                    "CURRENT SELECTED JOB "
                    "(verified by the application UI):\n"
                    f"Title: {selected_title}\n"
                    f"Company: {selected_company}\n"
                    f"URL: {selected_url}\n\n"
                    "The candidate already selected this "
                    "specific job in the interface.\n"
                    "Use read_job_posting with the exact "
                    "selected URL above.\n"
                    "Do not call find_jobs unless the "
                    "candidate explicitly asks for a new search.\n"
                    "Use read_master_cv for the uploaded CV.\n"
                    "For skill comparison, use match_skills "
                    "with actual tool results.\n"
                    "Do not invent skills or experience.\n"
                    "If analysis only is requested, do not "
                    "generate documents or submit an "
                    "application.\n\n"
                    "CANDIDATE REQUEST:\n"
                    f"{text}"
                )

            return session.send(agent_text)

        finally:
            JOB_POSTING_OVERRIDE.reset(job_token)
            CV_PATH_OVERRIDE.reset(cv_token)

    send_task = loop.run_in_executor(
        None,
        send_ctx.run,
        run_agent,
    )

    # --------------------------------------------------------
    # Display agent tool calls
    # --------------------------------------------------------

    while not send_task.done():

        try:
            event = await asyncio.wait_for(
                step_queue.get(),
                timeout=0.1,
            )

            await _display_step(event)

        except asyncio.TimeoutError:
            pass

    while not step_queue.empty():

        try:
            event = step_queue.get_nowait()
            await _display_step(event)

        except asyncio.QueueEmpty:
            break

    # --------------------------------------------------------
    # Final agent result
    # --------------------------------------------------------

    try:
        result = send_task.result()

    except Exception as exc:
        await cl.Message(
            content=(
                "Unexpected error: "
                f"{type(exc).__name__}: {exc}"
            )
        ).send()
        return

    await _handle_result(result, session)


# ============================================================
# Display tool step
# ============================================================

async def _display_step(event: dict) -> None:

    tool = event.get("tool", "(unknown)")

    args_summary = str(
        event.get("arguments", {})
    )[:200]

    result = event.get("result", {})

    if (
        isinstance(result, dict)
        and "error" in result
    ):
        result_summary = map_tool_error(
            result.get("error", ""),
            result.get("message", ""),
            result.get("retryable", False),
        )[:200]

    else:
        result_summary = str(result)[:200]

    async with cl.Step(name=tool) as step:
        step.input = args_summary
        step.output = result_summary


# ============================================================
# Final result
# ============================================================

async def _handle_result(
    result: dict,
    session: Session,
) -> None:

    cl.user_session.set(
        "approval_pending", False
    )

    stop_reason = result.get(
        "stop_reason", ""
    )

    answer = result.get("answer") or ""

    special = format_stop_message(
        stop_reason,
        answer,
    )

    if special:
        await cl.Message(
            content=special
        ).send()
        return

    if answer:
        await cl.Message(
            content=answer
        ).send()

    status = format_status_line(
        total_steps=session._total_steps,
        total_cost_usd=0.0,
        stop_reason=(
            stop_reason
            if stop_reason not in ("done", "")
            else None
        ),
    )

    await cl.Message(
        content=f"_{status}_"
    ).send()


# ============================================================
# Slash commands
# ============================================================

async def _handle_slash(
    command: str,
    args: str,
) -> None:

    session: Session = cl.user_session.get(
        "session"
    )

    # --------------------------------------------------------
    # /new
    # --------------------------------------------------------

    if command == "new":

        model, warning = _build_model()

        # Update the generation model after a reset.
        cl.user_session.set(
            "generation_model", model
        )

        new_session = Session(
            model=model,
            checkpoint=cl.user_session.get(
                "checkpoint"
            ),
            logger=AgentLogger(),
        )

        cl.user_session.set(
            "session", new_session
        )

        cl.user_session.set(
            "selected_job", None
        )
        cl.user_session.set(
            "selected_job_description", None
        )
        cl.user_session.set(
            "selected_job_markdown", None
        )
        cl.user_session.set(
            "generated_cv", None
        )
        cl.user_session.set(
            "generated_cover_letter", None
        )
        cl.user_session.set(
            "approval_pending", False
        )

        if warning:
            await cl.Message(
                content=f"⚠️ {warning}"
            ).send()

        await cl.Message(
            content="✨ Session reset. Start a new task!"
        ).send()

    # --------------------------------------------------------
    # /status
    # --------------------------------------------------------

    elif command == "status":

        job_id = None

        workflow_state = session._workflow_state

        if (
            workflow_state
            and isinstance(
                workflow_state.get("job"),
                dict,
            )
        ):
            job_id = workflow_state[
                "job"
            ].get("job_id")

        selected_job = cl.user_session.get(
            "selected_job"
        )

        selected_title = (
            selected_job.get("title", "none")
            if isinstance(selected_job, dict)
            else "none"
        )

        cv_path = cl.user_session.get("cv_path")

        status = format_status_line(
            total_steps=session._total_steps,
            total_cost_usd=0.0,
        )

        await cl.Message(
            content=(
                f"{status}\n\n"
                f"Workflow job: **{job_id or 'none'}**\n\n"
                f"Selected job: **{selected_title}**\n\n"
                f"CV uploaded: **{'Yes' if cv_path else 'No'}**"
            )
        ).send()

    # --------------------------------------------------------
    # /files
    # --------------------------------------------------------

    elif command == "files":

        draft_dir = cl.user_session.get("draft_dir")
        files = get_output_files(draft_dir)

        if files:

            lines = ["Generated files:"]

            for filename in files:
                path = draft_dir / filename

                if path.is_file() and path.resolve().is_relative_to(draft_dir.resolve()):
                    lines.extend([
                        f"### {filename}",
                        render_untrusted(
                            path.read_text(encoding="utf-8"),
                            max_chars=20_000,
                        ),
                    ])

            await cl.Message(content="\n\n".join(lines)).send()

        else:

            await cl.Message(
                content="No generated files found yet."
            ).send()

    # --------------------------------------------------------
    # Unknown command
    # --------------------------------------------------------

    else:

        await cl.Message(
            content=(
                f"Unknown command: `/{command}`.\n"
                "Try `/new`, `/status`, `/files`, "
                "`/jobs Python`, `/match`, "
                "`/generate cv`, or `/generate letter`."
            )
        ).send()


# Register the workspace on the Chainlit server.
from ui.workspace import install_workspace

install_workspace(on_chat_start, on_message, _select_job, _ask_approval)
