# Job Radar

[![tests](https://github.com/lalit1808/job-radar/actions/workflows/tests.yml/badge.svg)](https://github.com/lalit1808/job-radar/actions/workflows/tests.yml)
![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![Airflow](https://img.shields.io/badge/orchestration-Airflow-017CEE)
![pgvector](https://img.shields.io/badge/vector%20DB-pgvector-336791)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**An AI job-search pipeline that reads new job ads every morning, scores each one against your CV, and sends only the ones worth your time to Telegram.**

Each alert says how well you fit, which CV version to send, what's missing, and, on request, 2-3 "why me" points pulled from your own CV with retrieval (RAG), so nothing is made up.

Everything personal (target roles, countries, languages, CVs, thresholds, schedule) lives in one YAML file. No code changes are needed to run it for your own search.

## How it works

```mermaid
flowchart LR
    subgraph S["1 Sources"]
        direction TB
        A1["Arbeitnow API"]
        A2["Local boards<br/>via Apify"]
    end
    subgraph F["2 Filter"]
        direction TB
        B1["Keyword relevance"] --> B2["Title filters"] --> B3["LLM screen"]
    end
    subgraph P["3 Prepare"]
        direction TB
        C1["Dedupe"] --> C2["Embed locally"] --> C3["Tiering"]
    end
    subgraph A["4 Score with RAG"]
        direction TB
        D1[("CV chunks<br/>pgvector")] --> D2["Retrieve evidence"] --> D3["Claude scores<br/>+ why me"]
    end
    subgraph D["5 Deliver"]
        direction TB
        E1["Telegram digest"] --> E2["Buttons"] --> E3[("actions")]
    end
    S --> F --> P --> A --> D
```

1. **Collect** jobs from the Arbeitnow API and, optionally, local job boards through Apify scrapers. Full job descriptions are fetched only for promising listings.
2. **Filter** cheaply first: keyword relevance, title rules (drops pure software engineering, DevOps, internships), and an LLM screen for borderline listings.
3. **Prepare**: exact and semantic deduplication catch reposts, local embeddings measure CV similarity, and each job is tiered (your field, your priority industry, other).
4. **Score** with Claude, up to a daily cap. Each job gets a 0-100 fit score, a verdict, a recommended CV and gaps, plus "why me" points grounded in CV evidence retrieved from pgvector.
5. **Deliver** a ranked Telegram digest with buttons. Your taps are stored, so `/stats` and `/later` work and the data is ready for tuning.

More diagrams (DAG, RAG sequence, tiering logic, data model) are in **[docs/architecture.md](docs/architecture.md)**.

## What an alert looks like

```text
🎯 Job Radar: 3 apply · 5 maybe · 4 in Germany

1/8 🇩🇪 82 · APPLY · CV ENG
Analytics Engineer
Example GmbH · Berlin · 2d
✅ dbt modelling
✅ Airflow orchestration
✅ SQL warehousing
❌ No Snowflake experience
Open job
[✅ Applied] [⏳ Later] [❌ No]
[📝 Why me]
```

Tapping **Why me** replies with reusable points, for example: *"Built dbt models for orders and marketing spend used by 40 analysts, matching the modelling focus of this role."*

## Features

- **One config file** for roles, countries, languages, CV variants, filters, limits and schedule
- **RAG "why me" points** that may only use facts from your CV
- **CV recommendation** per job when you keep more than one CV
- **Cost controls**: rules and local embeddings run before any LLM call, plus a daily scoring cap
- **Deduplication** across sources and reposts
- **Language and location rules**: drop jobs that need a language you don't speak, rank countries by priority
- **Prompt versioning**: scores are stored per prompt version, so changes can be compared
- **Full audit trail** in Postgres: raw extracts, scores, alerts, actions and per-step run logs
- **Telegram bot** with buttons, undo, `/stats` and `/later`
- **Tests and CI** on every push

## Tech stack

| Layer | Tool |
|---|---|
| Orchestration | Apache Airflow 2.10 (Docker) |
| Storage and vectors | PostgreSQL 16 + pgvector |
| Embeddings | fastembed, `BAAI/bge-small-en-v1.5` (runs locally on CPU) |
| LLM | Anthropic Claude (Haiku by default) |
| Scraping | Arbeitnow public API, Apify actors |
| Delivery | Telegram Bot API |

## Quick start

**You need:** [Docker Desktop](https://www.docker.com/products/docker-desktop/), an [Anthropic API key](https://console.anthropic.com/), and a Telegram bot token from [@BotFather](https://t.me/BotFather). An [Apify](https://apify.com/) token is only needed for local job boards.

1. **Clone and copy the templates**
   ```bash
   git clone https://github.com/lalit1808/job-radar.git
   cd job-radar
   cp .env.example .env
   cp config/config.example.yaml config/config.yaml
   cp config/example_profile.txt config/candidate_profile.txt
   ```
   On Windows PowerShell, use `copy` instead of `cp`.

2. **Fill in your details**
   - `.env`: your API keys and an Airflow admin password
   - `config/candidate_profile.txt`: your real experience (format below)
   - `config/config.yaml`: target roles, countries, languages, CVs ([reference](docs/configuration.md))

3. **Start it**
   ```bash
   docker compose up -d --build
   ```
   The first build takes about 5-10 minutes.

4. **Connect Telegram**: send "hi" to your bot, then run:
   ```bash
   docker compose exec airflow-scheduler python /opt/airflow/src/send_alerts.py
   ```
   Copy the printed `TELEGRAM_CHAT_ID` into `.env`, then run `docker compose up -d`.

5. **Check the setup**
   ```bash
   docker compose exec airflow-scheduler python /opt/airflow/src/check_setup.py
   ```

6. **Run it**: open http://localhost:8081, log in, switch on `job_radar_daily`, and press ▶ to run it now. After that it runs every day at your `schedule.run_time`.

## Your CV profile

`config/candidate_profile.txt` is plain text. Use UPPERCASE section headers and `- ` bullets:

```text
SUMMARY
Analytics engineer building SQL models and dashboards.

EXPERIENCE
Analytics Engineer | Example Shop | 2023 - present
- Built dbt models for orders and marketing spend used by 40 analysts
- Moved daily reporting to Airflow-scheduled SQL pipelines
```

Each bullet becomes one retrievable piece of evidence, so write bullets as standalone facts. The index rebuilds automatically when the file changes. See [config/example_profile.txt](config/example_profile.txt) for a full example.

## Project structure

```text
job-radar/
├── config/            config.example.yaml, example_profile.txt (your copies are git-ignored)
├── dags/              Airflow DAG
├── db/                Database init script
├── docs/              Architecture, configuration, sources, troubleshooting
├── src/
│   ├── settings.py            Loads config.yaml
│   ├── extract_jobs.py        Arbeitnow API
│   ├── extract_jobs_malta.py  Apify job boards (two-stage scrape + LLM screen)
│   ├── load_jobs.py           raw_jobs -> jobs with exact dedupe
│   ├── embed_jobs.py          Embeddings, semantic dedupe, tiers
│   ├── build_profile_index.py CV -> pgvector chunks
│   ├── score_jobs.py          Claude scoring with RAG
│   ├── send_alerts.py         Telegram digest
│   ├── bot_listener.py        Buttons and commands
│   └── check_setup.py         Setup diagnostics
├── tests/
└── docker-compose.yml
```

## Costs

- Embeddings run locally, so they cost nothing.
- LLM cost scales with `scoring.daily_cap` (default 60 jobs/day) using a small model. See [Anthropic pricing](https://www.anthropic.com/pricing).
- Arbeitnow is free. Apify costs depend on your plan and how many boards you enable.

## Documentation

- [Architecture and diagrams](docs/architecture.md)
- [Configuration reference](docs/configuration.md)
- [Adding a job source](docs/adding-a-source.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Contributing](CONTRIBUTING.md)

## Roadmap

- Company career-page feeds for target employers
- More job sources (e.g. Jooble)
- Dashboard on top of the SQL views
- Use Applied / No feedback to tune thresholds and evaluate scoring quality

## License

[MIT](LICENSE)
