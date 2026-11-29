
"""
Entry point: python -m agent

Supports four model backends:
- fake: Offline scripted testing
- openai: OpenAI API
- groq: Groq API
- ollama: Local Ollama server

Preserves human approval, budget tracking, and agent stop rules.
"""

import os
import sys

from agent.cli import (
    create_argument_parser,
    create_checkpoint_from_args,
)
from agent.fake_model import FakeModel
from agent.logger import AgentLogger
from agent.loop import AgentLoop
from agent.model import ModelUnavailableError, OpenAIModel
from agent.config import MODEL_PROVIDER_OVERRIDE, model_provider
from agent.sites import own_job_url
from agent.budget import BudgetTracker


FAKE_WALKTHROUGH_RESPONSES = [
    {
        "type": "tool_call",
        "tool_name": "read_job_posting",
        "arguments": {"url": own_job_url("job_001")},
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "read_master_cv",
        "arguments": {},
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "match_skills",
        "arguments": {
            "cv_text": "Python, SQL",
            "job": {
                "title": "Junior AI Engineer",
                "requirements": ["Python"],
            },
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "save_tailored_cv",
        "arguments": {
            "text": "Tailored CV for Junior AI Engineer",
            "job_id": "job_001",
            "kind": "cv",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "save_tailored_cv",
        "arguments": {
            "text": "Dear Hiring Manager, I am excited to apply.",
            "job_id": "job_001",
            "kind": "cover_letter",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "submit_application",
        "arguments": {
            "cv_path": "cv_job_001.md",
            "cover_letter_path": "cover_letter_job_001.md",
            "job_id": "job_001",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "final",
        "content": (
            "The application for Junior AI Engineer at Example Company "
            "has been tailored and submitted successfully."
        ),
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
]


SEARCH_THEN_TAILOR_RESPONSES = [
    {
        "type": "tool_call",
        "tool_name": "find_jobs",
        "arguments": {
            "query": "python engineer",
            "site": "tanitjobs",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "read_job_posting",
        "arguments": {"url": own_job_url("job_001")},
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "read_master_cv",
        "arguments": {},
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "match_skills",
        "arguments": {
            "cv_text": "Python, SQL",
            "job": {
                "title": "Junior AI Engineer",
                "requirements": ["Python"],
            },
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "save_tailored_cv",
        "arguments": {
            "text": "Tailored CV for Junior AI Engineer",
            "job_id": "job_001",
            "kind": "cv",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "save_tailored_cv",
        "arguments": {
            "text": (
                "Dear Hiring Manager, I am excited to apply "
                "after finding the posting via search."
            ),
            "job_id": "job_001",
            "kind": "cover_letter",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "tool_call",
        "tool_name": "submit_application",
        "arguments": {
            "cv_path": "cv_job_001.md",
            "cover_letter_path": "cover_letter_job_001.md",
            "job_id": "job_001",
        },
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
    {
        "type": "final",
        "content": (
            "Found the job via search, tailored the CV and cover letter, "
            "and submitted the application for Junior AI Engineer."
        ),
        "usage": {"input_tokens": 10, "output_tokens": 5},
    },
]


def _load_dotenv():
    """Load missing environment variables from the local .env file."""
    env_path = os.path.join(os.getcwd(), ".env")

    if not os.path.isfile(env_path):
        return

    with open(env_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()

            if not line or line.startswith("#"):
                continue

            if "=" not in line:
                continue

            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()

            if (
                len(value) >= 2
                and value[0] == value[-1]
                and value[0] in ('"', "'")
            ):
                value = value[1:-1]

            if key:
                os.environ.setdefault(key, value)


def _build_parser():
    parser = create_argument_parser()

    parser.add_argument(
        "--job-url",
        type=str,
        default=own_job_url("job_001"),
        metavar="URL",
        help="URL of the job posting to process.",
    )

    parser.add_argument(
        "--request",
        type=str,
        default=None,
        metavar="TEXT",
        help="Override the generated task message (--job-url is then ignored).",
    )

    parser.add_argument(
        "--model",
        choices=["openai", "groq", "ollama", "fake"],
        default=None,
        help=(
            "Model backend "
            "(defaults to CV_AGENT_MODEL or openai)."
        ),
    )

    return parser


def main(argv=None):
    _load_dotenv()

    parser = _build_parser()
    args = parser.parse_args(argv)

    # Validate scripted human-approval decisions.
    if args.scripted_decisions is not None:
        if args.auto_approve or args.auto_reject:
            parser.error(
                "--scripted-decisions cannot be combined with "
                "--auto-approve or --auto-reject."
            )

        values = [
            v.strip().lower()
            for v in args.scripted_decisions.split(",")
        ]

        if not values or any(
            v not in ("yes", "y", "no", "n")
            for v in values
        ):
            parser.error(
                "Scripted decisions must contain only yes or no."
            )

        args.scripted_decisions = [
            v in ("yes", "y")
            for v in values
        ]

    # Resolve the selected provider.
    provider = args.model or model_provider()

    if provider not in ("openai", "groq", "ollama", "fake"):
        # Legacy CV_AGENT_MODEL values were OpenAI model IDs.
        provider = "openai"

    # Initialize the selected model.
    if provider == "fake":
        model = FakeModel(FAKE_WALKTHROUGH_RESPONSES)

    elif provider == "ollama":
        # Ollama runs locally. It does not need a paid API budget
        # or a real API key.
        try:
            model = OpenAIModel(provider="ollama")
        except (OSError, ImportError, ValueError) as exc:
            parser.error(str(exc))

    else:
        # OpenAI and Groq retain their existing budget protection.
        budget_key = (
            "GROQ_API_BUDGET_USD"
            if provider == "groq"
            else "API_BUDGET_USD"
        )

        try:
            budget = BudgetTracker(
                limit_usd=float(os.environ.get(budget_key, "0"))
            )
            model = OpenAIModel(
                provider=provider,
                budget=budget,
            )
        except (OSError, ImportError, ValueError) as exc:
            parser.error(str(exc))

    # Build the initial user request.
    if args.request:
        user_message = args.request
    else:
        user_message = (
            f"Tailor my CV for the job posting at {args.job_url}. "
            "Read the posting and my master CV, match skills, "
            "save a tailored CV and a cover letter, "
            "then submit the application (a human will approve it)."
        )

    checkpoint = create_checkpoint_from_args(args)
    logger = AgentLogger()

    agent = AgentLoop(
        model=model,
        logger=logger,
        checkpoint=checkpoint,
    )

    provider_token = MODEL_PROVIDER_OVERRIDE.set(provider)

    try:
        result = agent.run(
            initial_messages=[
                {
                    "role": "user",
                    "content": user_message,
                }
            ]
        )

    except ModelUnavailableError as exc:
        print(f"Model unavailable: {exc}")
        sys.exit(2)

    finally:
        MODEL_PROVIDER_OVERRIDE.reset(provider_token)

    print("\n--- Agent finished ---")
    print(f"Answer     : {result['answer']}")
    print(f"Stop reason: {result['stop_reason']}")
    print(f"Steps      : {result['step_count']}")
    print(f"Log file   : {logger.log_file}")

    return result


if __name__ == "__main__":
    main()
