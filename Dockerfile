# Use official lightweight Python base
FROM python:3.11-slim

# System setup
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

# Install system dependencies (needed for compiling some packages if any)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy pyproject.toml and README first to cache dependency layers
COPY pyproject.toml README.md ./

# Install dependencies directly using pip (from pyproject.toml)
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir .

# Copy full application code
COPY . .

# Ensure the static DB is present and built (fall back if not seeded during build)
# SQLite is read-only at runtime inside stateless Cloud Run container.
RUN if [ ! -f data/sales.db ]; then \
        echo "Database not seeded. Running ingest script..." && \
        python data/ingest.py; \
    fi

# Expose production port
EXPOSE 8080

# Run FastAPI production webserver
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
