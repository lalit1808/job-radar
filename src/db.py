import os
import re
import hashlib
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
import settings

load_dotenv()

LOCAL_DB_URL = "postgresql+psycopg2://airflow:airflow@localhost:5433/jobradar"

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(os.getenv("JOBRADAR_DB_URL", LOCAL_DB_URL), pool_pre_ping=True)
    return _engine


def short_id(job_id):
    return hashlib.md5(str(job_id).encode()).hexdigest()[:12]


def country_priority(source, location):
    return settings.country_priority(source, location)


def dedupe_key(title, company):
    t = str(title or "").lower()
    t = re.split(r"\s[-–|]\s|\(", t)[0]
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    c = re.sub(r"[^a-z0-9 ]", " ", str(company or "").lower())
    c = re.sub(r"\b(plc|ltd|limited|gmbh|b v|bv|inc|llc|group)\b", " ", c)
    c = re.sub(r"\s+", " ", c).strip()
    return f"{t}|{c}"


EMBEDDING_DIM = 384


def ensure_schema():
    with get_engine().begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS relevance INT"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS dedupe_key TEXT"))
        conn.execute(text(f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS embedding vector({EMBEDDING_DIM})"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS duplicate_of TEXT"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cv_similarity REAL"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS job_tier INT"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs (dedupe_key)"))
        conn.execute(text("ALTER TABLE scores ADD COLUMN IF NOT EXISTS why_me TEXT"))
        conn.execute(text("CREATE TABLE IF NOT EXISTS bot_state (key TEXT PRIMARY KEY, value TEXT)"))
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS raw_jobs (id SERIAL PRIMARY KEY, extracted_at TIMESTAMPTZ DEFAULT NOW(), "
            "source TEXT, job_id TEXT, title TEXT, company TEXT, location TEXT, remote TEXT, tags TEXT, job_types TEXT, "
            "url TEXT, created_at TEXT, description TEXT, relevance INT, loaded_at TIMESTAMPTZ, screened BOOLEAN)"
        ))
        conn.execute(text("ALTER TABLE raw_jobs ADD COLUMN IF NOT EXISTS screened BOOLEAN"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS screened BOOLEAN"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_raw_jobs_unloaded ON raw_jobs (loaded_at) WHERE loaded_at IS NULL"))
        conn.execute(text("ALTER TABLE IF EXISTS raw_malta_listings ADD COLUMN IF NOT EXISTS llm_keep BOOLEAN"))
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS raw_malta_listings (id SERIAL PRIMARY KEY, extracted_at TIMESTAMPTZ DEFAULT NOW(), "
            "source TEXT, title TEXT, company TEXT, category TEXT, relevance INT, similarity REAL, tier INT, "
            "selected BOOLEAN, url TEXT, llm_keep BOOLEAN)"
        ))
        conn.execute(text("""
            CREATE OR REPLACE VIEW v_job_scores AS
            SELECT DISTINCT ON (j.job_id)
                   j.job_id, j.source, j.title, j.company, j.location, j.country_priority, j.job_tier,
                   j.cv_similarity, j.posted_at, j.url, s.prompt_version, s.scored_at, s.fit_score, s.verdict,
                   s.recommended_cv, s.matched_skills, s.gaps, s.why_me, s.language_required, s.reason
            FROM jobs j JOIN scores s ON s.job_id = j.job_id
            ORDER BY j.job_id, s.scored_at DESC
        """))
        conn.execute(text(
            f"CREATE TABLE IF NOT EXISTS profile_chunks (id SERIAL PRIMARY KEY, section TEXT, chunk TEXT NOT NULL, "
            f"embedding vector({EMBEDDING_DIM}))"
        ))


RAW_JOB_COLUMNS = ["source", "job_id", "title", "company", "location", "remote", "tags", "job_types",
                   "url", "created_at", "description", "relevance", "screened"]


def write_raw_jobs(df, default_source):
    ensure_schema()
    out = df.copy()
    if "source" not in out.columns:
        out["source"] = default_source
    out["source"] = out["source"].fillna(default_source)
    for col in RAW_JOB_COLUMNS:
        if col not in out.columns:
            out[col] = None
    out = out[RAW_JOB_COLUMNS]
    for col in ["remote", "tags", "job_types", "created_at"]:
        out[col] = out[col].apply(lambda v: None if v is None or (isinstance(v, float) and v != v) else str(v))
    out["relevance"] = out["relevance"].apply(lambda v: None if v is None or v != v else int(v))
    out["screened"] = out["screened"].apply(lambda v: None if v is None or v != v else bool(v))
    out.to_sql("raw_jobs", get_engine(), if_exists="append", index=False, method="multi", chunksize=200)
    return len(out)


def write_raw_listings(rows):
    if not rows:
        return 0
    import pandas as pd
    ensure_schema()
    pd.DataFrame(rows).to_sql("raw_malta_listings", get_engine(), if_exists="append", index=False,
                              method="multi", chunksize=200)
    return len(rows)


def log_run(step, jobs_in, jobs_out, errors=0, notes=None):
    with get_engine().begin() as conn:
        conn.execute(
            text("INSERT INTO runs (step, jobs_in, jobs_out, errors, notes, finished_at) "
                 "VALUES (:step, :jobs_in, :jobs_out, :errors, :notes, NOW())"),
            {"step": step, "jobs_in": int(jobs_in), "jobs_out": int(jobs_out), "errors": int(errors), "notes": notes},
        )
