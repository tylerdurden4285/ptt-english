"""The user's saved boards and own categories, kept in the app database."""
import os
import sqlite3
import threading

_lock = threading.Lock()
_db = sqlite3.connect(os.environ.get("DB_PATH", "/data/ptt-english.db"), check_same_thread=False)
_db.execute("CREATE TABLE IF NOT EXISTS my_boards (name TEXT PRIMARY KEY, added TEXT DEFAULT CURRENT_TIMESTAMP)")
_db.commit()


def my_boards() -> list[str]:
    with _lock:
        return [r[0] for r in _db.execute("SELECT name FROM my_boards ORDER BY name COLLATE NOCASE")]


def toggle(name: str) -> bool:
    """Add the board if missing, remove it if saved. Returns True when it is now saved."""
    with _lock:
        if _db.execute("SELECT 1 FROM my_boards WHERE name = ?", (name,)).fetchone():
            _db.execute("DELETE FROM my_boards WHERE name = ?", (name,))
            saved = False
        else:
            _db.execute("INSERT INTO my_boards (name) VALUES (?)", (name,))
            saved = True
        _db.commit()
    return saved


# Own categories: a name and the boards put in it.
_db.execute("CREATE TABLE IF NOT EXISTS my_cats (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
_db.execute("CREATE TABLE IF NOT EXISTS my_cat_boards (cat_id INTEGER NOT NULL, board TEXT NOT NULL, PRIMARY KEY (cat_id, board))")
_db.commit()


def my_cats() -> list[dict]:
    with _lock:
        rows = _db.execute(
            "SELECT c.id, c.name, COUNT(b.board) FROM my_cats c LEFT JOIN my_cat_boards b ON b.cat_id = c.id"
            " GROUP BY c.id ORDER BY c.name COLLATE NOCASE").fetchall()
    return [{"id": r[0], "name": r[1], "boards": r[2]} for r in rows]


def my_cat(cat_id: int):
    with _lock:
        row = _db.execute("SELECT id, name FROM my_cats WHERE id = ?", (cat_id,)).fetchone()
        if not row:
            return None
        boards = [r[0] for r in _db.execute(
            "SELECT board FROM my_cat_boards WHERE cat_id = ? ORDER BY board COLLATE NOCASE", (cat_id,))]
    return {"id": row[0], "name": row[1], "boards": boards}


def cat_create(name: str) -> int:
    with _lock:
        cur = _db.execute("INSERT INTO my_cats (name) VALUES (?)", (name,))
        _db.commit()
        return cur.lastrowid


def cat_rename(cat_id: int, name: str) -> None:
    with _lock:
        _db.execute("UPDATE my_cats SET name = ? WHERE id = ?", (name, cat_id))
        _db.commit()


def cat_delete(cat_id: int) -> None:
    with _lock:
        _db.execute("DELETE FROM my_cat_boards WHERE cat_id = ?", (cat_id,))
        _db.execute("DELETE FROM my_cats WHERE id = ?", (cat_id,))
        _db.commit()


def cat_add(cat_id: int, board: str) -> None:
    with _lock:
        _db.execute("INSERT OR IGNORE INTO my_cat_boards (cat_id, board) VALUES (?, ?)", (cat_id, board))
        _db.commit()


def cat_remove(cat_id: int, board: str) -> None:
    with _lock:
        _db.execute("DELETE FROM my_cat_boards WHERE cat_id = ? AND board = ?", (cat_id, board))
        _db.commit()


def cats_of(board: str) -> set[int]:
    with _lock:
        return {r[0] for r in _db.execute("SELECT cat_id FROM my_cat_boards WHERE board = ? COLLATE NOCASE", (board,))}
