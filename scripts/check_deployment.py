"""
DEP3: smoke-test a deployed chat URL.

Usage:
    APP_USERNAME=nouha APP_PASSWORD=... python scripts/check_deployment.py https://cv-tailoring-agent.onrender.com

Checks:
  1. the front page answers (service is up; free plans may need ~1 min to wake)
  2. a WRONG password is refused (login really protects the chat)
  3. the RIGHT password is accepted (login works)
Exit code 0 = all passed, 1 = at least one failed.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def _login(base: str, username: str, password: str) -> tuple[int | None, str]:
    """POST the login form the way the Chainlit UI does; return (status, body).

    status is None when the server cannot be reached at all.
    """
    data = urllib.parse.urlencode({"username": username, "password": password}).encode()
    req = urllib.request.Request(f"{base}/login", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        # The server answered with an error status (401 = refused): that is data.
        return exc.code, ""
    except (urllib.error.URLError, OSError) as exc:
        print(f"cannot reach {base}: {exc}")
        return None, ""


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    base = sys.argv[1].rstrip("/")
    user = os.environ.get("APP_USERNAME") or os.environ.get("CHAT_USERNAME", "")
    password = os.environ.get("APP_PASSWORD") or os.environ.get("CHAT_PASSWORD", "")
    if not user or not password:
        print("Set APP_USERNAME and APP_PASSWORD in the environment.")
        return 1

    results: list[tuple[str, bool]] = []

    # 1. Service up (long timeout: a sleeping free instance is slow to wake).
    try:
        with urllib.request.urlopen(base + "/", timeout=90) as resp:
            results.append(("front page answers", resp.status == 200))
    except Exception as exc:  # noqa: BLE001 - report any failure
        print(f"front page failed: {exc}")
        results.append(("front page answers", False))

    # If the server is unreachable, the login checks cannot mean anything.
    if not results[0][1]:
        for name, ok in results:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        print("Server not reachable: is it running and is the URL right?")
        return 1

    # 2. Wrong password must be refused.
    status, _ = _login(base, user, "definitely-wrong-password")
    results.append(("wrong password refused", status in (400, 401, 403)))

    # 3. Right password must be accepted and return a token.
    status, body = _login(base, user, password)
    token_ok = False
    if status == 200:
        try:
            token_ok = "access_token" in json.loads(body)
        except ValueError:
            pass
    results.append(("correct password accepted", token_ok))

    for name, ok in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
