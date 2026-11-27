# Job Radar

An AI job-search pipeline that finds new jobs every morning, scores each one against your CV with an LLM, and sends the best matches to Telegram with buttons to track what you did.

Everything personal (target roles, countries, languages, CVs, thresholds, schedule) lives in one file: `config/config.yaml`. No code changes needed to use it for your own search.

## What it does

```mermaid
flowchart LR
    A[Arbeitnow API] --> R[(raw_jobs)]
    B[Local job boards via Apify] --> R
    R --> L[Load + exact dedupe]
    L --> E[Embed jobs + semantic dedupe + tiering]
    P[Your CV profile] --> I[CV index in pgvector]
    I --> E
    E --> S[LLM scoring with RAG evidence]
    I --> S
    S --> T[Telegram alerts]
    T --> U[Buttons: Applied / Later / No / Why me]
    U --> D[(actions)]
```

- **Extract**: pulls jobs from the Arbeitnow API and (optionally) local job boards through Apify scrapers, with a cheap listing pass first and full details only for promising roles.
- **Filter**: keyword relevance, title filters (drops pure software engineering, DevOps etc.), and an LLM screen for borderline listings.
- **Dedupe**: exact key match on title + company, then embedding similarity combined with title overlap to catch reposts.
- **Tier**: jobs in your field, jobs in your priority industry, everything else.
- **Score**: Claude rates each job 0-100, picks which of your CVs to send, and writes 2-3 "why me" points using only evidence retrieved from your CV (RAG).
- **Alert**: a daily Telegram digest, ordered by verdict and country priority, with blocked-language and per-country limits.
- **Track**: Telegram buttons write to Postgres, so you get `/stats` and `/later` lists for free.

Stack: Airflow, Postgres + pgvector, fastembed (`bge-small-en-v1.5`), Anthropic Claude, Telegram Bot API, Docker.

## Quick start

1. Clone and copy the templates:
   ```bash
   cp .env.example .env
   cp config/config.example.yaml config/config.yaml
   cp config/example_profile.txt config/candidate_profile.txt
   ```
2. Fill in `.env`: Anthropic API key, Telegram bot token (from @BotFather), Apify token if you use local boards.
3. Edit `config/candidate_profile.txt` with your real experience, and `config/config.yaml` with your targets.
4. Start it:
   ```bash
   docker compose up -d --build
   ```
5. Send "hi" to your bot, then run alerts once to get your chat ID:
   ```bash
   docker compose exec airflow-scheduler bash -c "cd /opt/airflow/src && python send_alerts.py"
   ```
   Put the printed `TELEGRAM_CHAT_ID` in `.env` and run `docker compose up -d` again.
6. Open Airflow at http://localhost:8081 and turn on `job_radar_daily`.

## Configuration

All keys are in `config/config.example.yaml`. The main ones:

| Section | What it controls |
|---|---|
| `candidate` | Roles you want and don't want, domain notes, seniority, work authorisation, your CV variants and how to choose between them |
| `locations` | Countries in priority order (with keywords and flags), blocked languages, which sources count as your top country |
| `industry_priority` | Industry that gets its own tier (e.g. iGaming, e-commerce) |
| `title_filters` | Title words that drop a job, words that rescue it, and level words (intern, trainee) |
| `extract` | Keyword lists, Arbeitnow pages, local board settings |
| `dedupe` | Similarity and title-overlap thresholds |
| `scoring` | Model, prompt version, daily cap, max job age, number of CV evidence chunks |
| `alerts` | Minimum scores, per-country limits |
| `schedule` | Daily run time and timezone |

Change `scoring.prompt_version` whenever you change scoring wording, so scores stay comparable.

### Your CV profile

`candidate_profile.txt` is plain text. Use UPPERCASE section headers (`SUMMARY`, `SKILLS`, `EXPERIENCE`, `PROJECTS`) and `- ` bullets. Each bullet becomes one retrievable chunk, so write bullets as standalone facts. The index rebuilds automatically when the file changes.

### Local job boards

`src/extract_jobs_malta.py` ships with three Malta boards (KeepMePosted, Konnekt, JobHound) via Apify actors. To use other boards, add an entry to `SOURCES` in that file with the actor ID and input format, then list it under `extract.local_boards.sources`. Set `extract.local_boards.enabled: false` to use Arbeitnow only.

## Data model

| Table / view | Purpose |
|---|---|
| `raw_jobs` | Every extracted job before loading |
| `raw_malta_listings` | Every local-board listing with relevance, similarity, tier and LLM screen result |
| `jobs` | Clean, deduplicated jobs with embedding, tier and country priority |
| `profile_chunks` | Your CV chunks with embeddings |
| `scores` | LLM output per job and prompt version |
| `alerts` / `actions` | What was sent and what you did with it |
| `runs` | Row counts and errors per pipeline step |
| `v_job_scores` | Latest score per job, ready for dashboards |

## Costs

Scoring uses Claude Haiku and is capped by `scoring.daily_cap`. Embeddings run locally. Apify usage depends on how many boards and queries you enable; check your Apify plan.

## Running tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## License

MIT
