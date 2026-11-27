import re
import hashlib
from sqlalchemy import text
from db import get_engine, ensure_schema, log_run
from embeddings import embed, to_pg
import settings

SKIP_SECTIONS = {s.upper() for s in settings.get("profile_index.skip_sections", []) or []}


def is_header(line):
    letters = re.sub(r"[^A-Za-z]", "", line)
    return bool(letters) and line == line.upper() and not line.startswith("-") and len(line) < 60


def chunk_profile(content):
    chunks, section, context, summary = [], "", "", []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if is_header(line):
            if summary:
                chunks.append((section, " ".join(summary)))
                summary = []
            section, context = line, ""
            continue
        if section in SKIP_SECTIONS:
            continue
        if line.startswith("- "):
            bullet = line[2:].strip()
            label = f"{context} | {bullet}" if context else bullet
            chunks.append((section, label))
        elif "|" in line and section in {"EXPERIENCE", "EARLIER TECHNICAL EXPERIENCE"}:
            context = line
        elif section == "SUMMARY":
            summary.append(line)
        elif section == "PROJECTS":
            context = line
        elif section:
            chunks.append((section, line))
    if summary:
        chunks.append((section, " ".join(summary)))
    return chunks


def main():
    ensure_schema()
    content = settings.read_profile()
    profile_hash = hashlib.sha256(content.encode()).hexdigest()

    engine = get_engine()
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT value FROM bot_state WHERE key = 'profile_hash'")).scalar()
        existing = conn.execute(text("SELECT COUNT(*) FROM profile_chunks")).scalar()
    if stored == profile_hash and existing:
        print(f"Profile unchanged, index already has {existing} chunks. Skipping.")
        log_run("profile_index", existing, 0, notes="unchanged")
        return

    chunks = chunk_profile(content)
    vectors = embed([c for _, c in chunks])
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE profile_chunks RESTART IDENTITY"))
        for (section, chunk), vec in zip(chunks, vectors):
            conn.execute(
                text("INSERT INTO profile_chunks (section, chunk, embedding) VALUES (:s, :c, CAST(:e AS vector))"),
                {"s": section, "c": chunk, "e": to_pg(vec)},
            )
        conn.execute(text(
            "INSERT INTO bot_state (key, value) VALUES ('profile_hash', :h) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"), {"h": profile_hash})

    print(f"Indexed {len(chunks)} CV chunks")
    for section, chunk in chunks[:8]:
        print(f"  [{section}] {chunk[:90]}")
    log_run("profile_index", len(chunks), len(chunks))


if __name__ == "__main__":
    main()
