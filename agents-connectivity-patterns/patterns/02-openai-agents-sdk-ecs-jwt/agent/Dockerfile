# Pattern 2 image: Streamlit and the OpenAI Agents SDK in one process tree. Build context
# is the pattern directory, so the image installs the same locked dependencies as local
# development. The image contains no AWS SDK and no credentials.
FROM --platform=linux/arm64 ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group agent --no-install-project

COPY agent/src ./src

RUN useradd --system --uid 10001 agent
USER agent

EXPOSE 8501
# 0.0.0.0 inside the container: the task publishes no port and its security group has
# no inbound rule; run-local.sh publishes it on 127.0.0.1 only.
CMD ["/app/.venv/bin/streamlit", "run", "src/streamlit_app.py", \
     "--server.address", "0.0.0.0", "--server.port", "8501", "--server.headless", "true"]
