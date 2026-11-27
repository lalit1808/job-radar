import os
import re
from functools import lru_cache
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.getenv("JOBRADAR_CONFIG_DIR", ROOT / "config"))


def config_path():
    explicit = os.getenv("JOBRADAR_CONFIG")
    if explicit:
        return Path(explicit)
    personal = CONFIG_DIR / "config.yaml"
    return personal if personal.exists() else CONFIG_DIR / "config.example.yaml"


@lru_cache(maxsize=1)
def load():
    with open(config_path(), encoding="utf-8") as f:
        return yaml.safe_load(f)


def get(path, default=None):
    node = load()
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def profile_path():
    name = get("candidate.profile_file", "candidate_profile.txt")
    p = Path(name)
    if p.is_absolute():
        return p
    personal = CONFIG_DIR / name
    return personal if personal.exists() else CONFIG_DIR / "example_profile.txt"


def read_profile():
    with open(profile_path(), encoding="utf-8") as f:
        return f.read()


def is_daily():
    return os.getenv("JOBRADAR_MODE", "").lower() == "daily"


def countries():
    return sorted(get("locations.countries", []) or [], key=lambda c: c["priority"])


def top_country():
    c = countries()
    return c[0] if c else {"name": "", "priority": 1}


def local_sources():
    return set(get("locations.local_sources", []) or [])


def country_priority(source, location):
    if source in local_sources():
        return top_country()["priority"]
    loc = str(location or "").lower()
    for c in countries():
        for kw in [c["name"]] + list(c.get("keywords", []) or []):
            if kw.lower() in loc:
                return c["priority"]
    return get("locations.default_priority", 6)


def country_flag(priority):
    for c in countries():
        if c["priority"] == priority:
            return c.get("flag", "")
    return ""


def location_text():
    parts = [f"{c['priority']}) {c['name']}" + (f" ({c['note']})" if c.get("note") else "") for c in countries()]
    parts.append(f"{get('locations.default_priority', 6)}) {get('locations.default_label', 'anywhere else')}")
    return ", ".join(parts)


def blocked_languages():
    return [l.lower() for l in get("locations.blocked_languages", []) or []]


def word_pattern(words):
    words = [w for w in (words or []) if w]
    if not words:
        return None
    alts = []
    for w in sorted(words, key=len, reverse=True):
        alts.append(r"[- ]?".join(re.escape(part) for part in re.split(r"[- ]", w.lower())))
    return re.compile(r"(?<![a-z0-9])(" + "|".join(alts) + r")(?![a-z0-9])")


def constraints_text():
    c = get("candidate", {}) or {}
    langs = ", ".join(l.capitalize() for l in blocked_languages()) or "a local language"
    lines = [
        "Open to any role where the candidate's skills can be applied, even if the job is not an exact match.",
        "Judge capability on transferable skills and overall caliber, not exact tech-stack or title match.",
        f"The candidate WANTS: {c.get('wanted', '').strip()}",
        f"The candidate does NOT want: {c.get('not_wanted', '').strip()} Such roles must score 25 or below with verdict "
        "\"skip\", even if they mention Python or SQL, unless the role is primarily data, analytics or AI/ML.",
    ]
    for key in ("domain_notes", "seniority", "work_authorization"):
        if c.get(key):
            lines.append(str(c[key]).strip())
    lines.append(f"{get('locations.scope', '').strip()} Location priority order: {location_text()}.".strip())
    lines.append(f"Roles requiring {langs} as a mandatory language are a poor fit. "
                 "A job ad written in a local language usually means that language is required.")
    return "\n".join(f"- {l}" for l in lines if l)


def cv_codes():
    return list((get("candidate.cvs", {}) or {}).keys())


def cv_options_text():
    cvs = get("candidate.cvs", {}) or {}
    return "\n".join(f"- {code}: {str(desc).strip()}" for code, desc in cvs.items())


def cron_schedule():
    hh, mm = str(get("schedule.run_time", "07:00")).split(":")
    return f"{int(mm)} {int(hh)} * * *"
