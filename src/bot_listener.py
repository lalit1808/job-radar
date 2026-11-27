import os
import json
import time
import html
import requests
from sqlalchemy import text
from db import get_engine, ensure_schema

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = str(os.getenv("TELEGRAM_CHAT_ID", ""))
API = f"https://api.telegram.org/bot{TOKEN}"
POLL_TIMEOUT = 50

LABELS = {"applied": "✅ Applied", "later": "⏳ Later", "no": "❌ Not interested"}


def setup():
    ensure_schema()
    with get_engine().begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS bot_state (key TEXT PRIMARY KEY, value TEXT)"))


def get_offset():
    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT value FROM bot_state WHERE key = 'offset'")).fetchone()
    return int(row[0]) if row else None


def save_offset(offset):
    with get_engine().begin() as conn:
        conn.execute(text(
            "INSERT INTO bot_state (key, value) VALUES ('offset', :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), {"v": str(offset)})


def tg(method, **payload):
    for k, v in list(payload.items()):
        if isinstance(v, (dict, list)):
            payload[k] = json.dumps(v)
    r = requests.post(f"{API}/{method}", data=payload, timeout=POLL_TIMEOUT + 10)
    if not r.ok:
        print(f"{method} failed {r.status_code}: {r.text[:200]}")
    return r.json() if r.ok else {}


def job_for(short_id):
    with get_engine().connect() as conn:
        return conn.execute(
            text("SELECT job_id, title, company FROM jobs WHERE short_id = :s"), {"s": short_id}
        ).fetchone()


def action_buttons(sid):
    return {"inline_keyboard": [[
        {"text": "✅ Applied", "callback_data": f"applied:{sid}"},
        {"text": "⏳ Later", "callback_data": f"later:{sid}"},
        {"text": "❌ No", "callback_data": f"no:{sid}"},
    ], [
        {"text": "📝 Why me", "callback_data": f"why:{sid}"},
    ]]}


def chosen_buttons(sid, action):
    return {"inline_keyboard": [[
        {"text": f"{LABELS[action]} ✓", "callback_data": f"noop:{sid}"},
        {"text": "↩ Undo", "callback_data": f"undo:{sid}"},
    ], [
        {"text": "📝 Why me", "callback_data": f"why:{sid}"},
    ]]}


def handle_callback(cb):
    chat_id = str(cb["message"]["chat"]["id"])
    if CHAT_ID and chat_id != CHAT_ID:
        tg("answerCallbackQuery", callback_query_id=cb["id"], text="Not allowed")
        return
    action, _, sid = cb.get("data", "").partition(":")
    message_id = cb["message"]["message_id"]

    if action == "noop":
        tg("answerCallbackQuery", callback_query_id=cb["id"], text="Already saved. Tap Undo to change.")
        return

    job = job_for(sid)
    if not job:
        tg("answerCallbackQuery", callback_query_id=cb["id"], text="Job not found in database")
        return
    job_id, title, company = job

    if action == "why":
        send_why_me(chat_id, message_id, job_id, title, company)
        tg("answerCallbackQuery", callback_query_id=cb["id"])
        return

    if action == "undo":
        with get_engine().begin() as conn:
            conn.execute(text(
                "DELETE FROM actions WHERE id = (SELECT id FROM actions WHERE job_id = :j ORDER BY acted_at DESC LIMIT 1)"
            ), {"j": job_id})
        tg("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id, reply_markup=action_buttons(sid))
        tg("answerCallbackQuery", callback_query_id=cb["id"], text="Undone")
        print(f"undo | {title} | {company}")
        return

    if action not in LABELS:
        tg("answerCallbackQuery", callback_query_id=cb["id"], text="Unknown action")
        return

    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO actions (job_id, action) VALUES (:j, :a)"), {"j": job_id, "a": action})
    tg("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id, reply_markup=chosen_buttons(sid, action))
    tg("answerCallbackQuery", callback_query_id=cb["id"], text=f"Saved: {LABELS[action]}")
    print(f"{action} | {title} | {company}")


def send_why_me(chat_id, message_id, job_id, title, company):
    with get_engine().connect() as conn:
        row = conn.execute(text(
            "SELECT why_me, recommended_cv, cv_reason FROM scores WHERE job_id = :j "
            "ORDER BY scored_at DESC LIMIT 1"), {"j": job_id}).fetchone()
    if not row or not row[0]:
        tg("sendMessage", chat_id=chat_id, reply_to_message_id=message_id,
           text="No why-me points for this job yet. They are added for jobs scored after the RAG upgrade.")
        return
    points = [p.strip() for p in row[0].split(" | ") if p.strip()]
    lines = [f"📝 <b>Why me</b>: {html.escape(title or '')} · {html.escape(company or '')}"]
    lines += [f"• {html.escape(p)}" for p in points]
    if row[1]:
        lines.append(f"\nSend CV <b>{html.escape(row[1])}</b>" + (f": {html.escape(row[2])}" if row[2] else ""))
    tg("sendMessage", chat_id=chat_id, reply_to_message_id=message_id, text="\n".join(lines), parse_mode="HTML")
    print(f"why | {title} | {company}")


LATEST_ACTIONS_SQL = """
SELECT DISTINCT ON (a.job_id) a.job_id, a.action, a.acted_at, j.title, j.company, j.url
FROM actions a JOIN jobs j ON j.job_id = a.job_id
ORDER BY a.job_id, a.acted_at DESC
"""


def send_stats(chat_id):
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            f"SELECT action, COUNT(*) FROM ({LATEST_ACTIONS_SQL}) t GROUP BY action"
        )).fetchall()
        sent = conn.execute(text("SELECT COUNT(*) FROM alerts")).scalar()
    counts = {r[0]: r[1] for r in rows}
    acted = sum(counts.values())
    msg = (
        "📊 <b>Job Radar stats</b>\n"
        f"Sent: {sent}\n"
        f"✅ Applied: {counts.get('applied', 0)}\n"
        f"⏳ Later: {counts.get('later', 0)}\n"
        f"❌ Not interested: {counts.get('no', 0)}\n"
        f"No action yet: {max(sent - acted, 0)}"
    )
    tg("sendMessage", chat_id=chat_id, text=msg, parse_mode="HTML")


def send_later(chat_id):
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            f"SELECT title, company, url FROM ({LATEST_ACTIONS_SQL}) t WHERE action = 'later' ORDER BY acted_at"
        )).fetchall()
    if not rows:
        tg("sendMessage", chat_id=chat_id, text="No jobs marked ⏳ Later.")
        return
    lines = ["⏳ <b>Saved for later</b>"]
    for i, (title, company, url) in enumerate(rows, start=1):
        lines.append(f"{i}. <a href=\"{html.escape(url or '')}\">{html.escape(title or '')}</a> · {html.escape(company or '')}")
    tg("sendMessage", chat_id=chat_id, text="\n".join(lines), parse_mode="HTML", disable_web_page_preview="true")


