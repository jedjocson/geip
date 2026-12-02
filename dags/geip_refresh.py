"""Weekly refresh of the GEIP World Bank indicators.

    fetch_worldbank  ->  ingest_worldbank (raw tables)  ->  dbt_build (staging, core + tests)

The repo is mounted at /opt/geip and on PYTHONPATH (see docker-compose.yml), so
this calls fetch.py and ingest.py directly. Both are idempotent: unchanged
downloads are skipped, so retries and manual re-triggers are safe.

Trigger with config to backfill, e.g. {"start_year": 2000} or {"force": true}.
"""

from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.models.param import Param
from airflow.operators.bash import BashOperator


@dag(
    dag_id="geip_refresh",
    schedule="0 6 * * 1",  # Mondays 06:00 UTC
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    params={
        "start_year": Param(None, type=["null", "integer"], description="first year dbt builds into core (default: last 10 years)"),
        "force": Param(False, type="boolean", description="reload raw files already ingested"),
    },
    default_args={"owner": "geip"},
    tags=["geip", "worldbank"],
)
def geip_refresh():
    @task(retries=3, retry_delay=timedelta(minutes=10), retry_exponential_backoff=True)
    def fetch_worldbank() -> None:
        import fetch

        failed = fetch.fetch_all(fetch.DEFAULT_SOURCES)
        if failed:
            # fetch_all keeps the previous files for failures; raising lets Airflow retry.
            raise RuntimeError(f"{failed} World Bank download(s) failed")

    @task(retries=1, retry_delay=timedelta(minutes=5))
    def ingest_worldbank(params=None) -> None:
        import ingest

        argv = ["--no-fetch"]
        if params.get("force"):
            argv.append("--force")
        status = ingest.main(argv)
        if status:
            raise RuntimeError(f"ingest.py exited with status {status}")

    # Builds staging and core from the raw tables, then runs every dbt test. A failing test
    # fails the task, so bad data is flagged here instead of reaching the dashboard.
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=(
            "/opt/airflow/dbt-venv/bin/dbt build "
            "--project-dir /opt/geip/dbt --profiles-dir /opt/geip/dbt "
            "{% if params.start_year %}--vars '{start_year: {{ params.start_year }}}'{% endif %}"
        ),
        retries=1,
        retry_delay=timedelta(minutes=5),
    )

    fetch_worldbank() >> ingest_worldbank() >> dbt_build


geip_refresh()
