"""Run the dbt project in dbt/ against the test database (TEST_DATABASE_URL)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

DBT_DIR = Path(__file__).resolve().parents[1] / "dbt"


def run_dbt(db_url: str, *args: str, vars: dict | None = None) -> subprocess.CompletedProcess:
    u = urlparse(db_url)
    env = {
        **os.environ,
        "DBT_HOST": u.hostname or "localhost",
        "DBT_PORT": str(u.port or 5432),
        "DBT_USER": unquote(u.username or "postgres"),
        "DBT_PASSWORD": unquote(u.password or ""),
        "DBT_DBNAME": u.path.lstrip("/"),
        # profiles.yml defaults to require (Supabase); the local test DB has no SSL.
        "DBT_SSLMODE": parse_qs(u.query).get("sslmode", ["prefer"])[0],
    }
    cmd = [str(Path(sys.executable).parent / "dbt"), *(args or ("build",)),
           "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    if vars:
        cmd += ["--vars", json.dumps(vars)]
    return subprocess.run(cmd, env=env, capture_output=True, text=True)


def build(conn, db_url: str, *args: str, vars: dict | None = None) -> None:
    """Commit the test connection's work, then `dbt build`; fail loudly with dbt's output."""
    conn.commit()
    r = run_dbt(db_url, *(args or ("build",)), vars=vars)
    assert r.returncode == 0, r.stdout + r.stderr
