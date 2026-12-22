"""Every PTT board with its category label, crawled from PTT's board tree once a day."""
import asyncio
import datetime as dt
import logging
import os
import sqlite3
import threading

import ptt_web
import translate

log = logging.getLogger("directory")
REFRESH_HOURS = 24
CONCURRENCY = 6

_lock = threading.Lock()
_db = sqlite3.connect(os.environ.get("DB_PATH", "/data/ptt-english.db"), check_same_thread=False)
_db.execute("CREATE TABLE IF NOT EXISTS boards (name TEXT PRIMARY KEY, label TEXT, title TEXT, users INTEGER)")
_db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
_db.commit()
state = {"crawling": False, "error": None}


def _users(text: str) -> int:
    return int(text) if text.isdigit() else 0


def updated_at():
    with _lock:
        row = _db.execute("SELECT value FROM meta WHERE key = 'crawled'").fetchone()
    return dt.datetime.fromisoformat(row[0]) if row else None


async def crawl() -> int:
    seen, queue, boards, failures = set(), ["1"], {}, 0
    sem = asyncio.Semaphore(CONCURRENCY)

    async def visit(cls_id):
        nonlocal failures
        async with sem:
            for attempt in (1, 2):
                try:
                    return await ptt_web.category(cls_id)
                except Exception as exc:
                    if attempt == 2:
                        failures += 1
                        log.warning("category %s failed twice: %s", cls_id, exc)
            return []

    while queue:
        batch = [c for c in dict.fromkeys(queue) if c not in seen]
        queue = []
        seen.update(batch)
        for rows in await asyncio.gather(*map(visit, batch)):
            for r in rows:
                if r["kind"] == "group":
                    queue.append(r["cls"])
                else:
                    boards[r["name"]] = (r["name"], r["category"], r["title"], _users(r["users"]))
    with _lock:
        before = _db.execute("SELECT COUNT(*) FROM boards").fetchone()[0]
    if len(boards) < max(1000, before * 0.8):
        raise RuntimeError(f"crawl found only {len(boards)} boards (had {before}), keeping the old list")
    with _lock:
        if not failures:  # a complete read replaces the list; a partial one only updates what it saw
            _db.execute("DELETE FROM boards")
        _db.executemany("INSERT OR REPLACE INTO boards VALUES (?,?,?,?)", boards.values())
        _db.execute("INSERT OR REPLACE INTO meta VALUES ('crawled', ?)", (dt.datetime.now(dt.timezone.utc).isoformat(),))
        _db.commit()
    return len(boards)


async def keep_fresh():
    """Background loop: crawl when the list is missing or older than a day."""
    while True:
        last = updated_at()
        age = (dt.datetime.now(dt.timezone.utc) - last) if last else None
        if age is not None and age <= dt.timedelta(hours=REFRESH_HOURS):
            await _translate_labels()
        if age is None or age > dt.timedelta(hours=REFRESH_HOURS):
            state["crawling"] = True
            try:
                n = await crawl()
                state["error"] = None
                log.info("board list refreshed: %d boards", n)
                await _translate_labels()
            except Exception as exc:
                state["error"] = str(exc)
                log.error("board list refresh failed: %s", exc)
            finally:
                state["crawling"] = False
        await asyncio.sleep(3600)


async def _translate_labels():
    """Translate every category name ahead of time so pages show English at once."""
    labels = [c["label"] for c in categories() if translate.cached(c["label"]) is None]
    for i in range(0, len(labels), 40):
        try:
            await translate.many_to_english(labels[i:i + 40])
        except Exception as exc:
            log.warning("label translation batch failed: %s", exc)
    log.info("category names translated: %d new", len(labels))


def categories() -> list[dict]:
    with _lock:
        rows = _db.execute(
            "SELECT label, COUNT(*), SUM(users) FROM boards WHERE label != '' GROUP BY label"
            " HAVING SUM(users) > 0 ORDER BY SUM(users) DESC").fetchall()
    return [{"label": r[0], "boards": r[1], "users": r[2]} for r in rows]


def boards_in(label: str) -> list[dict]:
    with _lock:
        rows = _db.execute("SELECT name, title, users FROM boards WHERE label = ? ORDER BY users DESC, name", (label,)).fetchall()
    return [{"name": r[0], "title": r[1], "users": r[2]} for r in rows]


def label_of(board: str):
    with _lock:
        row = _db.execute("SELECT label FROM boards WHERE name = ? COLLATE NOCASE", (board,)).fetchone()
    return row[0] if row else None
