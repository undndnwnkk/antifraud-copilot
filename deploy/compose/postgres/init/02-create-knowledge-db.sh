#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v db="$KNOWLEDGE_DB_NAME" \
  -v owner="$KNOWLEDGE_DB_USER" -v owner_pass="$KNOWLEDGE_DB_PASSWORD" \
  -v ro="$KNOWLEDGE_RO_USER" -v ro_pass="$KNOWLEDGE_RO_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE %I WITH LOGIN PASSWORD %L', :'owner', :'owner_pass')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'owner') \gexec
SELECT format('CREATE ROLE %I WITH LOGIN PASSWORD %L', :'ro', :'ro_pass')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'ro') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'owner')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO :"ro";
\connect :"db"
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"ro";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public GRANT SELECT ON TABLES TO :"ro";
SQL
