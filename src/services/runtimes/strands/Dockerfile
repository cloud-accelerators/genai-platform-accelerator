# Pinned to an exact Python version and image digest, so a new base image is a
# deliberate change that also changes the image's tag (see the AgentCore
# Container Deployment runbook, "Updating packages and the base image")
FROM python:3.12.16-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

WORKDIR /app

COPY requirements.txt .
# Every package is pinned in requirements.txt, so nothing else is resolved
RUN pip install --no-cache-dir --no-deps -r requirements.txt

COPY src/ ./src/

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/ping')"

CMD ["python", "src/agentcore_handler.py"]
