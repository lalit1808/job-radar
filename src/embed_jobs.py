import re
import sys
import pandas as pd
from sqlalchemy import text
from db import get_engine, ensure_schema, log_run
from embeddings import embed, to_pg
from tiers import load_profile_matrix, cv_similarity, job_tier, TIER_NAMES
import settings

SIMILARITY_THRESHOLD = settings.get("dedupe.similarity", 0.93)
TITLE_OVERLAP_THRESHOLD = settings.get("dedupe.title_overlap", 0.75)
MAX_DESC_CHARS = 1500
BATCH_SIZE = 25

NEW_JOBS_SQL = text("""
SELECT job_id, title, company, description
FROM jobs
WHERE embedding IS NULL
ORDER BY first_seen_at, job_id
""")

NEAREST_SQL = text("""
SELECT job_id, title, company, 1 - (embedding <=> CAST(:v AS vector)) AS similarity
FROM jobs
WHERE embedding IS NOT NULL AND duplicate_of IS NULL AND job_id <> :j
ORDER BY embedding <=> CAST(:v AS vector)
LIMIT 1
""")


def clean(text_value, limit=MAX_DESC_CHARS):
    t = re.sub(r"<[^>]+>", " ", str(text_value or ""))
    t = re.sub(r"&nbsp;|&amp;", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:limit]


def company_tokens(company):
    words = re.findall(r"[a-z0-9]+", str(company or "").lower())
    stop = {"plc", "ltd", "limited", "gmbh", "bv", "b", "v", "inc", "llc", "group", "the", "recruiter"}
    return {w for w in words if w not in stop and len(w) > 2}


def same_company(a, b):
    ta, tb = company_tokens(a), company_tokens(b)
    return bool(ta and tb and ta & tb)


TITLE_STOP = {"m", "w", "d", "f", "x", "all", "genders", "gn", "the", "and", "of", "for", "at", "a", "an",
              "remote", "hybrid", "full", "time", "contract"}


def title_tokens(title, company=None):
    core = re.split(r"\s[-–|]\s|\(", str(title or "").lower())[0]
    words = re.findall(r"[a-z0-9]+", core)
    company_flat = re.sub(r"[^a-z0-9]", "", str(company or "").lower())
    return {w for w in words if w not in TITLE_STOP and len(w) > 1 and not (len(w) > 2 and w in company_flat)}


def title_overlap(a, b, company_a=None, company_b=None):
    ta, tb = title_tokens(a, company_a), title_tokens(b, company_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def is_duplicate(r, nearest):
    if not nearest or nearest.similarity < SIMILARITY_THRESHOLD:
        return False
    if not same_company(r["company"], nearest.company):
        return False
    return title_overlap(r["title"], nearest.title, r["company"], nearest.company) >= TITLE_OVERLAP_THRESHOLD


def job_text(r):
    return f"{r['title']} at {r['company']}. {clean(r['description'])}"


def recheck_duplicates():
    ensure_schema()
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET duplicate_of = NULL"))
    with engine.connect() as conn:
        jobs = pd.read_sql(text(
            "SELECT job_id, title, company, embedding::text AS v FROM jobs "
            "WHERE embedding IS NOT NULL ORDER BY first_seen_at, job_id"), conn)
    print(f"Rechecking duplicates for {len(jobs)} jobs (no re-embedding)...", flush=True)
    duplicates = 0
    with engine.begin() as conn:
        for _, r in jobs.iterrows():
            nearest = conn.execute(NEAREST_SQL, {"v": r["v"], "j": r["job_id"]}).fetchone()
            if is_duplicate(r, nearest):
                duplicates += 1
                conn.execute(text("UPDATE jobs SET duplicate_of = :d WHERE job_id = :j"),
                             {"d": nearest.job_id, "j": r["job_id"]})
                print(f"  duplicate: {r['title']} | {r['company']}  ->  {nearest.title} ({nearest.similarity:.3f})", flush=True)
    print(f"Rechecked {len(jobs)} | duplicates now {duplicates}")
    log_run("embed_recheck", len(jobs), duplicates)


def update_tiers():
    engine = get_engine()
    with engine.connect() as conn:
        profile = load_profile_matrix(conn)
        jobs = pd.read_sql(text(
            "SELECT job_id, title, company, tags, description, relevance, embedding::text AS v "
            "FROM jobs WHERE embedding IS NOT NULL AND (cv_similarity IS NULL OR job_tier IS NULL)"), conn)
    if profile is None or jobs.empty:
        print("Tiers: nothing to update." if profile is not None else "Tiers: no CV index yet, skipped.")
        return
    counts = {1: 0, 2: 0, 3: 0}
    with engine.begin() as conn:
        for _, r in jobs.iterrows():
            sim = cv_similarity(r["v"], profile)
            rel = None if pd.isna(r["relevance"]) else int(r["relevance"])
            tier = job_tier(rel, sim, r["title"], r["company"], r["tags"], r["description"])
            counts[tier] += 1
            conn.execute(text("UPDATE jobs SET cv_similarity = :s, job_tier = :t WHERE job_id = :j"),
                         {"s": sim, "t": tier, "j": r["job_id"]})
    print("Tiers updated for", len(jobs), "jobs:", ", ".join(f"{TIER_NAMES[t]} {n}" for t, n in counts.items()))


def main():
    ensure_schema()
    engine = get_engine()
    with engine.connect() as conn:
        jobs = pd.read_sql(NEW_JOBS_SQL, conn)
    if jobs.empty:
        print("No new jobs to embed.")
        update_tiers()
        log_run("embed", 0, 0)
        return

    print(f"Embedding {len(jobs)} jobs in batches of {BATCH_SIZE}...", flush=True)
    duplicates = 0
    for start in range(0, len(jobs), BATCH_SIZE):
        batch = jobs.iloc[start:start + BATCH_SIZE]
        vectors = embed([job_text(r) for _, r in batch.iterrows()])
        with engine.begin() as conn:
            for (_, r), vec in zip(batch.iterrows(), vectors):
                v = to_pg(vec)
                nearest = conn.execute(NEAREST_SQL, {"v": v, "j": r["job_id"]}).fetchone()
                duplicate_of = None
                if is_duplicate(r, nearest):
                    duplicate_of = nearest.job_id
                    duplicates += 1
                    print(f"  duplicate: {r['title']} | {r['company']}  ->  {nearest.job_id} ({nearest.similarity:.3f})", flush=True)
                conn.execute(
                    text("UPDATE jobs SET embedding = CAST(:v AS vector), duplicate_of = :d WHERE job_id = :j"),
                    {"v": v, "d": duplicate_of, "j": r["job_id"]},
                )
        print(f"  {min(start + BATCH_SIZE, len(jobs))}/{len(jobs)} embedded", flush=True)

    print(f"Embedded {len(jobs)} | semantic duplicates flagged {duplicates}")
    update_tiers()
    log_run("embed", len(jobs), len(jobs), notes=f"duplicates={duplicates}")


if __name__ == "__main__":
    if "--recheck" in sys.argv:
        recheck_duplicates()
    else:
        main()
