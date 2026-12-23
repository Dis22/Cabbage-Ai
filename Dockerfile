FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=10000

# Minimal runtime libraries for OpenCV headless and ONNX Runtime CPU
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy application code, templates, and lightweight ONNX model
COPY app.py best.onnx ./
COPY templates ./templates

# Run as a non-root user
RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 10000

# Use shell form so Render's injected PORT env var is respected automatically
CMD sh -c 'exec gunicorn --workers 1 --threads 2 --timeout 120 --graceful-timeout 30 --bind 0.0.0.0:${PORT:-10000} app:app'
