import sys
from datetime import timedelta
import pendulum
from airflow import DAG
from airflow.operators.bash import BashOperator

SRC = "/opt/airflow/src"
sys.path.insert(0, SRC)
import settings

TZ = settings.get("schedule.timezone", "UTC")

default_args = {
    "owner": "jobradar",
    "retries": 1,
    "retry_delay": timedelta(minutes=5),
}

daily_env = {"JOBRADAR_MODE": "daily"}


def step(task_id, script, timeout_minutes, **kwargs):
    return BashOperator(
        task_id=task_id,
        bash_command=f"cd {SRC} && python {script}",
        env=daily_env,
        append_env=True,
        execution_timeout=timedelta(minutes=timeout_minutes),
        **kwargs,
    )


with DAG(
    dag_id="job_radar_daily",
    description="Daily job radar: extract, load, embed, RAG-scored by AI, Telegram alert",
    schedule=settings.cron_schedule(),
    start_date=pendulum.datetime(2026, 11, 25, tz=TZ),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["job-radar", "llm"],
) as dag:

    extract_arbeitnow = step("extract_arbeitnow", "extract_jobs.py", 15)
    extract_local = step("extract_local_boards", "extract_jobs_malta.py", 50)
    load_jobs = step("load_jobs", "load_jobs.py", 10, trigger_rule="all_done")
    embed_jobs = step("embed_jobs", "embed_jobs.py", 20)
    build_profile_index = step("build_profile_index", "build_profile_index.py", 10)
    score_jobs = step("score_jobs", "score_jobs.py", 30)
    send_alerts = step("send_alerts", "send_alerts.py", 10)

    [extract_arbeitnow, extract_local] >> load_jobs >> embed_jobs >> score_jobs >> send_alerts
    build_profile_index >> [extract_local, score_jobs]
