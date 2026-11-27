# Configuration reference

Everything personal lives in two files in `config/`. Both are git-ignored.

| File | Start from |
|---|---|
| `config/config.yaml` | `config/config.example.yaml` |
| `config/candidate_profile.txt` | `config/example_profile.txt` |

If `config.yaml` is missing, the example config is used, and `python src/check_setup.py` warns you.

## candidate

| Key | Meaning |
|---|---|
| `profile_file` | Your CV profile file name inside `config/`. |
| `wanted` | Roles you want. Sent to the AI as-is. |
| `not_wanted` | Roles you never want. These are scored 25 or lower. |
| `domain_notes` | Experience the AI should credit beyond exact keyword matches. |
| `seniority` | Your level and which experience asks are a fit. |
| `work_authorization` | Visa situation, e.g. "EU citizen" or "needs sponsorship". |
| `cvs` | Your CV variants: a short code and a description. One entry is fine. |
| `cv_choice_rule` | One line on when to pick which CV. |

## locations

| Key | Meaning |
|---|---|
| `scope` | Where you want to work, in words. |
| `countries` | List of `name`, `flag`, `priority` (1 = top), optional `note`, and `keywords` matched against the job location. |
| `default_priority` | Priority for jobs that match no country. |
| `default_label` | How that bucket is described to the AI. |
| `local_sources` | Source names that always count as your top country (useful when a board reports only a city). |
| `blocked_languages` | If the AI finds one of these as a mandatory language, the job is not alerted. Soft wording like "nice to have" is allowed through. |

## industry_priority

`name` and `keywords` for an industry you know well. Jobs mentioning it become tier 2, so they are scored even when the title isn't an exact match.

## title_filters

| Key | Meaning |
|---|---|
| `always_exclude` | Title words that always drop a job. |
| `exclude` | Title words that drop a job unless it also contains a `keep_if_contains` word. |
| `keep_if_contains` | Rescue words. "BI Developer" survives because of "bi". |
| `exclude_level` | Level words (intern, trainee) that always drop a job. |

Matching is whole-word and case-insensitive.

## extract

| Key | Meaning |
|---|---|
| `strong_keywords` | +3 when in the title, +1 when in the tags. |
| `support_keywords` | +1 when in the title. |
| `arbeitnow.enabled / max_pages / min_relevance` | Arbeitnow source switch, pages per run (100 jobs each), minimum relevance to keep. |
| `local_boards.enabled / sources` | Apify job boards switch and which ones to run. |
| `local_boards.days_old_initial / days_old_daily` | Look-back for a manual run vs. the daily DAG run. |
| `local_boards.max_detail_per_source` | Max jobs per board to fetch full descriptions for (Apify cost control). |
| `local_boards.max_other_per_source` | Max tier-3 jobs per board the LLM screen may keep. |

## tiers and dedupe

| Key | Default | Meaning |
|---|---|---|
| `tiers.field_relevance` | 3 | Keyword relevance at or above this = tier 1. |
| `tiers.field_similarity` | 0.72 | CV embedding similarity at or above this = tier 1. |
| `dedupe.similarity` | 0.93 | Embedding similarity for a possible repost. |
| `dedupe.title_overlap` | 0.75 | Title word overlap also needed (same company required too). |

## scoring

| Key | Default | Meaning |
|---|---|---|
| `model` | claude-haiku-5-5 | Anthropic model used for scoring and screening. |
| `prompt_version` | v1 | Saved with every score. Change it when you change scoring wording. |
| `daily_cap` | 60 | Max jobs scored per run. Your main cost control. |
| `max_job_age_days` | 30 | Older jobs are not scored. |
| `evidence_chunks` | 6 | CV chunks retrieved per job. |

## alerts

| Key | Default | Meaning |
|---|---|---|
| `min_maybe_score` | 45 | "maybe" jobs below this are not sent. "apply" jobs are always sent. |
| `min_maybe_score_priority1` | 35 | Lower bar for your top-priority country. |
| `max_per_other_country` | 2 | Cap per non-top country per day. |
| `other_countries_apply_only` | true | Only send "apply" verdicts from other countries. |

## schedule

`run_time` ("HH:MM") and `timezone` (IANA name, e.g. `Europe/Berlin`). After changing them, restart the scheduler: `docker compose restart airflow-scheduler`. Also set `TZ` in `.env` so the Airflow UI shows the same timezone.

## Environment variables (.env)

| Variable | Needed for |
|---|---|
| `ANTHROPIC_API_KEY` | Scoring and screening |
| `TELEGRAM_BOT_TOKEN` | Alerts and buttons |
| `TELEGRAM_CHAT_ID` | Where alerts go (see the README for how to get it) |
| `APIFY_TOKEN` | Only if `local_boards.enabled` is true |
| `TZ` | Airflow UI timezone |
| `AIRFLOW_ADMIN_USER`, `AIRFLOW_ADMIN_PASSWORD` | Airflow login, created on first start |
