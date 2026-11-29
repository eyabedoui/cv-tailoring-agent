
"""
Central configuration for the CV Tailoring Agent.

All agent limits and provider configurations are defined here.
API credentials must be stored in .env, never in this file.
"""

import os
from contextvars import ContextVar


# ============================================================
# Agent limits
# ============================================================

MAX_STEPS = 12
NO_MATCH_THRESHOLD = 0.25
MAX_RETRIES_PER_TOOL = 2
MAX_REVISIONS = 2
MAX_SAME_CALL_REPEATS = 3
CANDIDATE_ID = "candidate_001"
SANDBOX_DIR = "sandbox"
CHECKPOINT_TIMEOUT_SECONDS = 120
MODEL_MAX_TOKENS = 4096
MAX_STEPS_PER_SESSION = 40
MAX_HISTORY_MESSAGES = 60


# ============================================================
# OpenAI configuration
# ============================================================

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"

# Keep OpenAI pricing disabled until official prices are set.
PRICE_PER_MTOK_INPUT = 0.0
PRICE_PER_MTOK_OUTPUT = 0.0

# Zero prevents paid requests until a budget is approved.
API_BUDGET_USD = float(
    os.environ.get("API_BUDGET_USD", "0")
)


# ============================================================
# Groq configuration
# ============================================================

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_MODEL = os.environ.get("GROQ_MODEL") or DEFAULT_GROQ_MODEL

MODEL_PROVIDER_OVERRIDE: ContextVar[str | None] = ContextVar(
    "model_provider",
    default=None,
)


# ============================================================
# Ollama configuration
# ============================================================

# Ollama exposes an OpenAI-compatible API.
OLLAMA_BASE_URL = os.environ.get(
    "OLLAMA_BASE_URL",
    "http://localhost:11434/v1",
).strip().rstrip("/")

DEFAULT_OLLAMA_MODEL = "qwen3:4b-instruct-2507-q4_K_M"


def ollama_model_id() -> str:
    return (
        os.environ.get("OLLAMA_MODEL", "").strip()
        or DEFAULT_OLLAMA_MODEL
    )


# ============================================================
# Provider selection
# ============================================================

def model_provider(default: str = "openai") -> str:
    value = (
        MODEL_PROVIDER_OVERRIDE.get()
        or os.environ.get("CV_AGENT_MODEL", "")
    )
    return value.strip().lower() or default


def groq_model_id() -> str:
    return (
        os.environ.get("GROQ_MODEL", "").strip()
        or DEFAULT_GROQ_MODEL
    )


def web_mode() -> str:
    provider = model_provider()

    if provider == "groq":
        if os.environ.get("WEB_MODE", "live").strip().lower() != "live":
            raise ValueError(
                "Groq job discovery and posting extraction require WEB_MODE=live."
            )
        return "live"

    return os.environ.get("WEB_MODE", "fake").strip().lower()


# ============================================================
# Groq pricing and budget
# ============================================================

# Zero means pricing has not yet been configured.
GROQ_PRICE_PER_MTOK_INPUT = float(
    os.environ.get("GROQ_PRICE_PER_MTOK_INPUT", "0")
)

GROQ_PRICE_PER_MTOK_OUTPUT = float(
    os.environ.get("GROQ_PRICE_PER_MTOK_OUTPUT", "0")
)

# Keep at zero until a budget is approved.
GROQ_API_BUDGET_USD = float(
    os.environ.get("GROQ_API_BUDGET_USD", "0")
)


# ============================================================
# Web configuration
# ============================================================

# Modes: fake, replay, live.
WEB_MODE = os.environ.get("WEB_MODE", "fake")

OWN_SITE_BASE_URL = os.environ.get(
    "OWN_SITE_BASE_URL",
    "http://127.0.0.1:5000",
)

MAX_JOBS_PER_SEARCH = 10
SITE_THROTTLE_SECONDS = 3.0


# ============================================================
# Browser Use configuration
# ============================================================

BROWSER_USE_STEP_LIMIT = 10
BROWSER_USE_TIMEOUT_SECONDS = 120

BROWSER_USE_MODEL = os.environ.get(
    "BROWSER_USE_MODEL",
    DEFAULT_OPENAI_MODEL,
)


# ============================================================
# API credentials
# ============================================================

# Never hardcode API keys here.
#
# OPENAI_API_KEY: stored in .env
# GROQ_API_KEY: stored in .env
# FIRECRAWL_API_KEY: stored in .env
#
# Ollama runs locally and does not require an API key.
# Its endpoint and model are configured using:
# OLLAMA_BASE_URL and OLLAMA_MODEL.
