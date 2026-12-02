FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=8000 \
    SQLITE_PATH=/app/data/serenemind.db

WORKDIR /app

RUN groupadd -r -g 1000 serene && useradd -r -u 1000 -g serene serene \
    && mkdir -p /app/data /tmp && chown -R serene:serene /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=serene:serene app ./app
COPY --chown=serene:serene static ./static

USER 1000
EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/healthz', timeout=3)"

CMD ["python3", "-m", "app.main"]
