"""Guards for the deployment files: they exist and hold no secrets."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_FILES = ["Dockerfile", "start.sh", ".dockerignore", "docs/deployment.md"]

# Shapes of OpenAI (sk-...) and Firecrawl (fc-...) keys.
KEY_PATTERN = re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|fc-[A-Za-z0-9]{20,})\b")


def test_deployment_files_exist():
    for name in DEPLOY_FILES:
        assert (ROOT / name).is_file(), f"missing {name}"


def test_no_api_keys_in_deployment_files():
    for name in DEPLOY_FILES:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not KEY_PATTERN.search(text), f"key-like string in {name}"


def test_start_script_requires_login_variables():
    text = (ROOT / "start.sh").read_text(encoding="utf-8")
    assert "APP_PASSWORD" in text and "CHAINLIT_AUTH_SECRET" in text


def test_dockerignore_excludes_env():
    text = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in text


def test_render_blueprint_is_safe():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert not KEY_PATTERN.search(text), "key-like string in render.yaml"
    # Safe defaults: replay mode and the scripted model.
    assert "value: replay" in text and "value: fake" in text
    # Login secrets must be entered in the dashboard, never written in the file.
    for var in ("APP_USERNAME", "APP_PASSWORD"):
        block = text.split(f"key: {var}")[1].split("- key:")[0]
        assert "sync: false" in block and "value:" not in block
