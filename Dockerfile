FROM python:3.13-slim

# No .pyc files, and logs appear right away.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install packages first, so Docker can reuse this layer when only the code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini .

# Run as a normal user, not root.
RUN useradd --create-home bot && mkdir -p data && chown bot data
USER bot

# Render (and most hosts) tell the app which port to use in $PORT.
# Database migrations run inside the app on startup.
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
