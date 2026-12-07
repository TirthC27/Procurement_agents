# BidTrust backend: Flask + flask-sock WebSockets + background agents, served by gunicorn (threaded worker).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    BIDTRUST_ENV=production \
    PORT=8080

WORKDIR /app

# Build tools only for wheels that may need compiling; removed again in the same layer.
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc \
    && pip install -r requirements.txt \
    && apt-get purge -y gcc && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# Run as an unprivileged user. The app writes nothing to disk (uploads are stored in MongoDB).
RUN useradd --system --uid 10001 --no-create-home bidtrust && chown -R bidtrust /app
USER bidtrust

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/healthz', timeout=4)" || exit 1

# The platform sets PORT (Render: 10000 by default); gunicorn.conf.py binds to it.
CMD ["gunicorn", "--config", "gunicorn.conf.py", "server:app"]
