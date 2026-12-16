# AgentCore Runtime image for the Pattern 1 Strands agent. Build context is the pattern
# directory so the image installs the same locked dependencies as local development.
FROM --platform=linux/arm64 ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    DOCKER_CONTAINER=1

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group agent --no-install-project

COPY agent/src ./src

RUN useradd --system --uid 10001 agent
USER agent

EXPOSE 8080
CMD ["/app/.venv/bin/python", "src/handler.py"]
