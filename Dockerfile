FROM python:3.12-slim

ARG INSTALL_DOCLING=true
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

RUN apt-get update && apt-get install -y --no-install-recommends \
      ghostscript \
      qpdf \
      tesseract-ocr \
      tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv
WORKDIR /app
COPY . /app

RUN uv sync --no-dev --extra ocr && \
    if [ "$INSTALL_DOCLING" = "true" ]; then uv pip install -r requirements/docling.txt; fi

ENTRYPOINT ["uv", "run", "--no-sync", "legiverted"]
CMD ["--help"]
