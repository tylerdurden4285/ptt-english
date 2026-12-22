# PTT English

Read [PTT](https://www.ptt.cc), Taiwan's largest forum, in English, and take part in it: write a comment or a post in English and it goes out in Traditional Chinese.

PTT English is a small self-hosted web app for one person. It is not affiliated with PTT.

## What it does

- **Read in English.** Boards, post lists, posts and comments are translated as you open them. Pages appear at once and the English fills in; every translation is saved, so a page you have seen opens instantly.
- **Categories.** PTT has about 13,000 boards and no category feed. The app reads PTT's board list once a day and lets you open a category as one list of its newest posts.
- **Your own categories.** Group any boards into one combined list. Save single boards to your home page.
- **Links and pictures.** Links are clickable; pictures show as thumbnails and open in a lightbox.
- **Post in Chinese.** Write in English. The app shows the Traditional Chinese it will send, plus that Chinese read back in English, and sends nothing until you press **Send to PTT**. You can edit the Chinese first.

## Requirements

- Docker with Compose.
- An API key for any OpenAI-compatible chat completions endpoint (the app sends PTT text there to be translated).
- Optional: a PTT account that has finished registration, for commenting and posting.
- A network that can reach `www.ptt.cc`. For posting, PTT must also accept logins from it.

## Quick start

```sh
git clone <this repository> ptt-english
cd ptt-english
cp .env.example .env      # then fill in LLM_BASE_URL, LLM_API_KEY and READ_MODEL
mkdir -p data && sudo chown 1000:1000 data
docker compose up -d --build
```

Open <http://127.0.0.1:8981>. The Categories page fills in about two minutes after the first start, while the app reads PTT's board list.

## Settings

All settings live in `.env`; see [.env.example](.env.example) for the full list.

| Setting | Needed | What it does |
|---|---|---|
| `LLM_BASE_URL`, `LLM_API_KEY` | yes | The OpenAI-compatible endpoint that translates. |
| `READ_MODEL` | yes | Model for reading (Chinese to English). A small, fast model works. |
| `WRITE_MODEL` | no | Model for your outgoing Chinese. Defaults to `READ_MODEL`; a stronger model handles tone and slang better. |
| `FALLBACK_MODEL` | no | Tried once when `READ_MODEL` declines a text. |
| `PTT_ID`, `PTT_PASSWORD` | no | Your PTT login. Without them the app is read-only. |
| `APP_USER`, `APP_PASSWORD` | no | Turns on a browser sign-in for every page. |
| `TRUSTED_HOSTS` | no | Host names the app answers to besides `localhost` and `127.0.0.1`, such as the name of your reverse proxy or VPN address. |
| `TRUSTED_CLIENTS` | no | Extra client addresses the app answers, such as a reverse proxy container. `*` accepts all and requires `APP_PASSWORD`. |
| `DISPLAY_TZ` | no | Time zone for times on pages. Default `Asia/Taipei`. |
| `PORT` | no | Host port, bound to `127.0.0.1`. Default `8981`. |

## Keep it private

The app can post as your PTT account, so treat it like a logged-in session.

- The compose file publishes the port on `127.0.0.1` only. To use it from other devices, put it behind a VPN or a reverse proxy you control, add that host name to `TRUSTED_HOSTS`, and set `APP_PASSWORD`. Use HTTPS whenever the sign-in crosses a network.
- The app answers only to host names it knows, which stops a web site from reaching it by pointing its own name at your machine.
- Do not expose it to the open internet.
- The app refuses writes that another web site starts in your browser, and refuses other containers on a shared Docker network unless you list them in `TRUSTED_CLIENTS`.
- Your PTT password and API key stay in `.env`, which git ignores.

## Using PTT responsibly

- You are responsible for what you post. The app never posts by itself: a send happens only when the Send button on the preview page is pressed.
- Read a board's rules before posting. Some boards do not allow machine-translated posts, and most have limits on post types and frequency.
- PTT splits a long comment into several lines. If a send fails partway, check the post on PTT before sending again.
- The app reads PTT's public web pages at human pace and reads the board list once a day. Please keep it that way.

## What leaves your machine

- Requests to `www.ptt.cc` (reading) and `ws.ptt.cc` (posting, through the [PyPtt](https://github.com/PyPtt/PyPtt) library).
- The text being translated, sent to the endpoint you set in `LLM_BASE_URL`.
- Pictures in posts load in your browser straight from the sites that host them.

The app has no analytics and no telemetry.

## Development

```sh
python -m venv .venv && .venv/bin/pip install -r app/requirements.txt   # requirements.in lists the direct dependencies
.venv/bin/python tests/check_basics.py        # offline checks, no PTT or model calls

cd app
LLM_BASE_URL=... LLM_API_KEY=... READ_MODEL=... DB_PATH=../data/dev.db TRUSTED_CLIENTS='*' \
  ../.venv/bin/uvicorn main:app --reload --port 8981
```

Layout: `app/main.py` (pages and guards), `app/ptt_web.py` (reading PTT), `app/translate.py` (translation and cache), `app/ptt_send.py` (posting), `app/directory.py` (daily board list), `app/store.py` (saved boards and own categories).

## Limits

- One user. There are no accounts inside the app.
- A model may decline some texts. The page then says so and shows the original Chinese.
- The posting path depends on PyPtt and on PTT's terminal screens, which can change.

## License

[MIT](LICENSE). PyPtt, used for posting, is licensed under LGPL-3.0; the Docker image you build installs it unmodified from PyPI.
