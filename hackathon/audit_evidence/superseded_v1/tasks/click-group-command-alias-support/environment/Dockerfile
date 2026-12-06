FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive
ENV TERM=xterm

RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends git less \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN git clone https://github.com/pallets/click.git /app \
    && git checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1

RUN pip install --no-cache-dir flit-core==3.12.0 pytest==8.4.1 \
    && pip install --no-cache-dir --no-build-isolation --no-deps -e .
