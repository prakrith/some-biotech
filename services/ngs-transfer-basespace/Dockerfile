# syntax=docker/dockerfile:1
# Transfer job image (arm64, for Fargate on Graviton). Build from the repo root:
#   docker build -f services/ngs-transfer-basespace/Dockerfile -t ngs-transfer-basespace .
# Base images are pinned by digest (tags can be moved); the tag is for readers. The bs and
# AWS CLI downloads are pinned by version and checked against the SHA-256 recorded here.

ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# --- Illumina bs CLI and AWS CLI v2 ------------------------------------------------------
FROM ${PYTHON_IMAGE} AS tools
ARG BS_VERSION=1.7.1
ARG BS_SHA256=94bb2895bfc1d8c588e2fd9823fcb749bd65e4e6fcf31641a932da1f96d4741b
ARG AWSCLI_VERSION=2.42.5
ARG AWSCLI_SHA256=57cb17bdd0327a5685a12d3255b7a3b223f639f566e934ef3d2fa4557bd71675
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp/tools
RUN curl -fsSL -o bs "https://launch.basespace.illumina.com/CLI/${BS_VERSION}/arm64-linux/bs" \
    && echo "${BS_SHA256}  bs" | sha256sum -c - \
    && install -m 0755 bs /usr/local/bin/bs
RUN curl -fsSL -o awscli.zip \
        "https://awscli.amazonaws.com/awscli-exe-linux-aarch64-${AWSCLI_VERSION}.zip" \
    && echo "${AWSCLI_SHA256}  awscli.zip" | sha256sum -c - \
    && unzip -q awscli.zip && ./aws/install --install-dir /usr/local/aws-cli --bin-dir /usr/local/bin

# --- Python app ----------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first (cached layer), then the project itself.
COPY services/ngs-transfer-basespace/pyproject.toml services/ngs-transfer-basespace/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/ngs-transfer-basespace/src ./src
RUN uv sync --frozen --no-dev --no-editable

# --- Runtime ---------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE}
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir /scratch && chown 10001 /scratch
COPY --from=tools /usr/local/bin/bs /usr/local/bin/bs
COPY --from=tools /usr/local/aws-cli /usr/local/aws-cli
RUN ln -s /usr/local/aws-cli/v2/current/bin/aws /usr/local/bin/aws
COPY --from=build /app/.venv /app/.venv
# /scratch: per-dataset downloads (Fargate ephemeral storage, sized in batch.tf).
# HOME: bs and the AWS CLI may write small config/cache files there.
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 SCRATCH=/scratch HOME=/tmp
USER 10001
ENTRYPOINT ["ngs-transfer-basespace"]
