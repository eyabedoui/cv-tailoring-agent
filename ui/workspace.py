"""Same-origin workspace API and transport for the existing agent callbacks."""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import shutil
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from uuid import uuid4

from chainlit.auth import get_current_user, require_login
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from agent.config import SANDBOX_DIR, web_mode
from agent.cv_upload import MAX_PDF_BYTES, save_session_cv
from agent.tools.writes import DRAFT_DIR_OVERRIDE, PRIVATE_SIMULATED_PORTAL, submit_application
from sandbox.portal import Portal
from ui.workflow_ui import active_workspace
from ui.workspace_store import WorkspaceStore, now

WEB_ROOT = Path(__file__).with_name("web")
COOKIE = "career_workspace"
logger = logging.getLogger(__name__)
runs = {}

STATE_KEYS = (
    "selected_job", "selected_job_description", "selected_job_markdown",
    "cv_document", "cv_path", "generated_cv", "generated_cover_letter", "draft_documents",
)
STAGES = {"Saved": 0, "Skills analyzed": 1, "Documents prepared": 2, "Awaiting approval": 3, "Submitted": 4}
TOOL_STATUS = {
    "find_jobs": "Searching job platforms...",
    "read_job_posting": "Reading job description...",
    "read_master_cv": "Analyzing your CV...",
    "match_skills": "Comparing skills...",
    "save_tailored_cv": "Saving your draft...",
}


@lru_cache(maxsize=1)
def workspace_store():
    return WorkspaceStore()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def job_id(job):
    return digest(job["url"])[:24]


def guest_owner(request):
    token = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    owner = "guest-" + digest(token)
    return owner if workspace_store().guest(owner) else None


async def owner_for(request: Request, response: Response, user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and urlsplit(origin).netloc.lower() != request.url.netloc.lower()
        ):
            raise HTTPException(403, "Use this action from your workspace.")
    if user is not None:
        return "user-" + digest(user.identifier)
    if not require_login() and (owner := guest_owner(request)):
        return owner
    raise HTTPException(401, "Open the career workspace or sign in first.")


def owned(owner, kind, key):
    entry = workspace_store().get(owner, kind, key)
    if entry is None:
        raise HTTPException(404, "This item is unavailable.")
    return entry


def idle(owner):
    if owner in runs:
        raise HTTPException(409, "Wait for the current action to finish.")


class TextInput(BaseModel):
    text: str = Field(max_length=12000)
    label: str | None = Field(default=None, max_length=200)


class RenameInput(BaseModel):
    title: str = Field(min_length=1, max_length=100)


class DecisionInput(BaseModel):
    request_id: str
    action: str


class SaveJobInput(BaseModel):
    saved: bool


class JobInput(BaseModel):
    job: str
    operation: str


class WorkflowStopped(Exception):
    pass


class SessionValues(dict):
    def set(self, key, value):
        self[key] = value


