FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends containerd \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY supervisor/requirements.txt ./supervisor/requirements.txt
RUN pip install --no-cache-dir -r supervisor/requirements.txt

COPY shared/ ./shared/
COPY supervisor/ ./supervisor/

EXPOSE 8080

CMD ["python", "-m", "supervisor.src.main"]
