# Vantage AI Customer-Hosted Connector
# ======================================
# Runs entirely inside the customer's environment.
# Database credentials never leave this container.

FROM python:3.11-slim

# Security: non-root user
RUN groupadd -r connector && useradd -r -g connector connector

WORKDIR /app

# Install OS dependencies for database drivers
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libpq-dev \
        default-libmysqlclient-dev \
        unixodbc-dev \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

# State directory (connector_uuid + credential stored here after registration)
RUN mkdir -p /data && chown connector:connector /data
ENV CONNECTOR_STATE_FILE=/data/.connector_state

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fs http://localhost:8080/health || exit 1

# Non-root
USER connector

EXPOSE 8080

CMD ["python", "main.py"]
