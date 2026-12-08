#!/bin/bash
set -e

echo "=== Authentik Fix Script Starting ==="
cd /home/dad

# Backup old compose
if [ -f docker-compose.yml ]; then
    cp docker-compose.yml docker-compose.yml.bak.$(date +%Y%m%d-%H%M)
    echo "Backed up old docker-compose.yml"
fi

# Write clean compose file
cat > docker-compose.yml << 'COMPOSE'
version: "3.8"

services:
  authentik-server:
    image: ghcr.io/goauthentik/server:2026.5.2
    container_name: authentik-server-1
    restart: unless-stopped
    command: server
    environment:
      AUTHENTIK_REDIS__HOST: authentik-redis-1
      AUTHENTIK_POSTGRESQL__HOST: authentik-postgresql-1
      AUTHENTIK_POSTGRESQL__USER: authentik
      AUTHENTIK_POSTGRESQL__PASSWORD: REDACTED
      AUTHENTIK_POSTGRESQL__NAME: authentik
      AUTHENTIK_SECRET_KEY: REDACTED
    networks:
      - authentik_default
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:9000/-/health/live/"]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 60s

  authentik-worker:
    image: ghcr.io/goauthentik/server:2026.5.2
    container_name: authentik-worker-1
    restart: unless-stopped
    command: worker
    environment:
      AUTHENTIK_REDIS__HOST: authentik-redis-1
      AUTHENTIK_POSTGRESQL__HOST: authentik-postgresql-1
      AUTHENTIK_POSTGRESQL__USER: authentik
      AUTHENTIK_POSTGRESQL__PASSWORD: REDACTED
      AUTHENTIK_POSTGRESQL__NAME: authentik
      AUTHENTIK_SECRET_KEY: REDACTED
    networks:
      - authentik_default

  authentik-ldap:
    image: ghcr.io/goauthentik/ldap:2026.5.2
    container_name: authentik-ldap-1
    restart: unless-stopped
    environment:
      AUTHENTIK_HOST: http://authentik-server-1:9443
      AUTHENTIK_TOKEN: REDACTED
      AUTHENTIK_INSECURE: "true"
    ports:
      - "389:3389"
      - "636:6636"
    networks:
      - authentik_default
    depends_on:
      authentik-server:
        condition: service_healthy

  authentik-postgresql:
    image: postgres:16-alpine
    container_name: authentik-postgresql-1
    restart: unless-stopped
    environment:
      POSTGRES_USER: authentik
      POSTGRES_PASSWORD: REDACTED
      POSTGRES_DB: authentik
    command: postgres -c idle_in_transaction_session_timeout=0 -c statement_timeout=0 -c tcp_keepalives_idle=60 -c tcp_keepalives_interval=10 -c tcp_keepalives_count=5
    volumes:
      - authentik_postgres:/var/lib/postgresql/data
    networks:
      - authentik_default

  authentik-redis:
    image: redis:alpine
    container_name: authentik-redis-1
    restart: unless-stopped
    networks:
      - authentik_default

networks:
  authentik_default:
    external: true

volumes:
  authentik_postgres:
COMPOSE

echo "Clean docker-compose.yml written."

# Stop everything
echo "Stopping stack..."
docker compose down || true

# Start in safe order
echo "Starting PostgreSQL + Redis..."
docker compose up -d authentik-postgresql authentik-redis
sleep 25

echo "Starting Server + Worker..."
docker compose up -d authentik-server authentik-worker
sleep 60

echo "Starting LDAP outpost..."
docker compose up -d authentik-ldap

echo ""
echo "=== Final Status ==="
docker compose ps

echo ""
echo "=== LDAP Logs ==="
docker logs authentik-ldap-1 --tail=80

echo ""
echo "Fix script completed."

# Force remove any stuck containers
echo "Removing any stuck containers..."
docker rm -f authentik-ldap-1 authentik-server-1 authentik-worker-1 authentik-postgresql-1 authentik-redis-1 2>/dev/null || true

# Restart the fix process
echo "Starting clean stack..."
docker compose down || true

# Start in safe order
echo "Starting PostgreSQL + Redis..."
docker compose up -d authentik-postgresql authentik-redis
sleep 30

echo "Starting Server + Worker..."
docker compose up -d authentik-server authentik-worker
sleep 60

echo "Starting LDAP outpost..."
docker compose up -d authentik-ldap

echo ""
echo "=== Final Status ==="
docker compose ps

echo ""
echo "=== LDAP Logs ==="
docker logs authentik-ldap-1 --tail=80

echo ""
echo "Fix script completed. Your database is safe."

# Force remove stuck containers
echo "Removing stuck containers..."
docker rm -f authentik-postgresql-1 authentik-ldap-1 authentik-server-1 authentik-worker-1 authentik-redis-1 2>/dev/null || true

# Start clean
echo "Starting clean stack..."
docker compose down || true

echo "Starting PostgreSQL + Redis..."
docker compose up -d authentik-postgresql authentik-redis
sleep 30

echo "Starting Server + Worker..."
docker compose up -d authentik-server authentik-worker
sleep 60

echo "Starting LDAP..."
docker compose up -d authentik-ldap

echo ""
echo "=== Final Status ==="
docker compose ps

echo ""
echo "=== LDAP Logs ==="
docker logs authentik-ldap-1 --tail=80

echo "Fix completed. Database preserved."
