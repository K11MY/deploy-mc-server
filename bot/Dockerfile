# The Discord bot. Build it with: docker build -t minecraft-bot bot/
FROM docker.io/library/python:3.14-alpine

LABEL org.opencontainers.image.source="https://github.com/K11MY/deploy-mc-server"
LABEL org.opencontainers.image.description="Discord bot for a Minecraft server: events, alerts and slash commands"

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore --only-binary=:all: --require-hashes -r /tmp/requirements.txt

# Made first, because Docker would otherwise give the folder the files' permissions too
WORKDIR /app
COPY --chmod=644 bot.py slash.py games.py /app/

# Mounts: /logs (the server's logs, read-only), /status (status.json, read-only), /state (writable by this user)
USER 10001:10001
CMD ["python", "/app/bot.py"]
