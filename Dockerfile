FROM apache/airflow:2.10.5-python3.12

RUN pip install --no-cache-dir "pandas>=3.1" "psycopg[binary]>=3.3" "requests>=2.32"