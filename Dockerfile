# StandupOS Meeting API - Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Copy requirements
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code (only the StandupOS API files needed)
COPY standup_api.py ./
COPY sentry_init.py ./
COPY standup_models.py ./
COPY quality_gate.py ./
COPY prep_audit.py ./
COPY pm_audit.py ./
COPY models.py ./
COPY standup_db.py ./
COPY standup_responses.py ./
COPY dependencies.py ./
COPY chat_backend/ ./chat_backend/
COPY shared/ ./shared/
COPY autonomous/ ./autonomous/
COPY docs/ ./docs/
COPY standup_routes/ ./standup_routes/
COPY post_decision/ ./post_decision/
# Orchestrators bundled for toolbelt trigger-cycle endpoint.
# Copied into build context by deploy.sh before docker build.
COPY orchestrators/ /orchestrators/

# Create logs directory
RUN mkdir -p /app/logs

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8080}/health || exit 1

# Run the application
CMD uvicorn standup_api:app --host 0.0.0.0 --port ${PORT:-8080}