import os
import sys
import pandas as pd
from sqlalchemy import text
from db import get_engine, ensure_schema, short_id, country_priority, dedupe_key, log_run

INPUT_FILES = ["jobs_extract_malta.csv", "jobs_extract.csv"]

UPSERT_SQL = text("""
INSERT INTO jobs (job_id, short_id, source, title, company, location, country_priority, url, tags,
                  posted_at, description, relevance, dedupe_key, screened)
VALUES (:job_id, :short_id, :source, :title, :company, :location, :country_priority, :url, :tags,
        :posted_at, :description, :relevance, :dedupe_key, :screened)
ON CONFLICT (job_id) DO UPDATE SET
    last_seen_at = NOW(),
    title = EXCLUDED.title,
    company = EXCLUDED.company,
    location = EXCLUDED.location,
    url = EXCLUDED.url,
    relevance = EXCLUDED.relevance,
    screened = COALESCE(EXCLUDED.screened, jobs.screened),
    description = COALESCE(NULLIF(EXCLUDED.description, ''), jobs.description)
""")


def clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    return value


UNLOADED_SQL = text("""
SELECT id, source, job_id, title, company, location, tags, url, created_at, description, relevance, screened
FROM raw_jobs
WHERE loaded_at IS NULL
ORDER BY id
""")


def read_raw():
    with get_engine().connect() as conn:
        df = pd.read_sql(UNLOADED_SQL, conn)
    df["source"] = df["source"].fillna("arbeitnow")
    return df


def read_extracts():
    frames = []
    for path in INPUT_FILES:
        if os.path.exists(path):
            df = pd.read_csv(path)
            if "source" not in df.columns:
                df["source"] = "arbeitnow"
            df["source"] = df["source"].fillna("arbeitnow")
            frames.append(df)
        else:
            print(f"Skipping missing file: {path}")
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def main():
    ensure_schema()
    from_csv = "--from-csv" in sys.argv
    df = read_extracts() if from_csv else read_raw()
    raw_ids = [] if from_csv else df["id"].tolist()
    if df.empty:
        print("No extracted jobs to load.")
        log_run("load", 0, 0, notes="no input")
        return

    df = df.sort_values("id" if "id" in df.columns else "job_id").drop_duplicates(subset="job_id", keep="last")
    df["posted_at"] = pd.to_datetime(df["created_at"], errors="coerce", utc=True, format="mixed").dt.date

    engine = get_engine()
    with engine.connect() as conn:
        existing = conn.execute(text("SELECT job_id, dedupe_key FROM jobs")).fetchall()
    existing_ids = {r[0] for r in existing}
    existing_keys = {r[1]: r[0] for r in existing if r[1]}

    new_rows, updated, skipped_dupes = [], 0, 0
    batch_keys = {}
    for _, r in df.iterrows():
        key = dedupe_key(r["title"], r["company"])
        owner = existing_keys.get(key) or batch_keys.get(key)
        if owner and owner != r["job_id"] and r["job_id"] not in existing_ids:
            skipped_dupes += 1
            continue
        batch_keys.setdefault(key, r["job_id"])
        if r["job_id"] in existing_ids:
            updated += 1
        new_rows.append({
            "job_id": r["job_id"],
            "short_id": short_id(r["job_id"]),
            "source": r["source"],
            "title": clean(r["title"]),
            "company": clean(r["company"]),
            "location": clean(r["location"]),
            "country_priority": country_priority(r["source"], r["location"]),
            "url": clean(r["url"]),
            "tags": clean(r.get("tags")),
            "posted_at": clean(r["posted_at"]),
            "description": clean(r.get("description")) or "",
            "relevance": int(r["relevance"]) if pd.notna(r.get("relevance")) else None,
            "dedupe_key": key,
            "screened": bool(r["screened"]) if "screened" in r and pd.notna(r["screened"]) else None,
        })

    with engine.begin() as conn:
        for row in new_rows:
            conn.execute(UPSERT_SQL, row)

    if raw_ids:
        with engine.begin() as conn:
            conn.execute(text("UPDATE raw_jobs SET loaded_at = NOW() WHERE id = ANY(:ids)"), {"ids": raw_ids})

    inserted = len(new_rows) - updated
    print(f"Read {len(df)} | new {inserted} | already known {updated} | cross-source duplicates skipped {skipped_dupes}")
    log_run("load", len(df), inserted, notes=f"updated={updated}, dupes_skipped={skipped_dupes}")


if __name__ == "__main__":
    main()
