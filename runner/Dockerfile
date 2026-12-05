# Pinned unprivileged runner image for docker_vm_isolated mode.
FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir \
    pytest==9.0.2 \
    hypothesis==6.148.7 \
    coverage==7.13.5

USER 65534:65534
WORKDIR /work