class WorkspaceRun:
    def __init__(self, store, owner, conversation, data):
        self.store = store
        self.owner = owner
        self.conversation = conversation
        self.data = data
        self.portal = Portal(str(store.portal_directory(owner)))
        self.drafts = self.portal.output_dir / conversation
        self.user_session = SessionValues()
        self.status = ""
        self.pending = None
        self.stopping = False
        self.task = None

    def save(self):
        self.store.put(self.owner, "conversation", self.conversation, self.data)

    def emit(self, kind, **data):
        self.data["events"].append({"kind": kind, "id": uuid4().hex, "date": now(), **data})
        self.save()

    def publish(self, kind, **data):
        if self.stopping:
            raise WorkflowStopped
        if kind == "status":
            self.status = data["text"]
            return
        if kind == "jobs":
            data["jobs"] = [self.update_job(job) for job in data["jobs"]]
        elif kind == "selected":
            self.user_session["draft_documents"] = {}
            data["job"] = self.update_job(data["job"])
        elif kind == "match":
            job = self.update_job(data["job"], stage="Skills analyzed", match=data["matching"])
            data["job"] = job
        elif kind == "draft":
            doc_kind = data.pop("kind_name")
            content = data.pop("text")
            document = self.add_document(doc_kind, data.pop("filename"), content, job=data["job"])
            references = self.user_session.setdefault("draft_documents", {})
            references[doc_kind] = document
            stage = "Documents prepared" if {"cv", "cover_letter"} <= references.keys() else None
            self.update_job(data["job"], stage=stage, documents=list(references.values()))
            data["document"] = document
        self.emit(kind, **data)

    def update_job(self, job, stage=None, **extra):
        key = job_id(job)
        old = self.store.get(self.owner, "job", key) or {}
        result = {**old, **job, **extra}
        if stage and STAGES[stage] >= STAGES.get(old.get("stage"), -1):
            result["stage"] = stage
        self.store.put(self.owner, "job", key, result)
        return {**result, "id": key}

    def add_document(self, kind, filename, text, *, job=None, body=None):
        key = uuid4().hex
        self.store.put(self.owner, "document", key, {
            "name": Path(filename.replace("\\", "/")).name,
            "type": kind,
            "created": now(),
            "conversation": self.conversation,
            "job": job.get("title") if job else None,
            "job_key": job_id(job) if job else None,
            "preview": text,
        }, body if body is not None else text.encode("utf-8"))
        return key

    def uploaded(self, filename, data, path):
        key = self.add_document("master_cv", filename, path.read_text(encoding="utf-8"), body=data)
        self.user_session["cv_document"] = key
        self.user_session["draft_documents"] = {}
        self.emit("attachment", document=key, name=Path(filename.replace("\\", "/")).name)

    def Message(self, content="", **_):
        async def send():
            if self.stopping:
                raise WorkflowStopped
            # The workspace has its own persistent message and attachment views.
            if content:
                clean = re.sub(r"^[\U0001F300-\U0001FAFF\u2700-\u27BF\u2600-\u26FF]+[\uFE0F ]*", "", content)
                self.emit("message", role="assistant", text=clean)
        return SimpleNamespace(send=send)

    def AskActionMessage(self, content, actions, timeout, **_):
        async def send():
            if self.stopping:
                return None
            request_id = uuid4().hex
            future = asyncio.get_running_loop().create_future()
            choices = {
                action.name: {"name": action.name, "payload": action.payload, "label": action.label}
                for action in actions
            }
            self.pending = (request_id, future, choices)
            self.emit("decision", request_id=request_id, text=content, actions=list(choices.values()))
            try:
                return await asyncio.wait_for(future, timeout)
            except TimeoutError:
                return None
            finally:
                self.pending = None
        return SimpleNamespace(send=send)

    @asynccontextmanager
    async def Step(self, name, **_):
        if not self.stopping:
            self.status = TOOL_STATUS.get(name, "Working on your request...")
        yield SimpleNamespace(input="", output="")

    def restore(self):
        state = self.data["state"]
        self.user_session.update({key: state[key] for key in STATE_KEYS if key in state})
        self.user_session.update(chat_storage_id=self.conversation, draft_dir=self.drafts)
        if not self.store.get(self.owner, "document", self.user_session.get("cv_document")):
            self.user_session.update(cv_document=None, cv_path=None)
        references = self.user_session.setdefault("draft_documents", {})
        for kind, reference in list(references.items()):
            if not self.store.get(self.owner, "document", reference):
                references.pop(kind)
                self.user_session[f"generated_{kind}"] = None
        session = self.user_session["session"]
        session._history = state.get("history", [])
        session._total_steps = state.get("steps", 0)
        session._workflow_state = state.get("agent_state")

    def persist(self):
        self.data["state"] = {key: self.user_session.get(key) for key in STATE_KEYS}
        if session := self.user_session.get("session"):
            self.data["state"].update(
                history=session._history, steps=session._total_steps, agent_state=session._workflow_state,
            )
        self.save()
        if self.portal.applications_file.exists():
            applications = json.loads(self.portal.applications_file.read_text(encoding="utf-8"))
            selected = self.user_session.get("selected_job")
            if selected and selected["job_id"] in applications:
                receipt = applications[selected["job_id"]]
                self.update_job(selected, stage="Submitted", submitted=receipt["applied_at"])

    async def submit(self, ask):
        job = self.user_session.get("selected_job")
        keys = self.user_session.get("draft_documents", {})
        documents = {kind: self.store.document(self.owner, keys.get(kind)) for kind in ("cv", "cover_letter")}
        if not job or any(not document or document[0]["job_key"] != job_id(job) for document in documents.values()):
            self.emit("message", role="assistant", text="Prepare a tailored CV and cover letter for the selected job first.")
            return
        record = self.update_job(job, stage="Awaiting approval")
        self.status = "Awaiting your approval..."
        approved = await ask(
            f"Simulated application for {job['title']} at {job['company']}.\n\n"
            + "\n\n".join(document[0]["preview"] for document in documents.values())
        )
        if not approved or self.stopping:
            if record["stage"] != "Submitted":
                record["stage"] = "Documents prepared"
                self.store.put(self.owner, "job", record["id"], {k: v for k, v in record.items() if k != "id"})
            if not self.stopping:
                self.emit("message", role="assistant", text="Application cancelled.")
            return
        location = self.portal.output_dir / "submitted" / uuid4().hex
        location.mkdir(parents=True)
        names = {kind: f"{kind}_{job['job_id']}.md" for kind in documents}
        for kind, name in names.items():
            (location / name).write_bytes(documents[kind][1])
        token = DRAFT_DIR_OVERRIDE.set(location)
        try:
            result = await asyncio.to_thread(submit_application, names["cv"], names["cover_letter"], job["job_id"])
        finally:
            DRAFT_DIR_OVERRIDE.reset(token)
        if "error" in result:
            await asyncio.to_thread(shutil.rmtree, location)
            if record["stage"] != "Submitted":
                record["stage"] = "Documents prepared"
                self.store.put(self.owner, "job", record["id"], {k: v for k, v in record.items() if k != "id"})
            self.emit("message", role="assistant", text=result["message"])
        else:
            self.update_job(job, stage="Submitted", submitted=now(), documents=list(keys.values()))
            self.emit("message", role="assistant", text="Application submitted to the simulated portal.")


