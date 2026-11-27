import os
import re
import time
import requests
import pandas as pd
import threading
import json
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
from extract_jobs import STRONG_KEYWORDS, SUPPORT_KEYWORDS, EXCLUDE_KEYWORDS, keyword_hit
from db import get_engine, ensure_schema, write_raw_jobs, write_raw_listings
from embeddings import embed
from tiers import load_profile_matrix, cv_similarity, job_tier, TIER_NAMES, is_excluded_title
import settings

load_dotenv()

API = "https://api.apify.com/v2"
LB = "extract.local_boards."
DAYS_OLD = int(os.getenv("MALTA_DAYS_OLD") or settings.get(LB + ("days_old_daily" if settings.is_daily() else "days_old_initial"), 21))
MAX_OTHER_PER_SOURCE = settings.get(LB + "max_other_per_source", 6)
SCREEN_MODEL = settings.get("scoring.model", "claude-haiku-5-5")
MAX_DETAIL_JOBS_PER_SOURCE = settings.get(LB + "max_detail_per_source", 20)
POLL_SECONDS = 15
MAX_WAIT_MINUTES = 40

STRONG_CATEGORIES = ["bi / data", "data", "analytics", "business intelligence"]
SUPPORT_CATEGORIES = [
    "it", "information technology", "software", "technology", "gaming", "igaming", "betting",
    "financial services", "finance", "banking", "insurance", "fintech", "payments", "marketing", "risk",
]

SOURCES = {
    "keepmeposted": {
        "actor": "unfenced-group~keepmeposted-scraper",
        "queries": [""],
        "listing_input": lambda q: {"searchQuery": q, "maxResults": 400, "daysOld": DAYS_OLD,
                                    "fetchDetails": False, "skipReposts": False},
        "detail_input": lambda urls: {"startUrls": [{"url": u} for u in urls], "fetchDetails": True,
                                      "maxResults": len(urls)},
    },
    "konnekt": {
        "actor": "unfenced-group~konnekt-scraper",
        "queries": [""],
        "listing_input": lambda q: {"keyword": q, "maxItems": 400, "daysOld": DAYS_OLD,
                                    "fetchDetails": False, "skipReposts": False},
        "detail_input": lambda urls: {"startUrls": [{"url": u} for u in urls], "fetchDetails": True,
                                      "maxItems": len(urls)},
    },
    "jobhound": {
        "actor": "unfenced-group~jobhound-mt-scraper",
        "queries": ["", "data", "analyst", "igaming", "casino", "betting", "gaming"],
        "listing_input": lambda q: {"searchQuery": q, "maxItems": 100, "daysOld": DAYS_OLD,
                                    "fetchDetails": False, "skipReposts": False},
        "detail_input": lambda urls: {"startUrls": [{"url": u} for u in urls], "fetchDetails": True,
                                      "maxItems": len(urls)},
    },
}


def headers():
    return {"Authorization": f"Bearer {os.getenv('APIFY_TOKEN')}"}


def run_actor(actor, payload, label):
    r = requests.post(f"{API}/acts/{actor}/runs", json=payload, headers=headers(), timeout=60)
    r.raise_for_status()
    run = r.json()["data"]
    run_id, dataset_id = run["id"], run["defaultDatasetId"]
    print(f"[{label}] started")
    start = time.time()
    status = "RUNNING"
    while True:
        time.sleep(POLL_SECONDS)
        s = requests.get(f"{API}/actor-runs/{run_id}", headers=headers(), timeout=60).json()["data"]
        status = s["status"]
        elapsed = int(time.time() - start)
        print(f"[{label}] {status} | {elapsed // 60}m {elapsed % 60}s")
        if status in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
            break
        if elapsed > MAX_WAIT_MINUTES * 60:
            print(f"[{label}] waited {MAX_WAIT_MINUTES} min, collecting what is ready")
            break
    items = requests.get(
        f"{API}/datasets/{dataset_id}/items", params={"clean": "true", "format": "json"},
        headers=headers(), timeout=120,
    ).json()
    print(f"[{label}] collected {len(items)} items ({status})")
    return items


def as_text(value):
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value or "")


def category_of(job):
    return as_text(job.get("category") or job.get("categories"))


