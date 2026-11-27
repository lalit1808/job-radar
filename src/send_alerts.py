import os
import re
import html
import json
import time
import requests
import pandas as pd
from sqlalchemy import text
from db import get_engine, ensure_schema, log_run
from tiers import is_excluded_title
import settings

TOP = settings.top_country()
TOP_PRIORITY = TOP["priority"]
MIN_MAYBE_SCORE = settings.get("alerts.min_maybe_score", 45)
MIN_MAYBE_SCORE_TOP = settings.get("alerts.min_maybe_score_priority1", 35)
MAX_PER_OTHER_COUNTRY = settings.get("alerts.max_per_other_country", 2)
OTHER_COUNTRIES_APPLY_ONLY = settings.get("alerts.other_countries_apply_only", True)
TOP_MATCHES = 3
TOP_GAPS = 2
MAX_ITEM_CHARS = 45
BLOCKING_LANGUAGES = settings.blocked_languages()
SOFT_WORDS = ["nice", "plus", "asset", "preferred", "not mandatory", "not stated", "not required", "optional"]
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
API = f"https://api.telegram.org/bot{TOKEN}"


CANDIDATES_SQL = text("""
SELECT DISTINCT ON (j.job_id)
       j.job_id, j.short_id, j.title, j.company, j.location, j.url, j.country_priority,
       (CURRENT_DATE - j.posted_at) AS days_old,
       s.fit_score, s.verdict, s.recommended_cv, s.matched_skills, s.gaps, s.language_required
FROM jobs j
JOIN scores s ON s.job_id = j.job_id
WHERE NOT EXISTS (SELECT 1 FROM alerts al WHERE al.job_id = j.job_id)
  AND NOT EXISTS (SELECT 1 FROM actions a WHERE a.job_id = j.job_id)
  AND s.fit_score IS NOT NULL
ORDER BY j.job_id, s.scored_at DESC
""")


def blocked_by_language(text):
    t = str(text or "").lower()
    if not t or t == "nan":
        return False
    if not any(lang in t for lang in BLOCKING_LANGUAGES):
        return False
    return not any(w in t for w in SOFT_WORDS)


def limit_other_countries(df):
    top = df[df["country_priority"] == TOP_PRIORITY]
    others = df[df["country_priority"] != TOP_PRIORITY]
    if OTHER_COUNTRIES_APPLY_ONLY:
        others = others[others["verdict"] == "apply"]
    others = (others.sort_values("fit_score", ascending=False)
                    .groupby("country_priority", group_keys=False)
                    .head(MAX_PER_OTHER_COUNTRY))
    return pd.concat([top, others])


def find_chat_id():
    r = requests.get(f"{API}/getUpdates", timeout=30).json()
    for update in reversed(r.get("result", [])):
        msg = update.get("message") or update.get("edited_message") or {}
        if msg.get("chat", {}).get("id"):
            return str(msg["chat"]["id"])
    return None


def send(text, buttons=None):
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    r = requests.post(f"{API}/sendMessage", data=payload, timeout=30)
    time.sleep(0.3)
    if not r.ok:
        print(f"Telegram error {r.status_code}: {r.text[:200]}")
        return False
    return True


def top_items(text, n):
    t = str(text or "")
    if not t or t == "nan":
        return []
    parts = t.split(" | ") if " | " in t else re.split(r",\s+(?=[A-Z])", t)
    items = []
    for p in parts[:n]:
        p = p.strip().rstrip(".")
        if len(p) > MAX_ITEM_CHARS:
            p = p[:MAX_ITEM_CHARS - 1].rsplit(" ", 1)[0] + "…"
        items.append(html.escape(p))
    return items


def job_message(n, total, r):
    flag = settings.country_flag(int(r["country_priority"]))
    flag = f"{flag} " if flag else ""
    place = str(r["location"]).split(",")[0].strip()
    age = "" if pd.isna(r["days_old"]) else f" · {int(r['days_old'])}d"
    matches = top_items(r.get("matched_skills"), TOP_MATCHES)
    gaps = top_items(r.get("gaps"), TOP_GAPS)
    lines = [
        f"<b>{n}/{total}</b> {flag}<b>{int(r['fit_score'])}</b> · {html.escape(str(r['verdict']).upper())} · CV {html.escape(str(r['recommended_cv']))}",
        f"<b>{html.escape(str(r['title']))}</b>",
        f"{html.escape(str(r['company']))} · {html.escape(place)}{age}",
    ]
    lines += [f"✅ {m}" for m in matches]
    lines += [f"❌ {g}" for g in gaps]
    lines.append(f"<a href=\"{html.escape(str(r['url']))}\">Open job</a>")
    return "\n".join(lines)


def main():
    global CHAT_ID
    if not CHAT_ID:
        CHAT_ID = find_chat_id()
        if not CHAT_ID:
            print("No chat ID found. Send 'hi' to your bot in Telegram, then run this again.")
            return
        print(f"\nYour chat ID is: {CHAT_ID}\nAdd this line to .env:  TELEGRAM_CHAT_ID={CHAT_ID}\n")

    ensure_schema()
    engine = get_engine()
    with engine.connect() as conn:
        df = pd.read_sql(CANDIDATES_SQL, conn)

    candidates = len(df)
    if not df.empty:
        min_score = df["country_priority"].apply(lambda p: MIN_MAYBE_SCORE_TOP if int(p) == TOP_PRIORITY else MIN_MAYBE_SCORE)
        keep = (df["verdict"] == "apply") | ((df["verdict"] == "maybe") & (df["fit_score"] >= min_score))
        df = df[keep & ~df["language_required"].apply(blocked_by_language)
                & ~df["title"].apply(is_excluded_title)].copy()
        df = limit_other_countries(df)

    if df.empty:
        print("No new jobs to alert.")
        log_run("alert", candidates, 0)
        return

    df["verdict_rank"] = (df["verdict"] != "apply").astype(int)
    df = df.sort_values(["verdict_rank", "country_priority", "fit_score"], ascending=[True, True, False])

    apply_n = (df["verdict"] == "apply").sum()
    maybe_n = (df["verdict"] == "maybe").sum()
    top_n = (df["country_priority"] == TOP_PRIORITY).sum()
    send(f"🎯 <b>Job Radar</b>: {apply_n} apply · {maybe_n} maybe · {top_n} in {html.escape(TOP['name'])}")

    total = len(df)
    sent_ids = []
    for n, (_, r) in enumerate(df.iterrows(), start=1):
        sid = r["short_id"]
        buttons = [[
            {"text": "✅ Applied", "callback_data": f"applied:{sid}"},
            {"text": "⏳ Later", "callback_data": f"later:{sid}"},
            {"text": "❌ No", "callback_data": f"no:{sid}"},
        ], [
            {"text": "📝 Why me", "callback_data": f"why:{sid}"},
        ]]
        if send(job_message(n, total, r), buttons):
            sent_ids.append(r["job_id"])

    with engine.begin() as conn:
        for job_id in sent_ids:
            conn.execute(text("INSERT INTO alerts (job_id) VALUES (:j) ON CONFLICT DO NOTHING"), {"j": job_id})
    log_run("alert", candidates, len(sent_ids))
    print(f"Sent {len(sent_ids)}/{total} jobs to Telegram ({apply_n} apply, {maybe_n} maybe)")


if __name__ == "__main__":
    main()
