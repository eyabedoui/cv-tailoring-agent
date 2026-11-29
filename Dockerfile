# Image for the CV-tailoring agent: Chainlit chat + Flask apply site in ONE container.
FROM python:3.12-slim

# Chromium is only needed for live Browser Use runs (WEB_MODE=live).
# Replay mode (the default) does not need it, which keeps the image small
# and fits the free-tier memory limit.  Build with --build-arg INSTALL_BROWSER=true
# to include it.
ARG INSTALL_BROWSER=false

# Safe defaults: no network, no paid API, fake model.  Override on the host.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw \
    WEB_MODE=replay \
    CV_AGENT_MODEL=fake \
    OWN_SITE_BASE_URL=http://127.0.0.1:5000

WORKDIR /app

# Install dependencies first so Docker caches this layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Optional Chromium (with its system libraries) for live mode.
RUN if [ "$INSTALL_BROWSER" = "true" ]; then \
      python -m playwright install --with-deps chromium && chmod -R a+rX /opt/pw; \
    fi

COPY . .

# Run as a non-root user: the agent writes files, so limit the damage.
RUN useradd -m -u 1000 app && chmod +x start.sh && chown -R app:app /app
USER app

EXPOSE 8000

# Healthy = the Chainlit front page answers on $PORT.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/' % os.environ.get('PORT','8000'), timeout=4)" || exit 1

CMD ["./start.sh"]
