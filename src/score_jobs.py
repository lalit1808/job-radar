import os
import re
import json
import time
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import text
from anthropic import Anthropic
from db import get_engine, ensure_schema, log_run
from tiers import is_excluded_title
import settings

MODEL = settings.get("scoring.model", "claude-haiku-5-5")
PROMPT_VERSION = settings.get("scoring.prompt_version", "v5-config")
EVIDENCE_CHUNKS = settings.get("scoring.evidence_chunks", 6)

EVIDENCE_SQL = text("""
SELECT p.chunk
FROM profile_chunks p
JOIN jobs j ON j.job_id = :j
WHERE j.embedding IS NOT NULL AND p.embedding IS NOT NULL
ORDER BY p.embedding <=> j.embedding
LIMIT :k
""")
MAX_JOBS = int(os.getenv("MAX_JOBS_TO_SCORE") or settings.get("scoring.daily_cap", 60))
MAX_JOB_AGE_DAYS = settings.get("scoring.max_job_age_days", 30)
MAX_DESC_CHARS = 4000
MAX_RETRIES = 3
MAX_OUTPUT_TOKENS = 4000
MAX_WORKERS = 5

CONSTRAINTS = settings.constraints_text()
CV_OPTIONS = settings.cv_options_text()
CV_CODES = settings.cv_codes()

SYSTEM_PROMPT = """You are a job-matching assistant. Decide whether the candidate could realistically do this job using their skills, experience, business knowledge and problem-solving ability, even if the job is not identical to their past work. Return ONLY a valid JSON object, no markdown, no other text.

JSON schema:
{
  "fit_score": integer 0-100,
  "verdict": "apply" | "maybe" | "skip",
  "role_family": short string,
  "transferable_fit": one short sentence on which of the candidate's skills would be used in this role,
  "location_fit": "good" | "ok" | "poor",
  "language_required": string or null,
  "visa_signal": "sponsorship_mentioned" | "not_mentioned" | "eu_only",
  "matched_skills": list of up to 5 short strings (max 5 words each), strongest first,
  "gaps": list of up to 4 short strings (max 6 words each), most important first,
  "reason": one short sentence,
  "recommended_cv": one of CV_CODES_PLACEHOLDER,
  "cv_reason": one short sentence on why this CV fits the JD better,
  "why_me": list of 2-3 short points (max 20 words each) on why the candidate fits THIS job, using ONLY facts from the retrieved CV evidence or profile
}

Why-me rules: give at most 3 points. Every point must be backed by the retrieved evidence or profile. Never invent tools, numbers, titles or achievements. If a point comes from a personal project rather than a job, say "in a personal project". Do not stretch relevance: only link experience to the job when the connection is direct. Do not name former employers' brands, partners or deal terms. Write them so the candidate can reuse them in an application.

CV choice: pick the CV whose emphasis best matches what the JD actually asks for (CV_RULE_PLACEHOLDER).

Scoring rules: score on whether the candidate can do the work described in the JD with their transferable skills, not on exact title or tool match. Roles that use analytical, data, technical or business problem-solving skills should score well even if the domain is new. Roles with no analytical or technical component (e.g. pure sales, HR admin, IT helpdesk, social media, nursing) should score low. A role outside the candidate's location scope or requiring a blocked mandatory language cannot score above 40. Be honest, do not inflate."""
SYSTEM_PROMPT = (SYSTEM_PROMPT
                 .replace("CV_CODES_PLACEHOLDER", " | ".join(f'"{c}"' for c in CV_CODES) or '"default"')
                 .replace("CV_RULE_PLACEHOLDER", settings.get("candidate.cv_choice_rule", "best overall match")))


PENDING_SQL = text("""
SELECT j.job_id, j.title, j.company, j.location, j.tags, j.description, j.country_priority, j.relevance
FROM jobs j
WHERE NOT EXISTS (SELECT 1 FROM scores s WHERE s.job_id = j.job_id)
  AND NOT EXISTS (SELECT 1 FROM actions a WHERE a.job_id = j.job_id)
  AND j.duplicate_of IS NULL
  AND NOT (j.country_priority = :top AND j.job_tier = 3 AND NOT COALESCE(j.screened, FALSE))
  AND (j.posted_at IS NULL OR j.posted_at >= CURRENT_DATE - :max_age)
ORDER BY j.country_priority, j.job_tier NULLS LAST, j.cv_similarity DESC NULLS LAST, j.relevance DESC NULLS LAST, j.posted_at DESC NULLS LAST
LIMIT :fetch
""")

INSERT_SQL = text("""
INSERT INTO scores (job_id, prompt_version, model, fit_score, verdict, recommended_cv, cv_reason, role_family,
                    transferable_fit, location_fit, language_required, visa_signal, matched_skills, gaps, reason, why_me)
VALUES (:job_id, :prompt_version, :model, :fit_score, :verdict, :recommended_cv, :cv_reason, :role_family,
        :transferable_fit, :location_fit, :language_required, :visa_signal, :matched_skills, :gaps, :reason, :why_me)
ON CONFLICT (job_id, prompt_version) DO NOTHING
""")


