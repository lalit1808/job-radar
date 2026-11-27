# Troubleshooting

Start with the setup check. It tests your config, profile, keys and database:

```bash
docker compose exec airflow-scheduler python /opt/airflow/src/check_setup.py
```

| Problem | Fix |
|---|---|
| No Telegram message in the morning | The computer was asleep at run time. Airflow doesn't catch up on missed runs, so trigger `job_radar_daily` by hand in the UI, or run Job Radar on a machine that stays on. |
| `send_alerts` prints "No chat ID found" | Send any message to your bot in Telegram, then run `send_alerts.py` again and copy the chat ID into `.env`. |
| Changes to `.env` are ignored | Run `docker compose up -d` so the containers restart with the new values. |
| DAG doesn't appear or shows an import error | Check `config/config.yaml` is valid YAML: spaces not tabs, consistent indentation. Pasting YAML through chat apps often breaks indentation, so download the file instead. |
| `embed_jobs` is killed (exit code 137) | Docker ran out of memory. Give Docker Desktop more memory, or lower `BATCH_SIZE` in `src/embed_jobs.py`. |
| Many jobs scored as "skip" | Loosen `title_filters`, add words to `strong_keywords`, or make `wanted` broader. |
| Too many irrelevant alerts | Raise `alerts.min_maybe_score`, or add titles to `title_filters.exclude`. |
| Same job alerted twice | Lower `dedupe.similarity` slightly (e.g. 0.90). Duplicates need the same company. |
| Anthropic rate limit errors | Retries handle short bursts. If they persist, lower `MAX_WORKERS` in `src/score_jobs.py` or lower `scoring.daily_cap`. |
| "why me" button says no points yet | That job was scored before why-me existed. New jobs get them automatically. |
| Windows: can't rename or delete the project folder | Close PyCharm/VS Code and any terminal open in the folder first. |
| Port 8081 or 5433 already in use | Change the left-hand port in `docker-compose.yml`, e.g. `"8082:8080"`. |

To re-score jobs after changing the prompt, change `scoring.prompt_version`. Jobs that are already scored keep their score; new jobs use the new version.
