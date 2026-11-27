import os
import sys
from dotenv import load_dotenv
import settings

load_dotenv()

OK, FAIL, WARN = "✅", "❌", "⚠️ "
problems = 0


def report(status, msg):
    global problems
    if status == FAIL:
        problems += 1
    print(f"{status} {msg}")


def check_config():
    path = settings.config_path()
    if path.name == "config.example.yaml":
        report(WARN, f"Using the example config ({path}). Copy it to config/config.yaml and edit it.")
    else:
        report(OK, f"Config: {path}")
    try:
        settings.load()
    except Exception as e:
        report(FAIL, f"Config could not be read: {e}")
        return
    if not settings.cv_codes():
        report(FAIL, "candidate.cvs is empty. Add at least one CV.")
    if not settings.countries():
        report(FAIL, "locations.countries is empty. Add at least one country.")
    try:
        settings.cron_schedule()
    except Exception:
        report(FAIL, "schedule.run_time must look like 07:00")


def check_profile():
    p = settings.profile_path()
    if p.name == "example_profile.txt":
        report(WARN, "Using the example CV profile. Create config/candidate_profile.txt with your own.")
    elif p.exists():
        report(OK, f"Profile: {p}")
    else:
        report(FAIL, f"Profile not found: {p}")


def check_env():
    for key in ["ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN"]:
        report(OK if os.getenv(key) else FAIL, f"{key} {'set' if os.getenv(key) else 'missing in .env'}")
    if not os.getenv("TELEGRAM_CHAT_ID"):
        report(WARN, "TELEGRAM_CHAT_ID missing. Message your bot, then run send_alerts.py to get it.")
    if settings.get("extract.local_boards.enabled") and not os.getenv("APIFY_TOKEN"):
        report(FAIL, "Local boards are enabled but APIFY_TOKEN is missing.")


def check_db():
    try:
        from sqlalchemy import text
        from db import get_engine
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            has_vector = conn.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar()
        report(OK if has_vector else FAIL, "Database reachable" + ("" if has_vector else " but pgvector is missing"))
    except Exception as e:
        report(FAIL, f"Database not reachable: {type(e).__name__}. Is docker compose running?")


if __name__ == "__main__":
    print("Job Radar setup check\n")
    check_config()
    check_profile()
    check_env()
    check_db()
    print("\nAll good." if problems == 0 else f"\n{problems} problem(s) to fix.")
    sys.exit(1 if problems else 0)
