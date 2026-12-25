# syntax=docker/dockerfile:1
# One image for the API, the scheduler and the migrations: only the command changes.

# --- Build: install the locked dependencies and the package into a virtualenv ---
FROM python:3.12-slim AS build

# The uv version that wrote uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

# Compile to bytecode now, not on the first request; copy files out of uv's
# cache, which is not in the final image; use the image's Python, not one
# downloaded by uv.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first: this layer is rebuilt only when uv.lock changes, not on
# every change to the code.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
# Not editable: the package is copied into the virtualenv, so the final image
# does not need src/.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# --- Lambda: the same code on AWS's Python 3.12 base image (docker build --target lambda) ---
# The base brings the Lambda runtime client, and an emulator to invoke the
# image locally. Its Python lives elsewhere than python:3.12-slim's, so the
# virtualenv above cannot be copied: the locked packages are installed into
# the function's directory instead. Built before the last stage, so that
# `docker compose build` still builds the runtime image below.
FROM public.ecr.aws/lambda/python:3.12 AS lambda

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN --mount=from=ghcr.io/astral-sh/uv:0.13.9,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv export --locked --no-dev --no-emit-project --no-hashes --output-file /tmp/requirements.txt \
    && uv pip install --python /var/lang/bin/python3.12 --requirement /tmp/requirements.txt \
       --target "${LAMBDA_TASK_ROOT}" \
    && rm /tmp/requirements.txt

# The package as plain files, and what the migrations and the seed read.
COPY src/stockpilot ${LAMBDA_TASK_ROOT}/stockpilot
COPY alembic.ini pyproject.toml ${LAMBDA_TASK_ROOT}/
COPY migrations ${LAMBDA_TASK_ROOT}/migrations
COPY scripts ${LAMBDA_TASK_ROOT}/scripts
# Compiled now: the function's directory is read-only, and compiling on every
# cold start would slow it down.
RUN python -m compileall -q ${LAMBDA_TASK_ROOT}/stockpilot ${LAMBDA_TASK_ROOT}/migrations \
    ${LAMBDA_TASK_ROOT}/scripts

# Each function names its own handler; the API's is the default.
CMD ["stockpilot.lambda_handlers.api"]

# --- Runtime: the virtualenv and what the commands read, without uv or sources ---
FROM python:3.12-slim AS runtime

# Not root: a process that is broken into cannot change the image's files.
RUN useradd --create-home --uid 10001 stockpilot

WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# Alembic reads its settings from alembic.ini and pyproject.toml.
COPY alembic.ini pyproject.toml ./
COPY migrations ./migrations
COPY scripts ./scripts

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER stockpilot
EXPOSE 8000

# /health answers 503 while the database is down: then the container is unhealthy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)"]

CMD ["uvicorn", "stockpilot.main:app", "--host", "0.0.0.0", "--port", "8000"]
