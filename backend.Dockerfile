# syntax=docker/dockerfile:1
# Backend: FastAPI + SQLite + opcjonalny Garmin FIT SDK. Frontend jest w osobnym kontenerze.
FROM python:3.12-slim

ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/hub

RUN groupadd --gid "${GID}" hub \
 && useradd --uid "${UID}" --gid hub --create-home --home-dir /home/hub --shell /usr/sbin/nologin hub

WORKDIR /app
COPY pyproject.toml ./
COPY garmin_hub ./garmin_hub
RUN python -m pip install ".[fit,web]"

USER hub
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4).status == 200 else 1)"

# Bind 0.0.0.0 działa tylko wewnątrz sieci compose. Na hosta port jest publikowany
# wyłącznie na 127.0.0.1 (docker-compose.yml). CLI `serve` nadal dopuszcza tylko loopback.
CMD ["uvicorn", "garmin_hub.web_api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
