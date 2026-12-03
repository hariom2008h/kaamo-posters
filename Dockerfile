FROM python:3.11-slim

# Install HarfBuzz, FriBidi, and libraqm runtime deps for accurate Devanagari shaping + OpenCV runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    libraqm0 \
    libharfbuzz0b \
    libfribidi0 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake bundled fonts, templates, and service code into the image (no runtime font fetches)
COPY fonts/ ./fonts/
COPY templates/ ./templates/
COPY src/ ./src/
COPY web/ ./web/

# Run as non-root user
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

ENV PYTHONUNBUFFERED=1
ENV POSTER_ENABLE_WORKER=1
EXPOSE 8000

CMD ["sh", "-c", "uvicorn src.server:app --host 0.0.0.0 --port ${PORT:-8000}"]
