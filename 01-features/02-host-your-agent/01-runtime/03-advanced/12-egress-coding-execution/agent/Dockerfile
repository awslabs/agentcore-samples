FROM python:3.12-slim

RUN groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh sandbox

WORKDIR /app

COPY --chown=sandbox:sandbox shared/ ./shared/
COPY --chown=sandbox:sandbox agent/ ./agent/

USER sandbox

CMD ["python", "-m", "agent.src.agent_main"]
