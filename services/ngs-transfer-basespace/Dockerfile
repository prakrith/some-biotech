# syntax=docker/dockerfile:1
# Build from the repo root (the image includes lims/fixtures):
#   docker build -f services/ngs-transfer-basespace/Dockerfile -t ngs-transfer-basespace .
# Base images are pinned by digest (tags can be moved); the tag is for readers.

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first (cached layer), then the project itself.
COPY services/ngs-transfer-basespace/pyproject.toml services/ngs-transfer-basespace/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/ngs-transfer-basespace/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /app/.venv /app/.venv
# Trial-data ID overrides (lims/README.md); selected per job with --overrides.
COPY lims/fixtures /app/fixtures
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER 10001
ENTRYPOINT ["ngs-transfer-basespace"]
