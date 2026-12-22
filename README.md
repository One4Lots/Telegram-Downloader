# tgdl — fast Telegram downloads for Termux

**tgdl is an unofficial client. It uses the Telegram API through your own
account, like one more of your devices. It is not made by Telegram.**

It downloads videos and files from channels, groups and private chats at
full speed — no need to open (play) a video first, no 10 MB chunks through a
single connection, and half-finished downloads resume instead of starting
over. It is built for a phone running [Termux](https://termux.dev), and also
runs on Linux and macOS.

## Why downloads in the Telegram app are slow

Three separate throttles stack up:

1. **You must tap play.** The app only starts fetching a video or file after
   you open the post, so big files in a channel sit there until you visit
   each one.
2. **Few parallel streams.** Telegram's own Android app downloads a file over
   2 connections for free accounts (8 for Premium accounts), each with at
   most about 2 MB in flight. One request at a time means most of the time is
   spent waiting for round trips, not receiving bytes.
3. **Slow decryption on Termux.** Every byte is AES-encrypted. The usual
   Telethon crypto helpers need a compiled extension (no ready-made Android
   build) or look OpenSSL up in a way that fails on Termux, silently dropping
   to pure Python at well under 1 MB/s. No internet connection can beat that.

tgdl removes all three:

- **Parallel connections to the file's data centre** — 8 by default (1–16
  configurable), each with up to four 512 KB requests in flight, matching the
  limits Telegram's desktop app uses. Files often live on a different data
  centre than your chat; tgdl logs into that centre (on the media-only
  addresses first) and downloads from there. Several files at once share the
  same pool.
- **Requests are kept pipelined**, sized to about 1.5 s of traffic, so a
  dropped connection wastes seconds of data, not minutes. What Telegram
  answers with `FLOOD_WAIT` pauses everything for exactly as long as asked,
  then continues at half pace — automatically.
- **Fast AES with nothing to compile.** tgdl finds the libcrypto already
  linked into Python's `ssl` module and hands it to Telethon (verified
  against known test vectors before use). That measures ~65 MB/s in testing
  — over 100× the pure-Python fallback. `tgdl doctor` prints your phone's
  actual number.
- **Resumable to the chunk.** Bytes land in a sparse `.part` file under
  `Download/Telegram/.tgdl/` with a map of finished 512 KB chunks. Ctrl+C,
  a dead battery or a tunnel costs at most a few seconds of re-download.
  Run the same command again and it continues.
- **Expired file references and data-centre migrations** are handled
  invisibly: tgdl re-reads the post for fresh access instead of failing.

## Install (Termux)

You need an **API ID** and **API hash** from
<https://my.telegram.org> → *API development tools* (create an app; one
per phone number). You'll enter them once, at `tgdl login`.

```bash
pkg update
pkg install python python-pip git
termux-setup-storage      # tap Allow — this lets tgdl save to Download/
git clone -b arena/e1d6c92f-telegram-downloader https://github.com/One4Lots/Telegram-Downloader.git
cd Telegram-Downloader
pip install .
tgdl login
```

That's it — no compiler needed. The only dependencies are Telethon, Rich
and python-socks, all pure Python.

Optional but recommended: install the **Termux:API** app (Play Store or
F-Droid) plus `pkg install termux-api`. Then tgdl can hold a wake-lock so
Android doesn't sleep through a long download with the screen off, post a
"Download finished" notification, and register photos/videos with the
gallery scanner so they show up in your gallery apps. Without it, tgdl
still works; it just can't do those three things. `tgdl doctor` doesn't
require it either.

### Requirements

- Python ≥ 3.11 (Termux ships 3.14)
- Your own Telegram account, and the API ID/hash above
- Internet. If Telegram is blocked on your network, set a proxy (below).

## First login

```bash
tgdl login
```