def route_text(text):
    value = text.strip()
    search = re.match(r"^(?:find|search(?: for)?)\s+(?:(?:me|relevant)\s+)?(?:jobs|job openings)(?:\s+(?:for|in|about))?\s+(.+)$", value, re.I)
    if search:
        return "/jobs " + search.group(1)
    if re.fullmatch(r"(?:please )?(?:find|search for) jobs[.!]?", value, re.I):
        return "/jobs"
    for pattern, command in (
        (r"(?:tailor|generate|create) (?:me )?(?:(?:my|a|the) )?(?:tailored )?(?:cv|resume)", "/generate cv"),
        (r"(?:analyze|analyse|match|compare) (?:my )?skills", "/match"),
        (r"(?:write|generate|prepare) (?:me )?(?:(?:my|a|the) )?cover letter", "/generate letter"),
        (r"(?:submit|send) (?:the |my )?application(?: for (?:this|the) job)?", "/submit"),
    ):
        if re.fullmatch(r"(?:please )?" + pattern + r"[.!]?", value, re.I):
            return command
    return value


def install_workspace(start_chat, message, select_job, ask_approval):
    from chainlit.server import app, router as chainlit_router

    if getattr(app.state, "career_workspace_installed", False):
        return
    app.state.career_workspace_installed = True
    router = APIRouter()

    @router.get("/")
    @router.get("/career")
    def home(request: Request):
        response = FileResponse(WEB_ROOT / "index.html", headers={"Cache-Control": "no-store"})
        if not require_login() and not guest_owner(request):
            token = secrets.token_urlsafe(32)
            workspace_store().guest("guest-" + digest(token), create=True)
            response.set_cookie(COOKIE, token, httponly=True, secure=request.url.scheme == "https",
                                samesite="lax", max_age=365 * 24 * 3600)
        return response

    @router.get("/career/api")
    def overview(owner=Depends(owner_for)):
        store = workspace_store()
        conversations = [
            {"id": row["id"], "title": row["title"], "updated": row["updated"]}
            for row in store.list(owner, "conversation")
        ]
        documents = [
            {key: value for key, value in row.items() if key != "preview"}
            for row in store.list(owner, "document")
        ]
        jobs = store.list(owner, "job")
        if owner not in runs:
            for job in jobs:
                if job.get("stage") == "Awaiting approval":
                    job["stage"] = "Documents prepared"
        return {"conversations": conversations, "documents": documents, "jobs": jobs,
                "authenticated": owner.startswith("user-")}

    @router.post("/career/api/conversations")
    def create(owner=Depends(owner_for)):
        return {"id": workspace_store().new_conversation(owner)}

    @router.get("/career/api/conversations/{key}")
    def get_conversation(key: str, owner=Depends(owner_for)):
        record = owned(owner, "conversation", key)
        run = runs.get(owner)
        visible = run and run.conversation == key
        references = record["state"].get("draft_documents") or {}
        return {
            "title": record["title"], "events": record["events"],
            "busy": bool(visible), "status": run.status if visible else "",
            "pending": run.pending[0] if visible and run.pending else None,
            "application_ready": all(
                workspace_store().get(owner, "document", references.get(kind))
                for kind in ("cv", "cover_letter")
            ),
        }

    @router.patch("/career/api/conversations/{key}")
    def rename(key: str, data: RenameInput, owner=Depends(owner_for)):
        idle(owner)
        record = owned(owner, "conversation", key)
        title = data.title.strip()
        if not title:
            raise HTTPException(422, "Enter a conversation name.")
        workspace_store().put(owner, "conversation", key, {**record, "title": title})
        return {"title": title}

    @router.delete("/career/api/conversations/{key}", status_code=204)
    def delete_conversation(key: str, owner=Depends(owner_for)):
        idle(owner)
        owned(owner, "conversation", key)
        store = workspace_store()
        store.delete(owner, "conversation", key)
        if re.fullmatch(r"[0-9a-f]{32}", key):
            for path in (Path(SANDBOX_DIR) / "uploads" / key, store.portal_directory(owner) / "output" / key):
                if path.is_dir():
                    shutil.rmtree(path)
        return Response(status_code=204)

    async def execute(run, operation, payload=None, label=None, attachment=None):
        context = active_workspace.set(run)
        portal_context = PRIVATE_SIMULATED_PORTAL.set(run.portal)
        try:
            await start_chat()
            run.restore()
            paths = DRAFT_DIR_OVERRIDE.set(run.drafts)
            try:
                if label:
                    run.emit("message", role="user", text=label)
                    if run.data["title"] == "New conversation":
                        run.data["title"] = label[:70]
                        run.save()
                if operation == "job":
                    job, action = payload
                    selected = run.user_session.get("selected_job") or {}
                    if selected.get("url") != job["url"]:
                        await select_job(job, web_mode() == "live")
                    if (run.user_session.get("selected_job") or {}).get("url") == job["url"]:
                        command = {"analyze": "/match", "tailor": "/generate cv"}.get(action)
                        if command:
                            await message(SimpleNamespace(content=command, elements=[]))
                elif operation == "use_cv":
                    doc, key = payload
                    path = save_session_cv(run.conversation, "master_cv.md", doc["preview"].encode("utf-8"))
                    run.user_session.update(cv_document=key, cv_path=str(path), draft_documents={},
                                            generated_cv=None, generated_cover_letter=None)
                    run.emit("attachment", document=key, name=doc["name"])
                elif operation == "upload":
                    filename, content = attachment
                    temporary = run.portal.state_dir / uuid4().hex
                    temporary.write_bytes(content)
                    try:
                        await message(SimpleNamespace(content="", elements=[SimpleNamespace(path=temporary, name=filename)]))
                    finally:
                        temporary.unlink(missing_ok=True)
                elif payload == "/submit":
                    await run.submit(ask_approval)
                elif payload == "/new":
                    run.emit("message", role="assistant", text="Use New conversation to start a separate conversation.")
                else:
                    await message(SimpleNamespace(content=payload, elements=[]))
            finally:
                DRAFT_DIR_OVERRIDE.reset(paths)
        except WorkflowStopped:
            run.emit("message", role="assistant", text="Stopped.")
        except Exception:
            logger.exception("Career workspace operation failed")
            run.emit("message", role="assistant", text="This action could not finish. Please try again.")
        finally:
            try:
                run.persist()
            finally:
                PRIVATE_SIMULATED_PORTAL.reset(portal_context)
                active_workspace.reset(context)
                runs.pop(run.owner, None)

    def launch(owner, key, operation, **kwargs):
        idle(owner)
        store = workspace_store()
        run = WorkspaceRun(store, owner, key, owned(owner, "conversation", key))
        runs[owner] = run
        run.task = asyncio.create_task(execute(run, operation, **kwargs))
        return {"accepted": True}

    @router.post("/career/api/conversations/{key}/messages", status_code=202)
    async def send(key: str, data: TextInput, owner=Depends(owner_for)):
        text = data.text.strip()
        if not text:
            raise HTTPException(422, "Enter a message.")
        return launch(owner, key, "message", payload=route_text(text), label=data.label or text)

    @router.post("/career/api/conversations/{key}/attachment", status_code=202)
    async def upload(key: str, request: Request, owner=Depends(owner_for)):
        idle(owner)
        owned(owner, "conversation", key)
        length = request.headers.get("content-length", "")
        if length.isdecimal() and int(length) > MAX_PDF_BYTES + 65536:
            raise HTTPException(413, "The attachment exceeds the 5 MB limit.")
        async with request.form(max_files=1, max_fields=1, max_part_size=MAX_PDF_BYTES + 1) as form:
            file = form.get("file")
            if not hasattr(file, "filename"):
                raise HTTPException(422, "Choose a CV file.")
            data = await file.read(MAX_PDF_BYTES + 1)
            if len(data) > MAX_PDF_BYTES:
                raise HTTPException(413, "The attachment exceeds the 5 MB limit.")
            return launch(owner, key, "upload", attachment=(file.filename, data))

    @router.post("/career/api/conversations/{key}/job", status_code=202)
    async def run_job(key: str, data: JobInput, owner=Depends(owner_for)):
        job = owned(owner, "job", data.job)
        if data.operation not in {"select", "analyze", "tailor"}:
            raise HTTPException(422, "Choose a job action.")
        return launch(owner, key, "job", payload=(job, data.operation))

    @router.post("/career/api/conversations/{key}/decision")
    async def decision(key: str, data: DecisionInput, owner=Depends(owner_for)):
        run = runs.get(owner)
        if not run or run.conversation != key or not run.pending:
            raise HTTPException(409, "This decision has expired.")
        request_id, future, choices = run.pending
        if request_id != data.request_id or future.done() or data.action not in choices:
            raise HTTPException(409, "This decision is unavailable.")
        future.set_result(choices[data.action])
        return {"accepted": True}

    @router.post("/career/api/conversations/{key}/stop")
    async def stop(key: str, owner=Depends(owner_for)):
        run = runs.get(owner)
        if not run or run.conversation != key:
            raise HTTPException(409, "There is no active action to stop.")
        run.stopping = True
        run.status = "Stopping after the current operation..."
        if run.pending and not run.pending[1].done():
            run.pending[1].set_result(None)
        return {"accepted": True}

    @router.put("/career/api/jobs/{key}")
    def save_job(key: str, data: SaveJobInput, owner=Depends(owner_for)):
        idle(owner)
        job = owned(owner, "job", key)
        workspace_store().put(owner, "job", key, {
            **job, "saved": data.saved, "stage": job.get("stage", "Saved"),
        })
        return {"saved": data.saved}

    @router.get("/career/api/documents/{key}")
    def preview(key: str, owner=Depends(owner_for)):
        return owned(owner, "document", key)

    @router.get("/career/api/documents/{key}/download")
    def download(key: str, owner=Depends(owner_for)):
        result = workspace_store().document(owner, key)
        if result is None:
            raise HTTPException(404, "This document is unavailable.")
        document, content = result
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(document["name"], safe=""),
            "Cache-Control": "no-store",
        })

    @router.post("/career/api/conversations/{key}/use-cv/{document_id}", status_code=202)
    async def use_cv(key: str, document_id: str, owner=Depends(owner_for)):
        doc = owned(owner, "document", document_id)
        if doc["type"] != "master_cv":
            raise HTTPException(422, "Choose an uploaded master CV.")
        return launch(owner, key, "use_cv", payload=(doc, document_id))

    @router.delete("/career/api/documents/{key}", status_code=204)
    def delete_document(key: str, owner=Depends(owner_for)):
        idle(owner)
        store = workspace_store()
        owned(owner, "document", key)
        store.delete(owner, "document", key)
        for conversation in store.list(owner, "conversation"):
            state = conversation["state"]
            paths = []
            if state.get("cv_document") == key:
                paths.append(state.get("cv_path"))
                state.update(cv_document=None, cv_path=None)
            for kind, reference in list((state.get("draft_documents") or {}).items()):
                if reference == key:
                    paths.append(state.pop(f"generated_{kind}", None))
                    state["draft_documents"].pop(kind)
            if paths:
                for filename in filter(None, paths):
                    Path(filename).unlink(missing_ok=True)
                store.put(owner, "conversation", conversation["id"], {
                    "title": conversation["title"], "events": conversation["events"], "state": state,
                })
        return Response(status_code=204)

    # The workspace uses Chainlit's password auth and health checks.
    # Exclude Chainlit's SPA, frontend assets, and unused frontend transports.
    supported = {("/", "HEAD"), ("/health", "GET"), ("/login", "POST"), ("/logout", "POST")}
    infrastructure = [
        route for route in chainlit_router.routes
        if any(
            (getattr(route, "path", None), method) in supported
            for method in (getattr(route, "methods", None) or ())
        )
    ]
    app.router.routes[:] = [
        Mount("/career/assets", app=StaticFiles(directory=WEB_ROOT)),
        *router.routes,
        *infrastructure,
    ]