def clean_html(text_value):
    t = re.sub(r"<[^>]+>", " ", str(text_value or ""))
    t = re.sub(r"&nbsp;|&amp;", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:MAX_DESC_CHARS]


def parse_json(reply):
    reply = reply.strip().replace("```json", "").replace("```", "")
    start = reply.find("{")
    if start == -1:
        raise ValueError(f"No JSON in reply: {reply[:150]}")
    obj, _ = json.JSONDecoder().raw_decode(reply[start:])
    return obj


def score_job(client, profile, job):
    user_msg = f"""CANDIDATE PROFILE:
{profile}

CANDIDATE CONSTRAINTS:
{CONSTRAINTS}

AVAILABLE CVS:
{CV_OPTIONS}

MOST RELEVANT EVIDENCE FROM THE CANDIDATE'S CV (retrieved for this job):
{job['evidence'] or 'No retrieved evidence available; use the profile.'}

JOB POSTING:
Title: {job['title']}
Company: {job['company']}
Location: {job['location']}
Tags: {job['tags']}
Description: {clean_html(job['description'])}"""

    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            reply = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
            if response.stop_reason == "max_tokens":
                raise ValueError(f"Reply cut off at max_tokens. Partial: {reply[:120]}")
            return parse_json(reply)
        except Exception as e:
            last_error = e
            wait = 10 * attempt
            print(f"   attempt {attempt} failed: {type(e).__name__}: {str(e)[:150]} | retrying in {wait}s")
            time.sleep(wait)
    raise last_error


def safe_score(client, profile, job):
    try:
        return score_job(client, profile, job)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_row(job_id, result):
    return {
        "job_id": job_id,
        "prompt_version": PROMPT_VERSION,
        "model": MODEL,
        "fit_score": to_int(result.get("fit_score")),
        "verdict": result.get("verdict"),
        "recommended_cv": result.get("recommended_cv"),
        "cv_reason": result.get("cv_reason"),
        "role_family": result.get("role_family"),
        "transferable_fit": result.get("transferable_fit"),
        "location_fit": result.get("location_fit"),
        "language_required": result.get("language_required"),
        "visa_signal": result.get("visa_signal"),
        "matched_skills": " | ".join(result.get("matched_skills", []) or []),
        "gaps": " | ".join(result.get("gaps", []) or []),
        "reason": result.get("reason"),
        "why_me": " | ".join(result.get("why_me", []) or []),
    }


def main():
    ensure_schema()
    engine = get_engine()
    with engine.connect() as conn:
        jobs = pd.read_sql(PENDING_SQL, conn, params={"max_age": MAX_JOB_AGE_DAYS, "fetch": MAX_JOBS * 4, "top": settings.top_country()["priority"]})

    if not jobs.empty:
        swe = jobs["title"].apply(is_excluded_title)
        if swe.any():
            print(f"Skipping {int(swe.sum())} pure software-engineering jobs: "
                  + ", ".join(jobs.loc[swe, "title"].head(8).tolist()))
        jobs = jobs[~swe].head(MAX_JOBS).reset_index(drop=True)

    if not jobs.empty:
        with engine.connect() as conn:
            jobs["evidence"] = [
                "\n".join(f"- {r[0]}" for r in conn.execute(EVIDENCE_SQL, {"j": j, "k": EVIDENCE_CHUNKS}).fetchall())
                for j in jobs["job_id"]
            ]
        with_evidence = (jobs["evidence"].str.len() > 0).sum()
        print(f"Retrieved CV evidence for {with_evidence}/{len(jobs)} jobs")

    if jobs.empty:
        print("No new jobs to score.")
        log_run("score", 0, 0, notes=PROMPT_VERSION)
        return

    print(f"Scoring {len(jobs)} new jobs with {MAX_WORKERS} in parallel ({MODEL}, prompt {PROMPT_VERSION})...\n")
    client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"), max_retries=3)
    profile = settings.read_profile()

    rows, errors, done = [], 0, 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(safe_score, client, profile, job): job for _, job in jobs.iterrows()}
        for future in as_completed(futures):
            job = futures[future]
            result = future.result()
            done += 1
            if "error" in result:
                errors += 1
                print(f"{done}/{len(jobs)} ERROR | {job['title']} | {result['error']}")
                continue
            rows.append(to_row(job["job_id"], result))
            print(f"{done}/{len(jobs)} {result.get('fit_score')} | {result.get('verdict')} | CV {result.get('recommended_cv')} | {job['title']} | {job['company']}")

    with engine.begin() as conn:
        for row in rows:
            conn.execute(INSERT_SQL, row)

    if rows:
        out = pd.DataFrame(rows).merge(jobs[["job_id", "title", "company", "location", "country_priority"]], on="job_id")
        print(f"\nScored: {len(rows)} | Errors: {errors} | saved to Postgres (view: v_job_scores)")
        print(out.sort_values("fit_score", ascending=False)[["fit_score", "verdict", "recommended_cv", "title", "company"]].head(10).to_string(index=False))
    log_run("score", len(jobs), len(rows), errors, notes=PROMPT_VERSION)


if __name__ == "__main__":
    main()
