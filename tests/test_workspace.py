"""Workspace integration coverage with isolated candidate data and offline fixtures."""

import time
from contextlib import asynccontextmanager

import pytest

from fastapi.testclient import TestClient

from agent.config import SANDBOX_DIR
from sandbox.portal import Portal
from sandbox.seed import seed
from test_cv_upload import _pdf_with_pages
from ui import app, workspace
from ui.workspace_store import WorkspaceStore


def wait_for(client, thread, predicate):
    for _ in range(150):
        response = client.get(thread)
        assert response.status_code == 200
        result = response.json()
        if predicate(result):
            return result
        time.sleep(.035)
    raise AssertionError(result)


@pytest.fixture
def workspace_server(monkeypatch):
    from chainlit.server import app as server

    # Chainlit's production shutdown exits its entire process.
    @asynccontextmanager
    async def test_lifespan(_):
        yield

    monkeypatch.setattr(server.router, "lifespan_context", test_lifespan)
    return server


def test_workspace_candidate_workflow(monkeypatch, tmp_path, workspace_server):
    server = workspace_server

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CV_AGENT_MODEL", "fake")
    monkeypatch.setenv("WEB_MODE", "fake")
    monkeypatch.setenv("CV_AGENT_LOG_DIR", str(tmp_path / "logs"))
    seed(tmp_path / SANDBOX_DIR / "postings")
    store = WorkspaceStore(tmp_path / "private")
    monkeypatch.setattr(workspace, "workspace_store", lambda: store)
    monkeypatch.setattr(workspace, "require_login", lambda: False)
    monkeypatch.setitem(server.dependency_overrides, workspace.get_current_user, lambda: None)

    with TestClient(server) as candidate:
        other = TestClient(server)
        assert candidate.get("/").status_code == 200
        assert other.get("/").status_code == 200
        overview = "/career/api"
        key = candidate.post(overview + "/conversations").json()["id"]
        thread = f"{overview}/conversations/{key}"
        assert other.get(thread).status_code == 404
        assert other.post(thread + "/messages", json={"text": "Hello"}).status_code == 404
        assert candidate.post(overview + "/conversations", headers={"Origin": "https://different.example"}).status_code == 403

        def turn(suffix, *, json=None, files=None):
            response = candidate.post(thread + suffix, json=json, files=files)
            assert response.status_code == 202, response.text
            return wait_for(candidate, thread, lambda state: not state["busy"])

        state = turn("/attachment", files={"file": ("candidate.pdf", _pdf_with_pages(
            "Candidate Alder has experience analyzing data with Python and problem solving."
        ), "application/pdf")})
        attachment = next(event for event in state["events"] if event["kind"] == "attachment")
        preview = f"{overview}/documents/{attachment['document']}"
        assert "Candidate Alder" in candidate.get(preview).json()["preview"]
        assert candidate.get(preview + "/download").content.startswith(b"%PDF")
        assert other.get(preview).status_code == 404

        state = turn("/messages", json={"text": "Find jobs for Python"})
        jobs = next(event["jobs"] for event in state["events"] if event["kind"] == "jobs")
        assert {job["site"] for job in jobs} == {"tanitjobs", "keejob", "weworkremotely"}
        job = jobs[0]
        assert candidate.put(f"{overview}/jobs/{job['id']}", json={"saved": True}).json()["saved"]
        state = turn("/job", json={"job": job["id"], "operation": "analyze"})
        match = next(event["matching"] for event in state["events"] if event["kind"] == "match")
        assert "Python" in match["matched"] and match["score"] > 0
        turn("/messages", json={"text": "Tailor my CV"})
        turn("/messages", json={"text": "Write a cover letter"})
        state = turn("/messages", json={"text": "Make the cover letter shorter"})
        assert len([event for event in state["events"] if event["kind"] == "draft"]) == 3

        assert candidate.patch(thread, json={"title": "My application"}).status_code == 200
        docs = candidate.get(overview).json()["documents"]
        assert {doc["type"] for doc in docs} == {"master_cv", "cv", "cover_letter"}
        assert candidate.get(thread).json()["title"] == "My application"
        assert other.get(overview).json()["documents"] == []

        assert candidate.post(thread + "/messages", json={"text": "/submit"}).status_code == 202
        review = wait_for(candidate, thread, lambda item: item["pending"])
        assert not list(store.root.glob("*/state/applications.json"))
        approval = {"request_id": review["pending"], "action": "ask_approve"}
        assert other.post(thread + "/decision", json=approval).status_code == 409
        assert candidate.post(thread + "/decision", json=approval).status_code == 200
        assert candidate.post(thread + "/decision", json=approval).status_code == 409
        wait_for(candidate, thread, lambda item: not item["busy"])
        tracked = next(item for item in candidate.get(overview).json()["jobs"] if item["id"] == job["id"])
        assert tracked["stage"] == "Submitted" and tracked["submitted"]
        portal = Portal(str(next(store.root.glob("*/state/applications.json")).parents[1]))
        assert portal.has_applied(tracked["job_id"])
        assert candidate.delete(thread).status_code == 204
        assert candidate.get(thread).status_code == 404
        assert candidate.get(preview).status_code == 200
        assert candidate.delete(preview).status_code == 204
        assert candidate.get(preview).status_code == 404


def test_workspace_uses_chainlit_login_identity(monkeypatch, tmp_path, workspace_server):
    import chainlit as cl
    from chainlit.config import config

    store = WorkspaceStore(tmp_path / "private")
    monkeypatch.setattr(workspace, "workspace_store", lambda: store)
    monkeypatch.setenv("CHAINLIT_AUTH_SECRET", "local-workspace-test-signing-secret")

    async def authenticate(username, password):
        if username in {"alder", "birch"} and password == "local-test-password":
            return cl.User(identifier=username)

    monkeypatch.setattr(config.code, "password_auth_callback", authenticate)
    with TestClient(workspace_server) as alder:
        birch = TestClient(workspace_server)
        for client, name in ((alder, "alder"), (birch, "birch")):
            assert client.get("/career/api").status_code == 401
            assert client.post("/login", data={"username": name, "password": "local-test-password"}).is_success
            assert client.get("/career/api").json()["authenticated"]
        key = alder.post("/career/api/conversations").json()["id"]
        assert birch.get(f"/career/api/conversations/{key}").status_code == 404
        assert birch.get("/career/api").json()["conversations"] == []


def test_workspace_is_the_only_frontend(monkeypatch, tmp_path, workspace_server):
    store = WorkspaceStore(tmp_path / "private")
    monkeypatch.setattr(workspace, "workspace_store", lambda: store)
    monkeypatch.setattr(workspace, "require_login", lambda: False)

    with TestClient(workspace_server) as client:
        shell = client.get("/")
        assert shell.status_code == 200
        assert "Your next career move." in shell.text
        assert client.get("/career").text == shell.text
        assert client.get("/?view=classic").text == shell.text
        assert client.head("/").status_code == 200
        assert client.get("/health").json() == {"status": "ok"}

        script = client.get("/career/assets/app.js")
        assert script.status_code == 200
        assert "Switch theme" in script.text
        assert "Original chat" not in script.text
        for path in ("/chat", "/thread/example", "/assets/app.js", "/copilot/index.js", "/ws/socket.io"):
            response = client.get(path, follow_redirects=False)
            assert response.status_code == 404
