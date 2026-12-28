FROM mirror.gcr.io/library/python:3.12-slim AS builder
WORKDIR /build
COPY requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt && \
    /opt/venv/bin/pip uninstall -y pip setuptools wheel || true && \
    rm -rf /opt/venv/lib/python3.12/site-packages/pip* /opt/venv/bin/pip*

FROM mirror.gcr.io/library/python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    LLM_PROVIDER=sample \
    AI_ALLOW_LIVE_CALLS=false

WORKDIR /app

RUN apt-get update && \
    apt-get upgrade -y && \
    rm -rf /var/lib/apt/lists/* && \
    rm -rf /usr/local/lib/python3.12/site-packages/pip* \
           /usr/local/lib/python3.12/site-packages/setuptools* \
           /usr/local/lib/python3.12/ensurepip \
           /usr/local/bin/pip*

COPY --from=builder /opt/venv /opt/venv
COPY gateway/ ./gateway/
COPY projects/ ./projects/
COPY PROJECT_BLUEPRINT.md ./PROJECT_BLUEPRINT.md

RUN useradd --create-home --shell /bin/sh appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/healthz')" || exit 1

CMD ["sh", "-c", "exec uvicorn gateway.main:app --host 0.0.0.0 --port ${PORT:-8080} --limit-concurrency 20 --limit-max-requests 5000 --timeout-keep-alive 5"]