tgdl asks for your phone number (with country code), then the code
Telegram sends — it arrives in the Telegram app, in the chat called
"Telegram". If you have two-step verification, it asks for that password
too (typed hidden). Your session is then stored in `~/.config/tgdl/`
(directory `0700`, login file `0600`).

> **Treat `~/.config/tgdl/account` like your password.** Anyone who has
> that file has your account. Never share it, never commit it (it is in
> this repo's `.gitignore`).
>
> **One thing to know:** Telegram puts accounts that sign in through
> unofficial API clients "under observation". Normal downloading is fine,
> but flooding, spam or faked counters can get an account permanently
> banned. tgdl deliberately stays inside the same parallel limits as
> Telegram's desktop app and obeys every flood-wait it is given. If a ban
> ever hit an account that broke no rules, Telegram's recovery address is
> recover@telegram.org.

`tgdl logout` ends the login on Telegram's side (the device disappears
from Settings › Devices) and deletes the local session.

## Usage

```bash
tgdl https://t.me/channel/123        # one post — a whole album if it is one
tgdl https://t.me/channel/10-50      # every post from 10 to 50
tgdl @channel                        # all videos and files of a channel
tgdl @channel --pick                 # list them, choose by number (1 = newest)
tgdl Family Group -t photo -n 20     # 20 newest photos of your "Family Group" chat
tgdl                                 # asks what you want
```

`tgdl` with no arguments works like the download command. Paste a link or
type part of a chat's name. Links work in every form Telegram produces:
`t.me/name/123`, `t.me/c/1234567890/55`, ranges (`55/100-200?single`),
comment links (`…/12?comment=99` or `…/123/456`), topic links in forum
groups, `tg://resolve?domain=…&post=…`, invite links
(`t.me/+…`, `t.me/joinchat/…`), plain `@username`, or a bare numeric id
from `tgdl chats`. For chats you are in, part of the title is enough —
if it matches several, tgdl lists them and asks.

Files are saved to `~/storage/shared/Download/Telegram/<chat name>/`
(so your file manager and gallery apps see them), never overwriting an
existing file — duplicates get `name (123).mp4` style suffixes. Files you
already downloaded are recognised and skipped; add `--again` to fetch
ones you deleted since.

### Which files

For a whole chat, only **videos** and **files** are included by default
(most channels post films "as a file"). Options:

| Option | Meaning |
|---|---|
| `-t video,file,audio,photo,voice,gif` | only these types (`-t all` for everything) |
| `-n 20` / `--newest 20` | only the 20 newest matching files |
| `-s TEXT` / `--search TEXT` | only posts containing TEXT |
| `--since 2026-12-01` or `--since 7d` | not older than this |
| `--until 2026-12-31` | up to and including this day |
| `--min-size 10M`, `--max-size 1.5G` | size limits (`K`, `M`, `G` suffixes) |
| `-a` / `--again` | also re-download files you deleted since |

### How it runs

| Option | Meaning |
|---|---|
| `-p` / `--pick` | show the list, download only the numbers you type (`1`, `2,5-9`, `all`) |
| `-l` / `--list` | show the files, download nothing |
| `-o FOLDER` / `--out FOLDER` | save under this folder instead |
| `-y` / `--yes` | don't ask before a large download |

