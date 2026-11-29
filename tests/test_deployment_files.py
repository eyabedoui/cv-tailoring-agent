"""Guards for the deployment files: they exist, and hold no secrets."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_FILES = ["Dockerfile", "start.sh", ".dockerignore", "render.yaml", "docs/deployment.md"]

# Shapes of OpenAI (sk-...) and Firecrawl (fc-...) keys.
KEY_PATTERN = re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|fc-[A-Za-z0-9]{20,})\b")


def test_deployment_files_exist():
    for name in DEPLOY_FILES:
        assert (ROOT / name).is_file(), f"missing {name}"


def test_no_api_keys_in_deployment_files():
    for name in DEPLOY_FILES:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not KEY_PATTERN.search(text), f"key-like string in {name}"


def test_no_hardcoded_password_in_app():
    text = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    assert "change-me" not in text
    assert "check_credentials" in text


def test_start_script_fails_closed():
    text = (ROOT / "start.sh").read_text(encoding="utf-8")
    assert "set -eu" in text
    assert "CHAT_PASSWORD" in text and "CHAINLIT_AUTH_SECRET" in text


def test_dockerfile_defaults_are_safe():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "WEB_MODE=replay" in text
    assert "CV_AGENT_MODEL=fake" in text
    assert "USER app" in text


def test_dockerignore_excludes_env_and_logs():
    text = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in text and "logs/" in text
