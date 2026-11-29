"""
Login check for the Chainlit chat.

Credentials come from environment variables, never from the source code:
  CHAT_USERNAME  (default: "candidate")
  CHAT_PASSWORD  (required; if it is missing, nobody can log in)

Kept separate from ui/app.py so it can be unit-tested without Chainlit.
"""

from __future__ import annotations

import hmac
import os


def check_credentials(username: str, password: str, env=None) -> bool:
    """Return True only if both values match the configured login."""
    env = os.environ if env is None else env
    expected_user = env.get("CHAT_USERNAME", "candidate")
    expected_password = env.get("CHAT_PASSWORD", "")

    # Fail closed: an empty configured password must never allow a login.
    if not expected_password:
        return False

    # compare_digest avoids leaking information through comparison timing.
    # Compare both fields so a wrong username costs the same as a wrong password.
    user_ok = hmac.compare_digest(username.encode(), expected_user.encode())
    pass_ok = hmac.compare_digest(password.encode(), expected_password.encode())
    return user_ok and pass_ok