def handle_message(msg):
    chat_id = str(msg["chat"]["id"])
    if CHAT_ID and chat_id != CHAT_ID:
        return
    cmd = (msg.get("text") or "").strip().split("@")[0].lower()
    if cmd == "/stats":
        send_stats(chat_id)
    elif cmd == "/later":
        send_later(chat_id)
    elif cmd in ("/start", "/help"):
        tg("sendMessage", chat_id=chat_id,
           text="Job Radar bot.\n/stats - your application stats\n/later - jobs saved for later")


def handle_update(update):
    if "callback_query" in update:
        handle_callback(update["callback_query"])
    elif "message" in update:
        handle_message(update["message"])


def main():
    setup()
    print("Bot listener started. Waiting for button taps...")
    offset = get_offset()
    while True:
        try:
            params = {"timeout": POLL_TIMEOUT, "allowed_updates": json.dumps(["callback_query", "message"])}
            if offset is not None:
                params["offset"] = offset
            r = requests.get(f"{API}/getUpdates", params=params, timeout=POLL_TIMEOUT + 10).json()
            for update in r.get("result", []):
                try:
                    handle_update(update)
                except Exception as e:
                    print(f"Error handling update {update.get('update_id')}: {type(e).__name__}: {e}")
                offset = update["update_id"] + 1
                save_offset(offset)
        except requests.exceptions.RequestException as e:
            print(f"Network error: {type(e).__name__}. Retrying in 10s")
            time.sleep(10)
        except Exception as e:
            print(f"Unexpected error: {type(e).__name__}: {e}. Retrying in 10s")
            time.sleep(10)


if __name__ == "__main__":
    main()
