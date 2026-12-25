# The `plimsoll` command, for a pipeline that runs its steps in containers.
FROM python:3.12-slim
# procps, because a CI system that runs a step inside a container finds what to
# stop with `ps`. Without it a cancelled build leaves its load running.
# The upgrade is for what the base image has not caught up with yet.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11.29 /uv /usr/local/bin/uv
WORKDIR /srv

COPY pyproject.toml uv.lock ./
# Every workspace member's manifest, because uv resolves all of it. Only the
# command's source follows.
COPY apps/agent/pyproject.toml apps/agent/
COPY apps/api/pyproject.toml apps/api/
COPY apps/worker/pyproject.toml apps/worker/
COPY packages/contracts/python/pyproject.toml packages/contracts/python/
COPY packages/executor-sdk/pyproject.toml packages/executor-sdk/
COPY packages/cli packages/cli
RUN uv sync --locked --no-dev --no-editable --package plimsoll-cli && rm /usr/local/bin/uv

# A pipeline runs this as whatever user it likes, so nothing here needs to be
# written to, and home is somewhere anybody may.
ENV PATH=/srv/.venv/bin:$PATH HOME=/tmp PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
# Not an entrypoint: pipelines start the container with a command of their own.
CMD ["plimsoll", "--help"]