def relevance(title, category):
    title = str(title or "").lower()
    category = category.lower()
    title_words = set(re.findall(r"[a-z&\-]+", title))
    cat_words = set(re.findall(r"[a-z&\-/]+", category))
    if any(keyword_hit(k, title, title_words) for k in EXCLUDE_KEYWORDS):
        return 0
    score = 0
    for k in STRONG_KEYWORDS:
        if keyword_hit(k, title, title_words):
            score += 3
    for k in SUPPORT_KEYWORDS:
        if keyword_hit(k, title, title_words):
            score += 1
    if any(c in category for c in STRONG_CATEGORIES):
        score += 3
    elif any(c in cat_words or (len(c) > 3 and c in category) for c in SUPPORT_CATEGORIES):
        score += 1
    return score


def location_of(job):
    place = job.get("city") or job.get("location") or ""
    place = re.sub(r",?\s*\bMT\b", "", str(place)).strip(" ,")
    return f"{place}, Malta" if place and "malta" not in place.lower() else (place or "Malta")


EMBED_LOCK = threading.Lock()
PROFILE = None


def candidate_summary():
    try:
        return settings.read_profile()[:2500]
    except OSError:
        return "Data and analytics professional."


def llm_screen(name, items):
    if not items:
        return set()
    from anthropic import Anthropic
    lines = "\n".join(f"{i}. {it['title']} | {it['category']} | {it['company'] or 'unknown company'}"
                       for i, it in enumerate(items))
    prompt = f"""CANDIDATE:
{candidate_summary()}

JOB LISTINGS (title | category | company) from a Malta job board. These are NOT obvious data/analytics roles.
{lines}

Pick the listings this candidate could realistically do well. The candidate wants: {settings.get('candidate.wanted', '').strip()}
The candidate does NOT want: {settings.get('candidate.not_wanted', '').strip()} Also skip manual, trades, hospitality, clerical, design, medical or lab roles, and anything needing a professional licence the candidate lacks.
Return ONLY JSON: {{"keep": [list of numbers, best first, at most {MAX_OTHER_PER_SOURCE}]}}"""
    try:
        client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"), max_retries=3)
        response = client.messages.create(model=SCREEN_MODEL, max_tokens=3000,
                                          messages=[{"role": "user", "content": prompt}])
        reply = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        start = reply.find("{")
        keep = json.JSONDecoder().raw_decode(reply[start:])[0].get("keep", [])
        picked = {int(k) for k in keep if str(k).isdigit() and int(k) < len(items)}
        print(f"[{name}] AI screened {len(items)} 'other' listings, kept {len(picked)}")
        return set(list(picked)[:MAX_OTHER_PER_SOURCE])
    except Exception as e:
        print(f"[{name}] AI screening failed ({type(e).__name__}), falling back to top by similarity")
        ranked = sorted(range(len(items)), key=lambda i: items[i]["similarity"] or 0, reverse=True)
        return set(ranked[:3])


def is_excluded(title):
    t = str(title or "").lower()
    words = set(re.findall(r"[a-z&\-]+", t))
    return any(keyword_hit(k, t, words) for k in EXCLUDE_KEYWORDS)


