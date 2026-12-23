#!/bin/bash
# Runs once, when the data volume is first created. Creates the project's roles and databases.
#
#   pel_owner     NOLOGIN. Owns every MCP-PEL table, view and function.
#   pel_migrator  LOGIN. Runs Alembic migrations and loads synthetic fixtures (member of pel_owner).
#   pel_app       LOGIN. The gateway's control-plane role. No access to the finance schema.
#   pel_query     LOGIN. May only execute the registered aggregate function. No table access.
#   pel_console   LOGIN. The operator console (P8): reads the registry, job metadata, app state
#                 and audit; decides approvals. No finance data, no job payloads, no artifacts.
#   pel_hr        LOGIN. The HR managed view (2026-12-23): may only execute finance.hr_records and
#                 finance.hr_departments, for the managed viewer. No table access.
#   keycloak      LOGIN. Owns the separate keycloak database and nothing else.
#
# Passwords come from Docker secrets and are never written to a log.
set -euo pipefail

read_secret() { tr -d '\n' < "/run/secrets/$1"; }

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  --set=migrator_pw="$(read_secret pg_migrator)" \
  --set=app_pw="$(read_secret pg_app)" \
  --set=query_pw="$(read_secret pg_query)" \
  --set=keycloak_pw="$(read_secret pg_keycloak)" \
  --set=console_pw="$(read_secret pg_console)" \
  --set=hr_pw="$(read_secret pg_hr)" <<'SQL'
CREATE ROLE pel_owner NOLOGIN;
CREATE ROLE pel_migrator LOGIN PASSWORD :'migrator_pw' IN ROLE pel_owner;
CREATE ROLE pel_app LOGIN PASSWORD :'app_pw';
CREATE ROLE pel_query LOGIN PASSWORD :'query_pw';
CREATE ROLE keycloak LOGIN PASSWORD :'keycloak_pw';
CREATE ROLE pel_console LOGIN PASSWORD :'console_pw';
CREATE ROLE pel_hr LOGIN PASSWORD :'hr_pw';

CREATE DATABASE mcp_pel OWNER pel_owner;
CREATE DATABASE keycloak OWNER keycloak;

REVOKE ALL ON DATABASE mcp_pel FROM PUBLIC;
REVOKE ALL ON DATABASE keycloak FROM PUBLIC;
GRANT CONNECT ON DATABASE mcp_pel TO pel_migrator, pel_app, pel_query, pel_console, pel_hr;
GRANT CONNECT ON DATABASE keycloak TO keycloak;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname mcp_pel <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO pel_owner;
SQL
