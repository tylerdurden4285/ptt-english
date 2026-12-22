"""PTT English: read PTT in English, write in English and post in Traditional Chinese."""
import asyncio
import base64
import contextlib
import datetime as dt
import logging
import os
import secrets
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Body, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import directory
import ptt_send
import store
import ptt_web
import translate

VERSION = "0.9.0"
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(directory.keep_fresh())
    yield
    task.cancel()


app = FastAPI(title="PTT English", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")


def _gateway() -> str:
    """The container's default gateway: the address browser traffic arrives from via the published port."""
    try:
        with open("/proc/net/route") as fh:
            for line in fh.readlines()[1:]:
                parts = line.split()
                if parts[1] == "00000000":
                    return ".".join(str(b) for b in reversed(bytes.fromhex(parts[2])))
    except (OSError, IndexError, ValueError):
        pass
    return ""


# Who may talk to the app. Default: this container itself and its Docker gateway, which is where traffic
# through the published port arrives from. Other containers on a shared Docker network are refused.
# TRUSTED_CLIENTS adds addresses (a reverse proxy container, say); "*" accepts every client.
_extra = {c.strip() for c in os.environ.get("TRUSTED_CLIENTS", "").split(",") if c.strip()}
ANY_CLIENT = "*" in _extra
TRUSTED_CLIENTS = ({"127.0.0.1", _gateway()} | _extra) - {"", "*"}

# Host names the app answers to. A web site can point its own name at 127.0.0.1 to reach a local app
# (DNS rebinding); refusing unknown names stops that. TRUSTED_HOSTS adds the name of a reverse proxy or VPN address.
TRUSTED_HOSTS = {"localhost", "127.0.0.1", "[::1]"} | {
    h.strip().lower() for h in os.environ.get("TRUSTED_HOSTS", "").split(",") if h.strip()}

# Optional sign-in. With APP_PASSWORD set, every page asks the browser for this user name and password.
APP_USER = os.environ.get("APP_USER", "ptt")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")


def _signed_in(request: Request) -> bool:
    kind, _, value = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "basic":
        return False
    try:
        user, _, password = base64.b64decode(value).decode().partition(":")
    except ValueError:
        return False
    return (secrets.compare_digest(user.encode(), APP_USER.encode())
            & secrets.compare_digest(password.encode(), APP_PASSWORD.encode()))


if ANY_CLIENT and not APP_PASSWORD:
    raise SystemExit("TRUSTED_CLIENTS=* lets every client in, so APP_PASSWORD must be set too. Refusing to start.")


@app.middleware("http")
async def guard(request: Request, call_next):
    """Refuse other containers on the shared Docker network, and refuse writes that another web site started."""
    client = request.client.host if request.client else ""
    if not ANY_CLIENT and client not in TRUSTED_CLIENTS:
        return PlainTextResponse("This app only answers its own published port.", status_code=403)
    host = request.headers.get("host", "").lower()
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    if name not in TRUSTED_HOSTS:
        return PlainTextResponse("This app does not answer to that host name. Add it to TRUSTED_HOSTS.", status_code=403)
    if APP_PASSWORD and request.url.path != "/health" and not _signed_in(request):
        await asyncio.sleep(1)  # slows password guessing
        return PlainTextResponse("Sign in to use PTT English.", status_code=401,
                                 headers={"WWW-Authenticate": 'Basic realm="PTT English", charset="UTF-8"'})
    if request.method not in ("GET", "HEAD"):
        site = request.headers.get("sec-fetch-site")
        origin = request.headers.get("origin")
        own = origin is not None and origin.split("://", 1)[-1] == request.headers.get("host")
        if not (site in ("same-origin", "none") if site else own):
            return PlainTextResponse("Refused: this request did not come from the PTT English page.", status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(  # pictures in posts come from any host; scripts and styles only from the app
        "Content-Security-Policy",
        "default-src 'self'; img-src * data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    return response


TITLE_BYTES = 44  # PTT's limit for a post title, counted in Big5 bytes
PUSH_CHARS = 23  # about how many Chinese characters fit in one PTT comment line


def _big5_len(text: str) -> int:
    return len(text.encode("big5", "replace"))


def _send_problem(chinese: str, title=None):
    """Why PTT would refuse this text, or None. Shown on the preview page before anything is sent."""
    if not chinese.strip():
        return "The Chinese text is empty, so there is nothing to send."
    if title is not None:
        if not title.strip():
            return "The Chinese title is empty."
        if _big5_len(title) > TITLE_BYTES:
            return (f"The Chinese title is too long for PTT: it takes {_big5_len(title)} of {TITLE_BYTES} "
                    "bytes (about 22 Chinese characters). Shorten it.")
    return None


def _check_board(board: str) -> str:
    if not ptt_web.BOARD_RE.fullmatch(board):
        raise HTTPException(400, "Bad board name")
    return board


def _check_article(article_id: str) -> str:
    if not ptt_web.ARTICLE_RE.fullmatch(article_id):
        raise HTTPException(400, "Bad article id")
    return article_id


def _page(request: Request, name: str, **ctx):
    return templates.TemplateResponse(
        request, name, {"login_ready": ptt_send.login_ready(), "my_boards": store.my_boards(),
                        "my_cats": store.my_cats(), "tz_label": TZ_LABEL, **ctx})


@app.get("/health")
async def health():
    return {"ok": True, "version": VERSION}


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    try:
        boards = (await ptt_web.hot_boards())[:40]  # the page links to Categories for the rest
        down = False
    except Exception:
        boards, down = [], True
    for b in boards:
        b["title_en"] = translate.cached(b["title"])
    return _page(request, "home.html", boards=boards, down=down)


FEED_BOARDS = 10  # a category feed merges the newest posts of its busiest boards
FEED_POSTS = 40  # newest posts shown; older posts from quiet boards drop off
DISPLAY_TZ = os.environ.get("DISPLAY_TZ", "Asia/Taipei")  # every time on a page is shown in this zone
ZONE = ZoneInfo(DISPLAY_TZ)
TZ_LABEL = DISPLAY_TZ.rsplit("/", 1)[-1].replace("_", " ")


@app.get("/browse", response_class=HTMLResponse)
async def browse(request: Request):
    cats = directory.categories()
    for c in cats:
        c["label_en"] = translate.cached(c["label"])
    return _page(request, "browse.html", cats=cats, dir_state=directory.state)


async def _merged_feed(names: list[str]):
    """Newest posts across these boards, newest first, plus the boards PTT did not answer for."""
    async def newest(name):
        try:
            data = await ptt_web.board_page(name)
            rows = data["posts"]
            if len(rows) < 10 and data["older"]:  # PTT's newest page is often nearly empty
                rows = (await ptt_web.board_page(name, data["older"]))["posts"] + rows
            return name, rows
        except Exception:
            return name, None

    posts, failed = [], []
    for name, rows in await asyncio.gather(*map(newest, names)):
        if rows is None:
            failed.append(name)
            continue
        for row in rows:
            try:
                ts = int(row["id"].split(".")[1])
            except (IndexError, ValueError):
                continue  # an id without a time cannot be placed in the merged list
            posts.append({**row, "board": name, "ts": ts})  # copy: the rows are shared with the page cache
    posts.sort(key=lambda p: p["ts"], reverse=True)
    posts = posts[:FEED_POSTS]
    for p in posts:
        p["when"] = dt.datetime.fromtimestamp(p["ts"], ZONE).strftime("%m/%d %H:%M")
        p["title_en"] = translate.cached(p["title"])
    return posts, failed


MY_CAT_BOARDS = 20  # boards one own category reads per load


def _cat_or_404(cat_id: int) -> dict:
    cat = store.my_cat(cat_id)
    if not cat:
        raise HTTPException(404, "No such category of yours")
    return cat


def _clean_name(name: str) -> str:
    name = " ".join(name.split())[:40]
    if not name:
        raise HTTPException(400, "The category needs a name")
    return name


@app.get("/m/{cat_id}", response_class=HTMLResponse)
async def my_cat_feed(request: Request, cat_id: int, problem: str = ""):
    cat = _cat_or_404(cat_id)
    picked = cat["boards"][:MY_CAT_BOARDS]
    posts, failed = await _merged_feed(picked)
    return _page(request, "my_category.html", cat=cat, picked=picked, posts=posts, failed=failed,
                 problem=problem[:200], cap=MY_CAT_BOARDS)


@app.post("/m")
async def my_cat_create(name: str = Form(...), board: str = Form("")):
    cat_id = store.cat_create(_clean_name(name))
    if board and ptt_web.BOARD_RE.fullmatch(board):
        store.cat_add(cat_id, board)
    return RedirectResponse(f"/m/{cat_id}", status_code=303)


@app.post("/m/{cat_id}/rename")
async def my_cat_rename(cat_id: int, name: str = Form(...)):
    _cat_or_404(cat_id)
    store.cat_rename(cat_id, _clean_name(name))
    return RedirectResponse(f"/m/{cat_id}", status_code=303)


@app.post("/m/{cat_id}/delete")
async def my_cat_delete(cat_id: int):
    _cat_or_404(cat_id)
    store.cat_delete(cat_id)
    return RedirectResponse("/browse", status_code=303)


@app.post("/m/{cat_id}/add")
async def my_cat_add(cat_id: int, board: str = Form(...), back: str = Form("")):
    _cat_or_404(cat_id)
    board = board.strip()
    here = f"/m/{cat_id}"
    if not ptt_web.BOARD_RE.fullmatch(board):
        return RedirectResponse(f"{here}?problem={quote('That is not a valid PTT board name.')}", status_code=303)
    try:
        await ptt_web.board_page(board)  # proves PTT has this board before it is saved
    except ptt_web.NotFound:
        return RedirectResponse(f"{here}?problem={quote(f'PTT has no board named {board}.')}", status_code=303)
    except Exception:
        return RedirectResponse(f"{here}?problem={quote('PTT did not answer, so the board was not added.')}", status_code=303)
    store.cat_add(cat_id, board)
    return RedirectResponse(back if back.startswith("/b/") and "\\" not in back else here, status_code=303)


@app.post("/m/{cat_id}/remove")
async def my_cat_remove(cat_id: int, board: str = Form(...), back: str = Form("")):
    _cat_or_404(cat_id)
    store.cat_remove(cat_id, board)
    return RedirectResponse(back if back.startswith("/b/") and "\\" not in back else f"/m/{cat_id}", status_code=303)


@app.get("/c/{label}", response_class=HTMLResponse)
async def category_feed(request: Request, label: str):
    boards = directory.boards_in(label)
    if not boards:
        raise HTTPException(404, "No PTT boards have this category")
    picked = [b["name"] for b in boards if ptt_web.BOARD_RE.fullmatch(b["name"])][:FEED_BOARDS]
    posts, failed = await _merged_feed(picked)
    for b in boards:
        b["title_en"] = translate.cached(b["title"])
    return _page(request, "category.html", label=label, label_en=translate.cached(label), boards=boards,
                 picked=picked, posts=posts, failed=failed)


@app.post("/my/{board}")
async def my_toggle(board: str, back: str = Form("/")):
    store.toggle(_check_board(board))
    safe = back.startswith("/") and not back.startswith("//") and "\\" not in back
    return RedirectResponse(back if safe else "/", status_code=303)


@app.post("/api/translate")
async def api_translate(items: list[str] = Body(..., embed=True, max_length=40), long: bool = Body(False, embed=True)):
    """The page shows Chinese at once and fills in English from here, a few lines per request."""
    if any(len(t) > (30000 if long else 2000) for t in items):
        raise HTTPException(413, "Text too long to translate")
    if long:  # null in "out" means every model declined that text
        try:
            return {"out": [await translate.to_english(items[0])]}
        except translate.Declined:
            return {"out": [None]}
    return {"out": await translate.many_to_english(items)}


@app.get("/go")
async def go(board: str):
    return RedirectResponse(f"/b/{quote(_check_board(board.strip()))}", status_code=303)


@app.get("/b/{board}", response_class=HTMLResponse)
async def board_view(request: Request, board: str, page: str = "index"):
    _check_board(board)
    if not ptt_web.PAGE_RE.fullmatch(page):
        raise HTTPException(400, "Bad page")
    try:
        data = await ptt_web.board_page(board, page)
    except ptt_web.NotFound:
        raise HTTPException(404, f"PTT has no board named {board}") from None
    def with_english(rows):  # copies: the rows are shared with the page cache
        return [{**p, "title_en": translate.cached(p["title"])} for p in rows]

    label = directory.label_of(board)
    return _page(request, "board.html", board=board, label=label,
                 label_en=translate.cached(label) if label else None,
                 posts=with_english(reversed(data["posts"])),  # newest first
                 pinned=with_english(data["pinned"]), older=data["older"], newer=data["newer"],
                 in_cats=store.cats_of(board))


@app.get("/b/{board}/new", response_class=HTMLResponse)
async def new_post_form(request: Request, board: str):
    if not ptt_send.login_ready():
        return RedirectResponse(f"/b/{quote(_check_board(board))}", status_code=303)
    return _page(request, "new_post.html", board=_check_board(board))


@app.post("/b/{board}/new/draft", response_class=HTMLResponse)
async def new_post_draft(request: Request, board: str, title: str = Form(...), body: str = Form(...),
                         category: int = Form(1)):
    _check_board(board)
    title_zh = await translate.to_chinese(title)
    body_zh = await translate.to_chinese(body)
    back = await translate.back_to_english(title_zh + "\n\n" + body_zh)
    return _page(request, "preview.html", board=board, mode="post", english=title + "\n\n" + body,
                 title_zh=title_zh, chinese=body_zh, back=back, category=category,
                 problem=_send_problem(body_zh, title_zh))


@app.post("/b/{board}/new/send", response_class=HTMLResponse)
async def new_post_send(request: Request, board: str, title_zh: str = Form(...), chinese: str = Form(...),
                        english: str = Form(""), category: int = Form(1)):
    _check_board(board)
    if not ptt_send.login_ready():
        raise HTTPException(400, "PTT login is not set, so nothing was sent")
    problem = _send_problem(chinese, title_zh)
    if problem:
        return _page(request, "preview.html", board=board, mode="post", english=english, title_zh=title_zh,
                     chinese=chinese, back="", category=category, problem=problem)
    result = await ptt_send.send_post(board, category, title_zh.strip(), english, chinese)
    return RedirectResponse(f"/b/{quote(board)}?notice={quote(result)}", status_code=303)


@app.get("/b/{board}/{article_id}", response_class=HTMLResponse)
async def article_view(request: Request, board: str, article_id: str):
    _check_board(board)
    _check_article(article_id)
    try:
        art = await ptt_web.article(board, article_id)
    except ptt_web.NotFound:
        raise HTTPException(404, "PTT has no such article (it may be deleted)") from None
    art["title_en"] = translate.cached(art["title"])
    art["body_en"] = translate.cached(art["body"])
    for c in art["comments"]:
        c["text_en"] = translate.cached(c["text"])
    return _page(request, "article.html", board=board, article_id=article_id, art=art)


@app.post("/b/{board}/{article_id}/draft", response_class=HTMLResponse)
async def comment_draft(request: Request, board: str, article_id: str, english: str = Form(...),
                        kind: str = Form("push")):
    _check_board(board)
    _check_article(article_id)
    if kind not in ptt_send.KINDS:
        raise HTTPException(400, "Bad comment type")
    chinese = await translate.to_chinese(english)
    back = await translate.back_to_english(chinese)
    return _page(request, "preview.html", board=board, article_id=article_id, mode="comment",
                 english=english, chinese=chinese, back=back, kind=kind, problem=_send_problem(chinese),
                 lines=-(-len(chinese.strip()) // PUSH_CHARS))


@app.post("/b/{board}/{article_id}/send")
async def comment_send(request: Request, board: str, article_id: str, chinese: str = Form(...), english: str = Form(""),
                       kind: str = Form("push")):
    _check_board(board)
    _check_article(article_id)
    if kind not in ptt_send.KINDS:
        raise HTTPException(400, "Bad comment type")
    if not ptt_send.login_ready():
        raise HTTPException(400, "PTT login is not set, so nothing was sent")
    problem = _send_problem(chinese)
    if problem:
        return _page(request, "preview.html", board=board, article_id=article_id, mode="comment",
                     english=english, chinese=chinese, back="", kind=kind, problem=problem, lines=0)
    result = await ptt_send.send_comment(board, article_id, kind, english, chinese.strip())
    return RedirectResponse(f"/b/{quote(board)}/{article_id}?notice={quote(result)}", status_code=303)


@app.get("/sent", response_class=HTMLResponse)
async def sent(request: Request):
    return _page(request, "sent.html", rows=ptt_send.history())
