# Architecture

Job Radar is a daily batch pipeline orchestrated by Airflow. Every step reads from and writes to Postgres, so each run is traceable and any step can be re-run on its own.

## 1. End-to-end flow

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

## 2. Airflow DAG

One DAG, `job_radar_daily`, runs at the time set in `schedule.run_time`.

```mermaid
flowchart LR
    P["build_profile_index"] --> L2["extract_local_boards"]
    L1["extract_arbeitnow"] --> LD["load_jobs"]
    L2 --> LD
    LD --> EM["embed_jobs"] --> SC["score_jobs"] --> AL["send_alerts"]
    P --> SC
```

| Task | Script | What it does |
|---|---|---|
| `build_profile_index` | `build_profile_index.py` | Splits your CV into chunks and embeds them. Skips if the profile hasn't changed. |
| `extract_arbeitnow` | `extract_jobs.py` | Pulls jobs from the Arbeitnow API and keeps the relevant ones. |
| `extract_local_boards` | `extract_jobs_malta.py` | Two-stage scrape: cheap listing pass, then full details only for selected jobs. |
| `load_jobs` | `load_jobs.py` | Moves new rows from `raw_jobs` into `jobs` with exact dedupe. Runs even if one extract fails. |
| `embed_jobs` | `embed_jobs.py` | Embeds new jobs in batches, flags reposts, assigns tiers. |
| `score_jobs` | `score_jobs.py` | Scores up to `daily_cap` jobs with Claude, in parallel, with retries. |
| `send_alerts` | `send_alerts.py` | Filters, ranks and sends the Telegram digest. |

A separate always-on container, `bot-listener`, handles button taps and the `/stats` and `/later` commands.

## 3. Scoring a job (RAG)

```mermaid
sequenceDiagram
    participant S as score_jobs.py
    participant DB as Postgres + pgvector
    participant C as Claude
    S->>DB: Pending jobs (not scored, not duplicate, recent)
    S->>S: Drop excluded titles, apply daily cap
    loop each job (5 in parallel)
        S->>DB: Nearest CV chunks to the job embedding
        DB-->>S: Top evidence bullets
        S->>C: Profile + preferences + CV options + evidence + job ad
        C-->>S: JSON: fit_score, verdict, CV, gaps, why_me
    end
    S->>DB: Insert into scores (keyed by job and prompt_version)
```

The "why me" points may only use facts from the retrieved evidence or the profile, so they can be reused in an application without invented claims.

## 4. Which jobs reach the AI

```mermaid
flowchart TD
    J["New job"] --> X{"Excluded title<br/>or level?"}
    X -- yes --> DROP["Dropped"]
    X -- no --> R{"Keyword relevance high<br/>or CV similarity high?"}
    R -- yes --> T1["Tier 1: your field"]
    R -- no --> I{"Priority industry<br/>keywords?"}
    I -- yes --> T2["Tier 2: priority industry"]
    I -- no --> T3["Tier 3: other"]
    T3 --> L{"LLM screen<br/>says keep?"}
    L -- no --> DROP
    L -- yes --> Q
    T1 --> Q["Scoring queue<br/>ordered by country, tier, similarity"]
    T2 --> Q
    Q --> CAP{"Within daily cap?"}
    CAP -- yes --> SCORE["Scored by Claude"]
    CAP -- no --> NEXT["Waits for the next run"]
```

## 5. Data model

```mermaid
erDiagram
    raw_jobs ||--o| jobs : "loaded into"
    jobs ||--o{ scores : "scored as"
    jobs ||--o| alerts : "sent as"
    jobs ||--o{ actions : "acted on"
    jobs |o--o| jobs : "duplicate_of"

    raw_jobs {
        int id PK
        text source
        text job_id
        text title
        int relevance
        timestamptz loaded_at
    }
    jobs {
        text job_id PK
        text short_id
        text title
        text company
        int country_priority
        int job_tier
        real cv_similarity
        vector embedding
        text duplicate_of FK
    }
    scores {
        text job_id FK
        text prompt_version
        int fit_score
        text verdict
        text recommended_cv
        text why_me
    }
    alerts {
        text job_id FK
        timestamptz sent_at
    }
    actions {
        int id PK
        text job_id FK
        text action
        timestamptz acted_at
    }
    profile_chunks {
        int id PK
        text section
        text chunk
        vector embedding
    }
    runs {
        int run_id PK
        text step
        int jobs_in
        int jobs_out
        int errors
    }
```

`raw_malta_listings` (every local-board listing with its relevance, similarity, tier and LLM decision) and `bot_state` (bot offset, profile hash) are support tables. The view `v_job_scores` gives the latest score per job.

## Design choices

- **Postgres instead of CSV files.** Every step is idempotent and auditable; `runs` logs row counts and errors.
- **Local embeddings.** fastembed runs on CPU, so deduplication and retrieval cost nothing per job.
- **Cheap before expensive.** Keyword rules and embeddings filter first; the LLM sees only jobs that passed them, and only up to a daily cap.
- **Prompt versioning.** Scores are keyed by `prompt_version`, so prompt changes can be compared instead of overwriting history.
- **Human in the loop.** Button taps are stored as data, ready for measuring precision and tuning thresholds.
