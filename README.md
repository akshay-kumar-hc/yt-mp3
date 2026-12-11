# yt-mp3

A static HTML page, backed by a small local Python server, that converts YouTube links, or a whole playlist, to MP3 and saves them into a folder you choose.

A page that is purely static can't do this alone. Browsers block cross-site requests to YouTube and can't run `yt-dlp` or `ffmpeg`. So the work is split in two:

| File | Role |
| --- | --- |
| [`index.html`](index.html) | The page: links box, **Choose folder** button, **Download MP3** button, progress list. |
| [`server.py`](server.py) | Local helper (standard library + `yt-dlp`). Serves the page and does the download and MP3 conversion. |
| [`run.sh`](run.sh) | Starts, stops and checks the server in the background (macOS and Linux). |

## Requirements

- Python 3.11 or later (the current `yt-dlp` requires it; on older Python, pip installs an outdated `yt-dlp` that fails against YouTube)
- [`yt-dlp`](https://github.com/yt-dlp/yt-dlp)
- [`ffmpeg`](https://ffmpeg.org/) on your `PATH` (needed for the MP3 conversion)
- Chrome or Edge if you want to pick the save folder (see [Browser support](#browser-support))

## Setup

```bash
git clone git@github.com:akshay-kumar-hc/yt-mp3.git
cd yt-mp3
pip install -r requirements.txt
```

Install `ffmpeg`:

```bash
brew install ffmpeg          # macOS (Homebrew)
sudo apt install ffmpeg      # Debian / Ubuntu
winget install ffmpeg        # Windows
```

## Usage

Start the server in the background. It keeps running after you close the terminal:

```bash
./run.sh            # same as ./run.sh start; prints the link to open
./run.sh status     # is it running? prints the link again
./run.sh stop
./run.sh restart
```

`run.sh` uses `.venv/bin/python` if it exists, otherwise `python3`. It checks for Python 3.11, `yt-dlp` and `ffmpeg` before starting. The log is written to `server.log`, which holds the access token, so it is created readable by you only and is ignored by git.

To run it in the foreground instead (stops when you press `Ctrl+C` or close the terminal):

```bash
python3 server.py
```

1. The server prints a link like `http://127.0.0.1:8000/?k=...`. The `k=` part is a random token created on every start. Without it the page and the converter refuse to work. Open that link. Don't open `index.html` by double-clicking it, because the page needs the server.
2. Paste links, one per line (up to 10): `youtube.com/watch?v=...`, `youtu.be/...`, `/shorts/...`, or a playlist link `youtube.com/playlist?list=...`.
3. Click **Choose folder** and pick where the MP3 files should be saved.
4. Click **Download MP3**. The page converts the videos one after another and lists each file as it is saved.

Details:

- A batch converts at most 10 videos in total. If a playlist has more, the first 10 are used and the page says so.
- A link to a single video that also has `&list=...` in it is treated as that one video, not the playlist. Use the `playlist?list=` link for a whole playlist.
- Duplicate videos are converted once. Two videos with the same title get names like `Title (2).mp3`.
- If one video fails, the others still go ahead and the failure is listed.
- If the server is busy, the page waits and retries by itself.

## How it works

1. The page posts your links to `POST /expand`. The server checks every link, reads playlists with `yt-dlp` (titles only, nothing downloaded), removes duplicates, caps the list at 10 and returns video IDs.
2. For each ID the page posts to `POST /convert`, with the token in a header. The server rebuilds a clean YouTube URL from the ID and runs `yt-dlp` in a separate process with size, duration and time limits. `ffmpeg` converts the audio to 192 kbps MP3 in a temporary directory, which is deleted afterwards.
3. The page writes each file into the chosen folder through the browser's File System Access API. If no folder was chosen, it triggers a normal browser download for each file.

## Security

The server is built to be safe to run on your own computer: it listens on `127.0.0.1` only, requires a per-run token, accepts only YouTube video and playlist links, limits request size, rate, batch size and duration, and serves the page under a strict Content-Security-Policy. See [`SECURITY.md`](SECURITY.md) for the full list, what it doesn't protect against, and how to report a problem.

Don't expose it to a network or the internet.

## Tests

```bash
python3 -m unittest -v
```

The tests start the real server and check the security protections and the batch and playlist handling. They don't need the network or `ffmpeg`.

## Browser support

| Browser | Save to chosen folder | Default download folder |
| --- | --- | --- |
| Chrome, Edge | Yes | Yes |
| Firefox, Safari | No (no directory picker) | Yes |

## Configuration

Edit the constants at the top of [`server.py`](server.py):

- `HOST`, `PORT`: address the server binds to (default `127.0.0.1:8000`). `HOST` must stay a loopback address, or the server refuses to start.
- `MAX_BATCH`: videos per submit (default 10). If you raise it, also raise `MAX_LINKS` in `index.html` and `MAX_BODY_BYTES`.
- `MAX_PLAYLISTS`, `MAX_EXPANDS_PER_MINUTE`: playlists per submit (default 3) and playlist lookups per minute (default 5).
- `MAX_DURATION_SECONDS`: longest video accepted (default 1 hour).
- `MAX_REQUESTS_PER_MINUTE`, `CONVERT_TIMEOUT_SECONDS`, `MAX_DOWNLOAD_BYTES`, `MAX_MP3_BYTES`: other limits.
- `--audio-quality` in `build_command()`: MP3 bitrate (default `192K`).

## Limitations

- Only YouTube video and playlist links work. Channels, other sites and playlists you can't see without signing in are rejected.
- Videos are converted one at a time, so a batch of 10 takes about 10 conversions' worth of time.
- Live streams and videos longer than 1 hour are rejected.
- Each run creates a new token, so an old link stops working when you restart the server.
- `run.sh` supports macOS and Linux. On Windows, run `python server.py` directly.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ModuleNotFoundError: No module named 'yt_dlp'` | Run `pip install -r requirements.txt`. |
| Every conversion ends with "Could not convert this video" | Check that `ffmpeg` is installed and on your `PATH` (`ffmpeg -version`). The terminal log shows the detail. |
| Downloads suddenly start failing | YouTube changes often. Run `pip install -U yt-dlp`. |
| "Folder selection needs Chrome or Edge" | Use Chrome or Edge, or skip the picker to use your default download folder. |
| Port already in use | Change `PORT` in `server.py`. |
| "Open the link printed in the terminal" | You opened the page without the token. Use the full link printed when the server started. |
| "Forbidden" after restarting the server | The token changed. Use the new link from the terminal. |
| "Link 2 is not a YouTube video or playlist link." | Use a `youtube.com/watch?v=...`, `youtu.be/...`, `/shorts/...` or `youtube.com/playlist?list=...` link, one per line. |
| "Too many requests" or "Another conversion is running" | The page waits and retries by itself. If it gives up, wait a minute and click again. |
| "Could not convert this video" for one video in a batch | YouTube sometimes refuses a request for a moment (for example HTTP 403). Run that video again on its own. If it keeps failing, the video may be too long, live, private or region-locked, or `yt-dlp` is out of date. The terminal log or `server.log` shows the detail. |
| "Could not read this playlist" | The playlist is private or unavailable, or YouTube refused the request. Try again later. |
| `./run.sh` says `ffmpeg is missing` | Install it (`brew install ffmpeg`). If it is installed, make sure it is in `/opt/homebrew/bin` or `/usr/local/bin`, or on your `PATH`. |

## License

[MIT](LICENSE)

## Legal

Only download content you own, are licensed to use, or that is in the public domain. Downloading from YouTube may violate its Terms of Service or copyright law. You are responsible for how you use this tool.
