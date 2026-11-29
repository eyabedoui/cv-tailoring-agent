# Deployment

One container runs two processes: the Flask apply site (`127.0.0.1:5000`, private)
and the Chainlit chat (`0.0.0.0:$PORT`, public, password-protected). Job postings
for Firecrawl are served from GitHub Pages (`python -m sandbox export-static`).

## Files

| File | Role |
|---|---|
| `Dockerfile` | Python 3.12 image; Chromium only with `--build-arg INSTALL_BROWSER=true` |
| `start.sh` | Seeds the sandbox, creates the chat DB, starts Flask then Chainlit |
| `render.yaml` | Render blueprint (free plan, replay mode) |
| `ui/auth.py` | Login check from environment variables |
| `scripts/check_deployment.py` | DEP3 smoke test of the public URL |
| `.dockerignore` | Keeps `.env`, logs and local state out of the image |

## Environment variables

| Variable | Required | Meaning |
|---|---|---|
| `CHAINLIT_AUTH_SECRET` | yes | Signs login sessions (`chainlit create-secret`) |
| `CHAT_PASSWORD` | yes | Chat password; if missing the container refuses to start |
| `CHAT_USERNAME` | no | Default `candidate` |
| `WEB_MODE` | no | `replay` (default), `fake`, `live` |
| `CV_AGENT_MODEL` | no | `fake` (default) or `openai` |
| `OPENAI_API_KEY`, `FIRECRAWL_API_KEY` | live only | Set in the host dashboard, never in git |
| `PORT` | set by host | Chat port, default 8000 |

## Build and run locally

    docker build -t cv-agent .
    docker run --rm -p 8000:8000 \
      -e CHAINLIT_AUTH_SECRET=$(python -c "import secrets;print(secrets.token_hex(32))") \
      -e CHAT_PASSWORD=choose-one cv-agent

Open http://localhost:8000.

## Deploy on Render

1. Push the repo, then New + > Blueprint, pick the repo (`render.yaml` is read).
2. In the dashboard set `CHAT_PASSWORD` (and keys only for live mode).
3. Wait for the build, open the URL, log in, run one full chat:
   search, read, tailor, approve, check the portal record.
4. Run `python scripts/check_deployment.py <url>` and note the result in `problems.md`.

## Restart and switching modes

- Restart: Render dashboard > Manual Deploy > Restart. Free instances sleep after
  15 minutes idle; the first request takes about a minute.
- Live mode (demo and graded runs only): set `WEB_MODE=live`, `CV_AGENT_MODEL=openai`,
  add the keys, rebuild with `INSTALL_BROWSER=true`. Check the spending limits on the
  OpenAI and Firecrawl dashboards first. Switch back to replay afterwards.

## Known limits

- Free plan: ephemeral disk, so chat history resets on redeploy; about 512 MB RAM
  may be too small for headless Chromium, so live Browser Use runs may need a local machine.
- One Chainlit process only: approvals are held in memory.
