FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# verify and version pinning shell out to git: ls-remote to resolve a ref, and
# a blobless sparse fetch to read the plan. The ssh client is only a
# recommendation of git's, so without naming it every ssh repository fails.
# iptables is for the guard that keeps a generator to its targets on Docker, which
# is this image with another command. Nothing that serves may use it.
# Pango and a font are for reports as PDF.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core git iptables \
        libharfbuzz-subset0 libpango-1.0-0 libpangoft2-1.0-0 openssh-client \
    && rm -rf /var/lib/apt/lists/*
# Pinned to the uv that writes uv.lock, so `--frozen` can read it.
COPY --from=ghcr.io/astral-sh/uv:0.11.29 /uv /usr/local/bin/uv
WORKDIR /srv

COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/
COPY apps/worker/pyproject.toml apps/worker/
# Manifest only. uv resolves every workspace member before installing any of
# them, dev group included, but --no-dev leaves the agent uninstalled -- so the
# control plane never carries the code that runs beside a customer's plan.
COPY apps/agent/pyproject.toml apps/agent/
COPY packages/contracts/python/pyproject.toml packages/contracts/python/
COPY packages/executor-sdk/pyproject.toml packages/executor-sdk/
COPY packages/cli/pyproject.toml packages/cli/
# Third-party dependencies only. The workspace packages must be skipped here:
# their source is not copied yet, so an editable build would record a wheel
# with no path hook and the later sync would consider them already installed.
RUN uv sync --locked --no-dev --no-install-workspace

COPY packages/contracts/python packages/contracts/python
COPY apps/api apps/api
COPY apps/worker apps/worker
RUN uv sync --locked --no-dev

# UV_NO_SYNC keeps `uv run` from re-resolving inside a built image, which would
# need the network and a writable lock.
#
# The code stays root's: the process that serves requests has no reason to be
# able to rewrite itself. PATH puts the environment first, so commands start
# directly and need nothing writable -- `uv run` wants a cache, and a read-only
# container does not have one.
RUN useradd --uid 10001 --create-home plimsoll
ENV HOME=/home/plimsoll UV_NO_SYNC=1 UV_FROZEN=1 PATH=/srv/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1
# Which commit this is, for /version. Last, so that it costs no cache.
ARG GIT_SHA=unknown
ENV PLIMSOLL_GIT_SHA=$GIT_SHA
USER 10001
EXPOSE 8000
# Shutdown waits for requests, but not for ever: a socket held open by a
# generator would otherwise run into the kill that follows.
CMD ["uvicorn", "plimsoll_api.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-graceful-shutdown", "20", "--no-server-header"]
