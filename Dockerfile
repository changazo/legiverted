FROM python:3.12-slim

ARG INSTALL_DOCLING=true
ARG UV_VERSION=0.11.29
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_PROGRESS=1 \
    UV_LINK_MODE=copy

RUN apt-get update && apt-get install -y --no-install-recommends \
      ghostscript \
      qpdf \
      tesseract-ocr \
      tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "uv==${UV_VERSION}"
WORKDIR /app
COPY . /app

RUN if [ "$INSTALL_DOCLING" = "true" ]; then \
      uv sync --locked --no-dev --extra full; \
    else \
      uv sync --locked --no-dev --extra ocr; \
    fi

ENTRYPOINT ["uv", "run", "--no-sync", "legiverted"]
CMD ["--help"]
