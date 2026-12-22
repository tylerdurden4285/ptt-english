"""Posting to PTT through PyPtt, one login per send, with a local send log."""
import asyncio
import contextlib
import datetime as dt
import os
import sqlite3
import threading
from zoneinfo import ZoneInfo

import PyPtt
from PyPtt import lib_util

# Skip PyPtt's version check, which fetches a file from GitHub on every API start.
lib_util.sync_version_compare = PyPtt.Compare.SAME

PTT_ID = os.environ.get("PTT_ID", "")
PTT_PASSWORD = os.environ.get("PTT_PASSWORD", "")
DB_PATH = os.environ.get("DB_PATH", "/data/ptt-english.db")

KINDS = {"push": PyPtt.CommentType.PUSH, "boo": PyPtt.CommentType.BOO, "arrow": PyPtt.CommentType.ARROW}

_send_lock = threading.Lock()
_db = sqlite3.connect(DB_PATH, check_same_thread=False)
_db.execute(
    "CREATE TABLE IF NOT EXISTS sent (id INTEGER PRIMARY KEY, at TEXT, board TEXT, target TEXT,"
    " kind TEXT, english TEXT, chinese TEXT, result TEXT)"
)
_db.commit()


def login_ready() -> bool:
    return bool(PTT_ID and PTT_PASSWORD)


def _log(board, target, kind, english, chinese, result):
    with _send_lock:
        _db.execute(
            "INSERT INTO sent (at, board, target, kind, english, chinese, result) VALUES (?,?,?,?,?,?,?)",
            (dt.datetime.now(dt.timezone.utc).isoformat(), board, target, kind, english, chinese, result),
        )
        _db.commit()


def history(limit: int = 100) -> list[dict]:
    rows = _db.execute(
        "SELECT at, board, target, kind, english, chinese, result FROM sent ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    zone = ZoneInfo(os.environ.get("DISPLAY_TZ", "Asia/Taipei"))
    return [
        {
            "at": dt.datetime.fromisoformat(r[0]).astimezone(zone).strftime("%Y-%m-%d %H:%M"),
            "board": r[1], "target": r[2], "kind": r[3], "english": r[4], "chinese": r[5], "result": r[6],
        }
        for r in rows
    ]


def _run(action):
    bot = PyPtt.API(log_level=PyPtt.LogLevel.SILENT)
    try:
        bot.login(PTT_ID, PTT_PASSWORD, kick_other_session=False)
        action(bot)
    finally:
        with contextlib.suppress(Exception):  # the send already succeeded or failed; a logout error changes nothing
            bot.logout()


def _comment_sync(board, article_id, kind, chinese):
    url = f"https://www.ptt.cc/bbs/{board}/{article_id}.html"

    def act(bot):
        _, aid = bot.get_aid_from_url(url)
        bot.comment(board=board, comment_type=KINDS[kind], content=chinese, aid=aid)

    with _send_lock:
        _run(act)


def _post_sync(board, category, title, chinese):
    with _send_lock:
        _run(lambda bot: bot.post(board=board, title_index=category, title=title, content=chinese, sign_file=0))


async def send_comment(board, article_id, kind, english, chinese) -> str:
    try:
        await asyncio.to_thread(_comment_sync, board, article_id, kind, chinese)
        result = "sent"
    except Exception as exc:  # report every PyPtt failure to the page
        result = (f"failed: {type(exc).__name__}: {exc}. A long comment goes out as several lines, so part "
                  "of it may already be on PTT; check the post before sending again")
    _log(board, article_id, kind, english, chinese, result)
    return result


async def send_post(board, category, title, english, chinese) -> str:
    try:
        await asyncio.to_thread(_post_sync, board, category, title, chinese)
        result = "sent"
    except Exception as exc:
        result = f"failed: {type(exc).__name__}: {exc}"
    _log(board, "new post: " + title, f"category {category}", english, chinese, result)
    return result
