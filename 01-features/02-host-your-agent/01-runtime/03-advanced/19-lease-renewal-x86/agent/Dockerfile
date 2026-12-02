# Build from the x86/ folder, so the image can include the x86-only tool from x86-tool/:
#   docker buildx build --platform linux/amd64 -f agent/Dockerfile .
# The image works on linux/arm64 too, except for the x86-only tool itself, which is x86-64 machine code:
# that is the ARM64 baseline of the test.
FROM public.ecr.aws/docker/library/python:3.13-slim

WORKDIR /app
COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 1000 agent

COPY x86-tool/bin/ratecalc /opt/ratecalc/bin/ratecalc
COPY x86-tool/sample-leases.csv /opt/ratecalc/sample-leases.csv
COPY agent/app.py .

USER agent
EXPOSE 8080
CMD ["python", "app.py"]
