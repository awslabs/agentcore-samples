FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends iputils-ping \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /tmp/ipc /tmp/workspace

WORKDIR /app

COPY shared/ ./shared/
COPY broker/ ./broker/

CMD ["python", "-m", "broker.src.main"]
