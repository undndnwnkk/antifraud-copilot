#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v db="$KNOWLEDGE_DB_NAME" \
  -v owner="$KNOWLEDGE_DB_USER" -v owner_pass="$KNOWLEDGE_DB_PASSWORD" \
  -v ro="$KNOWLEDGE_RO_USER" -v ro_pass="$KNOWLEDGE_RO_PASSWORD" \
  -v mem="$KNOWLEDGE_MEMORY_USER" -v mem_pass="$KNOWLEDGE_MEMORY_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE %I WITH LOGIN', name)
FROM (VALUES (:'owner'), (:'ro'), (:'mem')) AS roles(name)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name) \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', name, pass)
FROM (VALUES (:'owner', :'owner_pass'), (:'ro', :'ro_pass'), (:'mem', :'mem_pass')) AS roles(name, pass) \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'owner')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO :"ro", :"mem";
\connect :"db"
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"ro", :"mem";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public GRANT SELECT ON TABLES TO :"ro";
SQL
