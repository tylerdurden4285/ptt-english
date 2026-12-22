"""Read-only scraping of the PTT web site (www.ptt.cc)."""
import re
import time

import httpx
from bs4 import BeautifulSoup

BASE = "https://www.ptt.cc"
_client = httpx.AsyncClient(
    base_url=BASE,
    cookies={"over18": "1"},
    headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) ptt-english"},
    timeout=20,
    follow_redirects=True,
)

BOARD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,19}")  # PTT allows dots, e.g. S.H.E; use fullmatch
ARTICLE_RE = re.compile(r"[MG]\.\d+\.A\.[0-9A-F]{3}")
PAGE_RE = re.compile(r"index\d*")


class NotFound(Exception):
    pass


async def _get(path: str) -> BeautifulSoup:
    resp = await _client.get(path)
    if resp.status_code == 404:
        raise NotFound(path)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, "html.parser")


def _text(node, selector: str) -> str:
    found = node.select_one(selector)
    return found.get_text(strip=True) if found else ""


def _entries(soup: BeautifulSoup) -> list[dict]:
    """Rows of a PTT board list page: hot boards or one level of the category tree."""
    out = []
    for ent in soup.select("div.b-ent a.board"):
        name = ent.select_one(".board-name")
        if not name:
            continue
        href = ent.get("href", "")
        is_group = href.startswith("/cls/")
        out.append({
            "kind": "group" if is_group else "board",
            "name": name.get_text(strip=True),
            "cls": href.rsplit("/", 1)[-1] if is_group else None,
            "users": _text(ent, ".board-nuser"),
            "category": _text(ent, ".board-class"),
            "title": " ".join(_text(ent, ".board-title").split()).lstrip("◎Σ ").strip(),
        })
    return out


async def hot_boards() -> list[dict]:
    return _entries(await _get("/bbs/hotboards.html"))


async def category(cls_id: str) -> list[dict]:
    return _entries(await _get(f"/cls/{cls_id}"))


_page_cache: dict = {}
PAGE_TTL = 60  # seconds; category feeds re-read the same board pages often


async def board_page(board: str, page: str = "index") -> dict:
    hit = _page_cache.get((board, page))
    if hit and time.monotonic() - hit[0] < PAGE_TTL:
        return hit[1]
    data = await _board_page(board, page)
    if len(_page_cache) > 500:  # drop expired pages so the cache stays small
        now = time.monotonic()
        for key in [k for k, v in _page_cache.items() if now - v[0] >= PAGE_TTL]:
            del _page_cache[key]
    _page_cache[(board, page)] = (time.monotonic(), data)
    return data


async def _board_page(board: str, page: str) -> dict:
    soup = await _get(f"/bbs/{board}/{page}.html")
    posts, pinned = [], []
    target = posts
    for ent in soup.select("div.r-ent, div.r-list-sep"):
        if "r-list-sep" in ent.get("class", []):
            target = pinned  # PTT lists pinned posts after this separator
            continue
        link = ent.select_one("div.title a")
        if not link:
            continue  # deleted post
        href = link["href"]
        target.append({
            "id": href.rsplit("/", 1)[-1].removesuffix(".html"),
            "title": link.get_text(strip=True),
            "push": ent.select_one("div.nrec").get_text(strip=True) if ent.select_one("div.nrec") else "",
            "author": ent.select_one("div.author").get_text(strip=True) if ent.select_one("div.author") else "",
            "date": ent.select_one("div.date").get_text(strip=True) if ent.select_one("div.date") else "",
        })
    older = None
    for a in soup.select("div.btn-group-paging a"):
        if "上頁" in a.get_text() and a.get("href"):
            older = a["href"].rsplit("/", 1)[-1].removesuffix(".html")
    newer = None
    for a in soup.select("div.btn-group-paging a"):
        if "下頁" in a.get_text() and a.get("href"):
            newer = a["href"].rsplit("/", 1)[-1].removesuffix(".html")
    return {"posts": posts, "pinned": pinned, "older": older, "newer": newer}


async def article(board: str, article_id: str) -> dict:
    soup = await _get(f"/bbs/{board}/{article_id}.html")
    main = soup.select_one("#main-content")
    if main is None:
        raise NotFound(article_id)
    meta = {}
    for line in main.select("div.article-metaline, div.article-metaline-right"):
        tag = line.select_one(".article-meta-tag")
        val = line.select_one(".article-meta-value")
        if tag and val:
            meta[tag.get_text(strip=True)] = val.get_text(strip=True)
        line.decompose()
    comments = []
    for push in main.select("div.push"):
        parts = {c: push.select_one(f".push-{c}") for c in ("tag", "userid", "content", "ipdatetime")}
        if parts["content"]:
            comments.append({
                "tag": parts["tag"].get_text(strip=True) if parts["tag"] else "",
                "user": parts["userid"].get_text(strip=True) if parts["userid"] else "",
                "text": parts["content"].get_text(strip=True).lstrip(": ").strip(),
                "time": parts["ipdatetime"].get_text(strip=True) if parts["ipdatetime"] else "",
            })
        push.decompose()
    body = main.get_text()
    # Drop the site signature block ("※ 發信站 ...") and everything after it.
    body = re.split(r"\n--\n※ 發信站", body)[0].strip()
    return {
        "author": meta.get("作者", ""),
        "title": meta.get("標題", ""),
        "time": meta.get("時間", ""),
        "body": body,
        "comments": comments,
        "url": f"{BASE}/bbs/{board}/{article_id}.html",
    }
