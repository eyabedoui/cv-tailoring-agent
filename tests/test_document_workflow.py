"""Regression coverage for Chainlit draft generation and storage."""

from pathlib import Path
from unittest.mock import Mock

from agent.document_generator import generate_document
from agent.fake_model import FakeModel
from agent.tools import writes
from agent.tools.reads import CV_PATH_OVERRIDE, JOB_POSTING_OVERRIDE
from sandbox.portal import Portal
from ui.logic import get_output_files

JOB_URL = "https://www.tanitjobs.com/jobs/job_001"
POSTING = """# Junior AI Engineer
**Company:** Example Co

## Requirements
- Python
- machine learning

## Description
Build forecasting tools.
"""


def test_revision_uses_selected_posting_cv_and_prior_letter(tmp_path, monkeypatch):
    portal = Portal(str(tmp_path))
    monkeypatch.setattr(writes, "_portal", portal)
    cv = tmp_path / "upload.md"
    cv.write_text("Alex has built forecasting tools using Python.", encoding="utf-8")
    output = portal.output_dir / ".sessions" / "candidate-a"
    cv_context = CV_PATH_OVERRIDE.set(cv)
    posting_context = JOB_POSTING_OVERRIDE.set((JOB_URL, POSTING))
    draft_context = writes.DRAFT_DIR_OVERRIDE.set(output)
    try:
        first_cv = generate_document(None, JOB_URL, "job_001", "cv")
        letter = generate_document(None, JOB_URL, "job_001", "cover_letter")
        original_cv = Path(first_cv["path"]).read_bytes()
        model = Mock(wraps=FakeModel([
            {"type": "final", "content": letter["text"]},
            {"type": "final", "content": "I build forecasting tools using Python."},
        ]))

        unchanged = generate_document(
            model, JOB_URL, "job_001", "cover_letter", previous_letter=letter["text"]
        )
        assert not unchanged["saved"]
        assert Path(letter["path"]).read_text(encoding="utf-8") == letter["text"]

        revision = generate_document(
            model, JOB_URL, "job_001", "cover_letter", previous_letter=letter["text"]
        )
        prompt = model.call_model.call_args.args[0][0]["content"]
        assert "Alex has built forecasting tools using Python." in prompt
        assert "Junior AI Engineer" in prompt and "Build forecasting tools." in prompt
        assert "Thank you for your consideration." in prompt
        assert model.call_model.call_args.args[1] == []
        assert revision["path"] == letter["path"]
        assert Path(revision["path"]).read_text(encoding="utf-8") == revision["text"]
        assert Path(first_cv["path"]).read_bytes() == original_cv
        assert sorted(get_output_files(output)) == ["cover_letter_job_001.md", "cv_job_001.md"]
    finally:
        writes.DRAFT_DIR_OVERRIDE.reset(draft_context)
        JOB_POSTING_OVERRIDE.reset(posting_context)
        CV_PATH_OVERRIDE.reset(cv_context)


def test_scoped_tools_cannot_use_another_chats_drafts(tmp_path, monkeypatch):
    portal = Portal(str(tmp_path))
    monkeypatch.setenv("WEB_MODE", "fake")
    first = portal.output_dir / ".sessions" / "first"
    second = portal.output_dir / ".sessions" / "second"

    token = writes.DRAFT_DIR_OVERRIDE.set(first)
    try:
        first_cv = writes.save_tailored_cv("First candidate", "job_001", "cv", _portal=portal)
        writes.save_tailored_cv("First letter", "job_001", "cover_letter", _portal=portal)
    finally:
        writes.DRAFT_DIR_OVERRIDE.reset(token)

    token = writes.DRAFT_DIR_OVERRIDE.set(second)
    try:
        assert get_output_files(second) == []
        second_cv = writes.save_tailored_cv("Second candidate", "job_001", "cv", _portal=portal)
        assert Path(first_cv["path"]).read_text(encoding="utf-8") == "First candidate"
        assert Path(second_cv["path"]).read_text(encoding="utf-8") == "Second candidate"
        for cv_path, letter_path in [
            ("cv_job_001.md", "cover_letter_job_001.md"),
            (".sessions/first/cv_job_001.md", ".sessions/first/cover_letter_job_001.md"),
        ]:
            result = writes.submit_application(cv_path, letter_path, "job_001", _portal=portal)
            assert "error" in result
        assert not portal.has_applied("job_001")
    finally:
        writes.DRAFT_DIR_OVERRIDE.reset(token)
