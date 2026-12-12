# TerraLens Pro v3.2 — Production Dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    HOST=0.0.0.0

WORKDIR /app

# System dependencies for reportlab, matplotlib, Pillow, and imageio-ffmpeg
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libfreetype6-dev \
    libjpeg62-turbo-dev \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn>=22.0

COPY . .
RUN mkdir -p /app/.cache /app/.data /app/.projects

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1

CMD ["gunicorn", "-c", "gunicorn.conf.py", "server:app"]
