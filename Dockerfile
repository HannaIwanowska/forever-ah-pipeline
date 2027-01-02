# Container image shared by two Cloud Run jobs: snapshot collection
# (scripts/run_collection.py, the default command) and aggregation
# (scripts/run_aggregation.py, set as the command of its job).
# Secrets are never part of the image: at run time the collection job gets
# CLIENT_ID and CLIENT_SECRET from Secret Manager as environment variables.
# The aggregation job needs no secrets.
#
# Build from the repository root:
#   docker build --platform linux/amd64 --provenance=false -t forever-ah-pipeline:local .
#
# Base images are pinned by digest, as the GitHub Actions are pinned to SHAs.
# To update one, read the new digest with:
#   docker buildx imagetools inspect <image>:<tag>

# ---- Build stage: install the locked dependencies and the package ----
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

# Only the uv binary, from the official uv image (same version as used locally).
COPY --from=astral/uv:0.10.12@sha256:72ab0aeb448090480ccabb99fb5f52b0dc3c71923bffb5e2e26517a1c27b7fec /uv /bin/uv

# UV_COMPILE_BYTECODE: compile .py files now, not on every job start.
# UV_LINK_MODE: copy files out of the cache mount (hard links cannot cross mounts).
# UV_PYTHON_DOWNLOADS: use the Python from the base image, never download another one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first, without the project: this layer is rebuilt only when
# pyproject.toml or uv.lock change. --locked fails if uv.lock is out of date.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

# Then the package itself. --no-editable installs it into the virtual
# environment, so the runtime stage does not need src/.
# README.md is required by the build backend (readme in pyproject.toml).
COPY README.md ./
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---- Runtime stage: only what the job needs to run ----
# Same base image as the build stage: the virtual environment links to its Python.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# PYTHONUNBUFFERED: write output immediately, so Cloud Logging receives it in order.
# PATH: "python" is the interpreter of the virtual environment.
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Unprivileged system user, without a home directory or login shell.
RUN useradd --system --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

# The files stay owned by root, so the job cannot change its own code or config.
# Both scripts find the config at ../config/collection.yaml.
COPY --from=builder /app/.venv ./.venv
COPY scripts/run_collection.py scripts/run_aggregation.py ./scripts/
COPY config/collection.yaml ./config/

USER app

# Exec form: no shell in between, Python is the container's main process.
CMD ["python", "scripts/run_collection.py"]
