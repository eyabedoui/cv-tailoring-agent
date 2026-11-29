#!/usr/bin/env sh
# Starts the two processes of the deployment:
#   1. Flask apply site on 127.0.0.1:5000 (only the agent's browser reaches it)
#   2. Chainlit chat on 0.0.0.0:$PORT   (the public, password-protected URL)
set -eu
PYTHON="${PYTHON:-python}"

# Fail closed: refuse to start a public chat without a login and a session secret.
: "${CHAINLIT_AUTH_SECRET:?CHAINLIT_AUTH_SECRET is not set}"
: "${CHAT_PASSWORD:?CHAT_PASSWORD is not set}"

PORT="${PORT:-8000}"

# The sandbox folders are git-ignored, so create and fill them on every start.
mkdir -p sandbox/output sandbox/state sandbox/postings sandbox/snapshots
"$PYTHON" -m sandbox seed          # 25 fictional postings
"$PYTHON" scripts/init_db.py       # chat-history SQLite database

# Flask in the background; stop it when the container stops.
"$PYTHON" -m sandbox serve --port 5000 &
FLASK_PID=$!
trap 'kill "$FLASK_PID" 2>/dev/null || true' EXIT INT TERM

# Wait up to 30 s for Flask to answer /health before opening the chat.
i=0
until "$PYTHON" -c "import urllib.request as u; u.urlopen('http://127.0.0.1:5000/health', timeout=2)" 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -ge 30 ]; then
    echo "Flask apply site did not start" >&2
    exit 1
  fi
  sleep 1
done

echo "Starting Chainlit on port $PORT (WEB_MODE=${WEB_MODE:-replay}, model=${CV_AGENT_MODEL:-fake})"
"$PYTHON" -m chainlit run ui/app.py --headless --host 0.0.0.0 --port "$PORT"
