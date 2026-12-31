# AI Audit Command Center for a server that works round the clock. See README, "Свой сервер".
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY audit audit
COPY frontend frontend
RUN useradd --uid 10001 --no-create-home audit && mkdir /data /exchange && chown audit /data
USER audit
ENV AUDIT_HOST=0.0.0.0 AUDIT_DATA_DIR=/data AUDIT_EXCHANGE_DIR=/exchange AUDIT_COOKIE_SECURE=true AUDIT_BEHIND_PROXY=true PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/api/health', timeout=4)"]
CMD ["python", "-m", "audit", "serve"]
