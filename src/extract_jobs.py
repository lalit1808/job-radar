import re
import time
import requests
import pandas as pd
from db import write_raw_jobs
import settings

BASE_URL = "https://www.arbeitnow.com/api/job-board-api"
MAX_PAGES = settings.get("extract.arbeitnow.max_pages", 10)
MIN_RELEVANCE = settings.get("extract.arbeitnow.min_relevance", 3)

STRONG_KEYWORDS = settings.get("extract.strong_keywords", []) or []

SUPPORT_KEYWORDS = settings.get("extract.support_keywords", []) or []

EXCLUDE_KEYWORDS = settings.get("title_filters.exclude_level", []) or []


def fetch_jobs(max_pages=MAX_PAGES):
    jobs = []
    url = BASE_URL
    page = 0
    while url and page < max_pages:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        payload = response.json()
        jobs.extend(payload.get("data", []))
        url = payload.get("links", {}).get("next")
        page += 1
        time.sleep(1)
    return jobs


def keyword_hit(keyword, text, words):
    if " " in keyword:
        return keyword in text
    return keyword in words or (len(keyword) > 4 and keyword in text)


def relevance(job):
    title = job.get("title", "").lower()
    tags = " ".join(job.get("tags", [])).lower()
    title_words = set(re.findall(r"[a-z&\-]+", title))
    tag_words = set(re.findall(r"[a-z&\-]+", tags))
    if any(keyword_hit(k, title, title_words) for k in EXCLUDE_KEYWORDS):
        return 0
    score = 0
    for k in STRONG_KEYWORDS:
        if keyword_hit(k, title, title_words):
            score += 3
        elif keyword_hit(k, tags, tag_words):
            score += 1
    for k in SUPPORT_KEYWORDS:
        if keyword_hit(k, title, title_words):
            score += 1
    return score


def to_dataframe(jobs):
    rows = []
    for j in jobs:
        rows.append({
            "job_id": j.get("slug"),
            "relevance": relevance(j),
            "title": j.get("title"),
            "company": j.get("company_name"),
            "location": j.get("location"),
            "remote": j.get("remote"),
            "tags": ", ".join(j.get("tags", [])),
            "job_types": ", ".join(j.get("job_types", [])),
            "url": j.get("url"),
            "created_at": pd.to_datetime(j.get("created_at"), unit="s", errors="coerce"),
            "description": j.get("description"),
        })
    df = pd.DataFrame(rows).drop_duplicates(subset="job_id")
    return df.sort_values(["relevance", "created_at"], ascending=[False, False])


def main():
    if not settings.get("extract.arbeitnow.enabled", True):
        print("Arbeitnow source disabled in config.")
        return
    all_jobs = fetch_jobs()
    matched = [j for j in all_jobs if relevance(j) >= MIN_RELEVANCE]
    df = to_dataframe(matched)
    saved = write_raw_jobs(df, "arbeitnow")
    print(f"Fetched: {len(all_jobs)} jobs")
    print(f"Candidate roles: {len(df)} | saved to raw_jobs: {saved}")
    print(df[["relevance", "title", "company", "location"]].head(25).to_string(index=False))


if __name__ == "__main__":
    main()
