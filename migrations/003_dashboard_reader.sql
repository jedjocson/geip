-- Read-only login for the Streamlit dashboard: SELECT on the marts schema, nothing else.
-- Safe to run again (e.g. to change the password).
--
--   set -a; . ./.env; set +a
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v reader_password="$(openssl rand -hex 24)" \
--        -f migrations/003_dashboard_reader.sql
--
-- The dashboard then connects through the same Supabase session pooler as the pipeline, with user
-- dashboard_reader.<project-ref> (see SETUP.md, part 5).

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dashboard_reader') THEN
        CREATE ROLE dashboard_reader LOGIN;
    END IF;
END
$$;

-- psql fills in :'reader_password' (quoted); nothing is echoed.
ALTER ROLE dashboard_reader PASSWORD :'reader_password';

-- A runaway query from the public app can't tie up the database.
ALTER ROLE dashboard_reader SET statement_timeout = '15s';
ALTER ROLE dashboard_reader SET default_transaction_read_only = on;

GRANT USAGE ON SCHEMA marts TO dashboard_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA marts TO dashboard_reader;
-- dbt drops and recreates the mart tables on every build; new tables owned by postgres inherit this.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA marts GRANT SELECT ON TABLES TO dashboard_reader;
