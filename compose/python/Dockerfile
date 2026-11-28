# One image for every Python service in the stack; compose picks the command.
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src ./src
# Named Cypher queries are loaded at runtime from /app/cypher; scenario files (agent
# definitions, the Ossie models) from /app/scenarios.
COPY cypher ./cypher
COPY scenarios ./scenarios
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
