FROM apache/airflow:2.10.5-python3.12

RUN pip install --no-cache-dir "pandas>=3.1" "psycopg[binary]>=3.3" "requests>=2.32"

# dbt lives in its own venv so its dependencies can't conflict with Airflow's.
RUN python -m venv /opt/airflow/dbt-venv \
 && /opt/airflow/dbt-venv/bin/pip install --no-cache-dir "dbt-core>=1.10,<1.11" "dbt-postgres>=1.10,<1.11"
