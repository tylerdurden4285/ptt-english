"""Offline checks: no PTT requests and no model calls. Run: python tests/check_basics.py"""
import asyncio
import base64
import os
import sys
import tempfile

os.environ.update(
    LLM_BASE_URL="http://127.0.0.1:9/v1", LLM_API_KEY="test", READ_MODEL="read-model", FALLBACK_MODEL="second-model",
    DB_PATH=os.path.join(tempfile.mkdtemp(), "check.db"), TRUSTED_CLIENTS="testclient", TRUSTED_HOSTS="testserver", APP_PASSWORD="", PTT_ID="",
)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.chdir(os.path.join(os.path.dirname(__file__), "..", "app"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import ptt_web  # noqa: E402
import store  # noqa: E402
import translate  # noqa: E402

checks = []


def check(fn):
    checks.append(fn)
    return fn


@check
def board_and_article_names():
    for good in ("Gossiping", "S.H.E", "C_Chat", "H-GAME"):
        assert ptt_web.BOARD_RE.fullmatch(good), good
    for bad in ("", "..", ".hidden", "a/b", "Gossiping\n", "x" * 21):
        assert not ptt_web.BOARD_RE.fullmatch(bad), repr(bad)
    assert ptt_web.ARTICLE_RE.fullmatch("M.1700000000.A.1F3")
    assert not ptt_web.ARTICLE_RE.fullmatch("M.1700000000.A.1F3\n")
    assert not ptt_web.ARTICLE_RE.fullmatch("../etc")


@check
def refusals_are_recognised():
    assert translate._is_refusal("I can't translate this one. I'm happy to translate other posts.")
    assert translate._is_refusal(translate.DECLINED)
    assert not translate._is_refusal("I can't believe the weather today")
    assert not translate._is_refusal("Sorry, I was late to the party")


@check
def declined_text_is_retried_and_never_saved():
    calls = []

    async def fake(model, system, user, note=""):
        calls.append(model)
        return "I cannot translate this." if model == "read-model" else "second model's English"

    translate._chat = fake
    assert asyncio.run(translate.to_english("第一段")) == "second model's English"
    assert calls == ["read-model", "second-model"]
    assert translate.cached("第一段") == "second model's English"

    async def both_decline(model, system, user, note=""):
        return translate.DECLINED

    translate._chat = both_decline
    try:
        asyncio.run(translate.to_english("第二段"))
        raise AssertionError("expected Declined")
    except translate.Declined:
        pass
    assert translate.cached("第二段") is None
    assert asyncio.run(translate.many_to_english(["第二段", ""])) == [None, ""]


@check
def pre_send_checks():
    assert main._send_problem("  ")
    assert main._send_problem("內文", "這是一個非常非常非常非常非常非常非常非常長的標題超過限制了")
    assert main._send_problem("內文", " ")
    assert main._send_problem("內文", "短標題") is None
    assert main._send_problem("留言") is None


@check
def own_categories_round_trip():
    cat = store.cat_create("Check")
    store.cat_add(cat, "Gossiping")
    store.cat_add(cat, "Gossiping")
    assert store.my_cat(cat)["boards"] == ["Gossiping"]
    assert cat in store.cats_of("gossiping")
    store.cat_rename(cat, "Renamed")
    assert store.my_cat(cat)["name"] == "Renamed"
    store.cat_delete(cat)
    assert store.my_cat(cat) is None and not store.cats_of("Gossiping")


@check
def writes_from_other_sites_are_refused():
    client = TestClient(main.app, follow_redirects=False)
    assert client.get("/health").status_code == 200
    assert client.post("/my/Gossiping", data={"back": "/"}).status_code == 403
    cross = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
    assert client.post("/my/Gossiping", data={"back": "/"}, headers=cross).status_code == 403
    same = {"Sec-Fetch-Site": "same-origin"}
    reply = client.post("/my/Gossiping", data={"back": "/\\evil.example"}, headers=same)
    assert reply.status_code == 303 and reply.headers["location"] == "/"
    client.post("/my/Gossiping", data={"back": "/"}, headers=same)  # undo the save
    assert client.post("/b/Gossiping/M.1.A.ABC/send", data={"chinese": "x"}, headers=same).status_code == 400


@check
def unknown_clients_are_refused():
    main.TRUSTED_CLIENTS.discard("testclient")
    try:
        assert TestClient(main.app).get("/health").status_code == 403
    finally:
        main.TRUSTED_CLIENTS.add("testclient")


@check
def unknown_host_names_are_refused():
    client = TestClient(main.app)
    assert client.get("/health", headers={"Host": "evil.example:8981"}).status_code == 403
    assert client.get("/health", headers={"Host": "localhost:8981"}).status_code == 200
    assert client.get("/health", headers={"Host": "127.0.0.1"}).status_code == 200


@check
def sign_in_when_a_password_is_set():
    main.APP_PASSWORD = "s3cret"
    try:
        client = TestClient(main.app)
        assert client.get("/sent").status_code == 401
        assert client.get("/health").status_code == 200
        token = base64.b64encode(b"ptt:s3cret").decode()
        assert client.get("/sent", headers={"Authorization": f"Basic {token}"}).status_code == 200
        odd = base64.b64encode("ptt:密碼".encode()).decode()
        assert client.get("/sent", headers={"Authorization": f"Basic {odd}"}).status_code == 401
        wrong = base64.b64encode(b"ptt:nope").decode()
        assert client.get("/sent", headers={"Authorization": f"Basic {wrong}"}).status_code == 401
    finally:
        main.APP_PASSWORD = ""


@check
def security_headers():
    headers = TestClient(main.app).get("/sent").headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"


if __name__ == "__main__":
    failed = 0
    for fn in checks:
        try:
            fn()
            print("ok  ", fn.__name__)
        except Exception as exc:  # report every failing check, then exit non-zero
            failed += 1
            print("FAIL", fn.__name__, "-", repr(exc))
    sys.exit(1 if failed else 0)
