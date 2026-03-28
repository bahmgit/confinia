FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

WORKDIR /workspace

COPY pyproject.toml uv.lock README.md /workspace/
COPY src /workspace/src
COPY ops /workspace/ops
COPY docs /workspace/docs
COPY alpha-lab/pyproject.toml alpha-lab/uv.lock /workspace/alpha-lab/
COPY alpha-lab/src /workspace/alpha-lab/src
COPY alpha-lab/config /workspace/alpha-lab/config

RUN uv sync --frozen \
    && cd alpha-lab \
    && uv sync --frozen

CMD ["bash"]