def process_source(name, cfg):
    listing = []
    for q in cfg["queries"]:
        try:
            listing.extend(run_actor(cfg["actor"], cfg["listing_input"](q), f"{name} listing '{q or 'all'}'"))
        except Exception as e:
            print(f"[{name}] listing '{q}' failed: {type(e).__name__}: {str(e)[:150]}")

    seen, unique = set(), []
    for j in listing:
        key = j.get("url") or j.get("id")
        if key and key not in seen:
            seen.add(key)
            unique.append(j)

    unique = [j for j in unique if j.get("url") and not is_excluded(j.get("title"))
              and not is_excluded_title(j.get("title"))]
    texts = [f"{j.get('title')} | {category_of(j)} | {j.get('company') or ''}" for j in unique]
    with EMBED_LOCK:
        vectors = embed(texts) if texts else []

    listing_rows, scored, others = [], [], []
    for j, vec in zip(unique, vectors):
        rel = relevance(j.get("title"), category_of(j))
        sim = cv_similarity(vec, PROFILE)
        tier = job_tier(rel, sim, j.get("title"), j.get("company"), category_of(j))
        row = {"source": name, "title": j.get("title"), "company": j.get("company"),
               "category": category_of(j), "relevance": rel,
               "similarity": round(sim, 3) if sim is not None else None,
               "tier": tier, "selected": tier in (1, 2), "url": j.get("url"), "llm_keep": None}
        listing_rows.append(row)
        if tier in (1, 2):
            scored.append((tier, rel, sim or 0, j))
        else:
            others.append((row, j))

    others.sort(key=lambda x: x[0]["similarity"] or 0, reverse=True)
    others = others[:150]
    picked = llm_screen(name, [r for r, _ in others])
    for i, (row, j) in enumerate(others):
        row["llm_keep"] = i in picked
        if i in picked:
            row["selected"] = True
            j["_screened"] = True
            scored.append((3, row["relevance"], row["similarity"] or 0, j))

    scored.sort(key=lambda x: (x[0], -x[1], -x[2]))
    candidates = [(rel, j) for _, rel, _, j in scored[:MAX_DETAIL_JOBS_PER_SOURCE]]
    tiers = {t: sum(1 for x in scored[:MAX_DETAIL_JOBS_PER_SOURCE] if x[0] == t) for t in (1, 2, 3)}
    print(f"[{name}] listings: {len(unique)} | selected for details: {len(candidates)} "
          f"({', '.join(f'{TIER_NAMES[t]} {n}' for t, n in tiers.items())})")
    if not candidates:
        return listing_rows, []

    urls = [j["url"] for _, j in candidates]
    try:
        details = run_actor(cfg["actor"], cfg["detail_input"](urls), f"{name} details")
    except Exception as e:
        print(f"[{name}] details failed: {type(e).__name__}: {str(e)[:150]}")
        details = []
    detail_by_url = {d.get("url"): d for d in details}

    rows = []
    for rel, j in candidates:
        d = {**j, **detail_by_url.get(j["url"], {})}
        rows.append({
            "job_id": f"{name}-{d.get('id')}",
            "source": name,
            "relevance": rel,
            "title": d.get("title"),
            "company": d.get("company") or ("Konnekt (recruiter)" if name == "konnekt" else None),
            "location": location_of(d),
            "remote": d.get("workMode"),
            "tags": category_of(d),
            "job_types": d.get("employmentType") or d.get("contractType"),
            "url": j["url"],
            "created_at": d.get("publishDateISO") or d.get("publishDate"),
            "description": d.get("descriptionText") or "",
            "screened": bool(j.get("_screened")),
        })
    return listing_rows, rows


def main():
    global PROFILE
    if not settings.get(LB + "enabled", True):
        print("Local job boards disabled in config.")
        return
    ensure_schema()
    with get_engine().connect() as conn:
        PROFILE = load_profile_matrix(conn)
    if PROFILE is None:
        print("No CV index found. Run build_profile_index.py first.")
        return
    wanted = settings.get(LB + "sources", list(SOURCES)) or []
    active = {k: v for k, v in SOURCES.items() if k in wanted}
    if not active:
        print("No local job boards selected in config.")
        return
    with ThreadPoolExecutor(max_workers=len(active)) as pool:
        results = list(pool.map(lambda kv: process_source(*kv), active.items()))

    all_listing = [r for listing_rows, _ in results for r in listing_rows]
    all_rows = [r for _, rows in results for r in rows]
    write_raw_listings(all_listing)

    if not all_rows:
        print("No relevant Malta jobs found.")
        return

    df = pd.DataFrame(all_rows)
    df["dedupe_key"] = (df["title"].fillna("").str.lower().str.strip() + "|" +
                        df["company"].fillna("").str.lower().str.strip())
    df = df.sort_values("relevance", ascending=False).drop_duplicates("job_id").drop_duplicates("dedupe_key")
    df = df.drop(columns="dedupe_key")
    saved = write_raw_jobs(df, "keepmeposted")

    with_desc = (df["description"].str.len() > 0).sum()
    print(f"\nAll listings saved to raw_malta_listings ({len(all_listing)} rows)")
    print(f"Saved {saved} selected Malta roles ({with_desc} with full description) to raw_jobs")
    print(df["source"].value_counts().to_string())
    print()
    print(df[["source", "relevance", "title", "company"]].head(40).to_string(index=False))


if __name__ == "__main__":
    main()
