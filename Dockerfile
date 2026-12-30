FROM python:3.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

FROM base AS worker
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN uv sync --locked --no-dev --extra worker
COPY src/patient_agent/ src/patient_agent/
CMD ["python", "src/patient_agent/case_tracking.py"]

FROM base AS dashboard
COPY src/ src/
COPY knowledge/ knowledge/
COPY .streamlit/config.toml .streamlit/config.toml
EXPOSE 8501
CMD ["streamlit", "run", "src/patient_agent/gpt_stream_lit.py", "--server.address=0.0.0.0", "--server.headless=true"]