Before a whole-chat download tgdl confirms the count and total size (and
warns if it won't fit). During the download it shows live progress per
file and the overall speed; big files run one at a time until the
remaining ones are small enough to overlap so the connections never idle.

### Other commands

```bash
tgdl chats [WORDS]     # list your chats (optionally only matching WORDS)
tgdl config            # show settings
tgdl config connections 16
tgdl config download_dir ~/storage/shared/Download/Movies
tgdl config proxy socks5://127.0.0.1:1080
tgdl doctor            # check-up: crypto speed, storage, login, ping
```

Settings: `connections` (1–16, default 8), `download_dir` (empty = the
phone's Download/Telegram), `proxy` (empty = none). Proxies accept
`socks4://`, `socks5://`, `http://` (with optional user:pass), shared
`t.me/socks?server=…` links, and MTProto proxies via
`tg://proxy?server=…&port=…&secret=…` — except fake-TLS (`ee…`) secrets,
which Telethon cannot speak; use a `dd…` secret or SOCKS5.

## Things tgdl refuses, on purpose

Printed with the reason, never silently downloaded:

- **Self-destructing media** — Telegram's API terms forbid keeping it.
- **Paid media** (Stars) — tgdl has no way to pay, and shouldn't pretend.
- **Chats and posts that forbid saving** (`noforwards`) — Telegram's own
  apps refuse these too.
- **Files Telegram only serves through a CDN** — reported, not chased.
- If a post is edited so its file changes mid-download, that file stops
  with an explanation; everything else continues.

## Free vs Premium accounts

Telegram itself limits free accounts: after a large amount of downloading
it answers with `FLOOD_PREMIUM_WAIT` — "wait N seconds". tgdl obeys,
halves its pace, and carries on by itself; for very long pauses it stops
cleanly with "run the same command later" (nothing is lost — the partial
file is kept). Premium lifts that server-side limit, which is separate
from how many connections tgdl opens. Flood waits are Telegram's speed
limit being enforced, not a tgdl bug — `tgdl doctor` will tell you
whether you are on a free account.

## Troubleshooting

- **`tgdl doctor`** first. It reports: AES decryption speed (the classic
  silent killer), where files go and free space, storage permission,
  login state, and how fast Telegram answers.
- **"Not enough free space"** — free space or pick `--out`/`download_dir`.
  Finished chunks are kept either way.
- **"Telegram has ended this login"** — run `tgdl login` again (e.g.
  after removing the device in Telegram's settings).
- **Slow despite doctor looking fine** — try `tgdl config connections 16`
  (watch for flood waits; more is not always better), check your network,
  or accept Telegram's free-account pacing. Note the screen-off case:
  without the Termux:API wake-lock, Android may throttle Wi-Fi.
- **Logs** — `~/.config/tgdl/tgdl.log` (rotated). For a bug report that's
  the file to attach. **Never** attach `~/.config/tgdl/account` (it _is_
  your login) or `config.json` (it contains your API hash).
- **Public channels you haven't joined:** tgdl can read them by `@name`;
  private chats must be ones you are a member of (join via the invite
  link in Telegram first, then tgdl can use it).

## Known limitations

- **Sponsored messages:** condition 3.3 of Telegram's API terms expects
  apps that expose channel content to support official sponsored
  messages. tgdl does not show them — if you distribute tgdl, that gap
  is yours to close or weigh.
- No streaming playback, no uploading, no message sending — tgdl only
  fetches files. No bot API: it acts as your account, so private chats
  and comment sections work.
- Tests simulate Telegram's answers (lost connections, flood waits,
  expired references, data-centre moves) but nothing here has run against
  live Telegram from a phone yet — `tgdl doctor` plus a first small
  download is the real smoke test.

## For developers

```bash
pip install -e '.[dev]'
pytest            # 67 tests: links, naming, crypto vectors, partial
                  # resume, pool retries, engine renewal/migration,
                  # finder albums/topics/comments, batch planning
ruff check src tests
```

Layout (`src/tgdl/`): `cli.py` (arguments, commands), `login.py`,
`account.py` (main connection; `ask()` retries reads through network
trouble), `finder.py` (chats → files), `links.py`, `media.py`,
`engine.py` (resumable per-file download), `pool.py` (many connections
to one data centre — the only module using Telethon internals, pinned to
Telethon 1.46's private sender API), `partial.py`, `batch.py` (queue +
already-downloaded detection), `display.py`, `history.py`, `config.py`,
`crypto.py`, `termux.py`, `doctor.py`, `ui.py`, `naming.py`, `proxy.py`,
`errors.py`.
