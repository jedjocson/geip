"""Weekly refresh of the GEIP WTO data.

    fetch_wto  ->  ingest_wto (raw tables)  ->  dbt_build (staging, core, marts + tests)

The repo is mounted at /opt/geip and on PYTHONPATH (see docker-compose.yml), so
this calls fetch_wto.py and ingest_wto.py directly. Both are idempotent: unchanged
downloads are skipped, so retries and manual re-triggers are safe.

Trigger with config to backfill, e.g. {"start_year": 2005} or {"force": true}.
"""

from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException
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
        "force": Param(False, type="boolean", description="reload a raw download already ingested"),
    },
    default_args={"owner": "geip"},
    tags=["geip", "wto"],
)
def geip_refresh():
    @task(retries=3, retry_delay=timedelta(minutes=10), retry_exponential_backoff=True)
    def fetch_wto() -> None:
        import os

        import fetch_wto

        if not os.environ.get(fetch_wto.KEY_ENV, "").strip():
            raise AirflowFailException(f"{fetch_wto.KEY_ENV} is not set: add it to .env and run docker compose up -d")
        fetch_wto.fetch()  # keeps the previous file on failure; raising lets Airflow retry

    @task(retries=1, retry_delay=timedelta(minutes=5))
    def ingest_wto(params=None) -> None:
        import ingest_wto

        argv = ["--no-fetch"]
        if params.get("force"):
            argv.append("--force")
        status = ingest_wto.main(argv)
        if status:
            raise RuntimeError(f"ingest_wto.py exited with status {status}")

    # Builds staging, core and marts from the raw tables, then runs every dbt test. A failing
    # test fails the task, so bad data is flagged here instead of reaching the dashboard.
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

    fetch_wto() >> ingest_wto() >> dbt_build


geip_refresh()
