import re
import json
import numpy as np
from sqlalchemy import text
import settings

TIER_NAMES = {1: "your field", 2: settings.get("industry_priority.name", "priority industry"), 3: "other"}

INDUSTRY_WORDS = [w.lower() for w in settings.get("industry_priority.keywords", []) or []]
ALWAYS_EXCLUDE_PATTERN = settings.word_pattern(settings.get("title_filters.always_exclude", []))
EXCLUDE_PATTERN = settings.word_pattern(settings.get("title_filters.exclude", []))
KEEP_PATTERN = settings.word_pattern(settings.get("title_filters.keep_if_contains", []))


def field_relevance():
    return settings.get("tiers.field_relevance", 3)


def field_similarity():
    return settings.get("tiers.field_similarity", 0.72)


def parse_vector(value):
    if isinstance(value, str):
        return np.array(json.loads(value), dtype=np.float32)
    return np.array(value, dtype=np.float32)


def load_profile_matrix(conn):
    rows = conn.execute(text("SELECT embedding::text FROM profile_chunks WHERE embedding IS NOT NULL")).fetchall()
    if not rows:
        return None
    m = np.vstack([parse_vector(r[0]) for r in rows])
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def cv_similarity(vec, profile_matrix, top_k=3):
    if profile_matrix is None:
        return None
    v = parse_vector(vec)
    v = v / np.linalg.norm(v)
    sims = profile_matrix @ v
    top = np.sort(sims)[-top_k:]
    return float(top.mean())


def is_priority_industry(*texts):
    blob = " ".join(str(t or "") for t in texts).lower()
    blob = re.sub(r"<[^>]+>", " ", blob)
    return any(w in blob for w in INDUSTRY_WORDS)


def job_tier(relevance, similarity, title, company, tags, description=""):
    if (relevance or 0) >= field_relevance() or (similarity or 0) >= field_similarity():
        return 1
    if is_priority_industry(title, company, tags, description):
        return 2
    return 3


def is_excluded_title(title):
    t = str(title or "").lower()
    if ALWAYS_EXCLUDE_PATTERN and ALWAYS_EXCLUDE_PATTERN.search(t):
        return True
    if EXCLUDE_PATTERN is None or not EXCLUDE_PATTERN.search(t):
        return False
    return not (KEEP_PATTERN and KEEP_PATTERN.search(t))


