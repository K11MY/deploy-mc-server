# The Discord bot. Build it from the repository root with: docker build -t minecraft-bot .
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM docker.io/library/python:3.14-alpine AS packages
COPY --from=uv /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group bot --no-install-project --no-cache

FROM docker.io/library/python:3.14-alpine
LABEL org.opencontainers.image.source="https://github.com/K11MY/deploy-mc-server"
LABEL org.opencontainers.image.description="Discord bot for a Minecraft server: events, alerts, slash commands and daily games"
ENV PATH=/venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=packages /venv /venv
# Made first, because Docker would otherwise give the folders the files' permissions too
WORKDIR /app/mcbot
COPY --chmod=644 src/mcbot/*.py ./
WORKDIR /app
# Mounts: /logs (the server's logs, read-only), /status (status.json and puzzles, read-only), /state (writable by this user)
USER 10001:10001
CMD ["python", "-m", "mcbot.bot"]
