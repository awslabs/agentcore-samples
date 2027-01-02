FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh sandbox \
    && mkdir -p /tmp/ipc /tmp/workspace \
    && chown sandbox:sandbox /tmp/ipc /tmp/workspace

WORKDIR /app

COPY --chown=sandbox:sandbox shared/ ./shared/
COPY --chown=sandbox:sandbox agent/ ./agent/

USER sandbox

CMD ["python", "-m", "agent.src.agent_main"]
