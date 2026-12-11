# yt-mp3

A static HTML page, backed by a small local Python server, that converts a YouTube link to MP3 and saves it into a folder you choose.

A page that is purely static can't do this alone. Browsers block cross-site requests to YouTube and can't run `yt-dlp` or `ffmpeg`. So the work is split in two:

| File | Role |
| --- | --- |
| [`index.html`](index.html) | The page: link box, **Choose folder** button, **Download MP3** button. |
| [`server.py`](server.py) | Local helper (standard library + `yt-dlp`). Serves the page and does the download and MP3 conversion. |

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

```bash
python3 server.py
```

1. The server prints a link like `http://127.0.0.1:8000/?k=...` and tries to open it in your browser. The `k=` part is a random token created on every start. Without it the page and the converter refuse to work. Don't open `index.html` by double-clicking it, because the page needs the server.
2. Paste a link to a single YouTube video (`youtube.com/watch?v=...`, `youtu.be/...`, `/shorts/...`).
3. Click **Choose folder** and pick where the MP3 should be saved.
4. Click **Download MP3**.

## How it works

1. The page posts the link to `POST /convert` on the local server, with the token in a header.
2. The server extracts the video ID, rebuilds a clean YouTube URL from it, and runs `yt-dlp` in a separate process with size, duration and time limits. `ffmpeg` converts the audio to 192 kbps MP3 in a temporary directory, which is deleted afterwards.
3. The page writes the file into the chosen folder through the browser's File System Access API. If no folder was chosen, it triggers a normal browser download.

## Security

The server is built to be safe to run on your own computer: it listens on `127.0.0.1` only, requires a per-run token, accepts only YouTube video links, limits request size, rate and duration, and serves the page under a strict Content-Security-Policy. See [`SECURITY.md`](SECURITY.md) for the full list, what it doesn't protect against, and how to report a problem.

Don't expose it to a network or the internet.

## Tests

```bash
python3 -m unittest -v
```

The tests start the real server and check the security protections. They don't need the network or `ffmpeg`.

## Browser support

| Browser | Save to chosen folder | Default download folder |
| --- | --- | --- |
| Chrome, Edge | Yes | Yes |
| Firefox, Safari | No (no directory picker) | Yes |

## Configuration

Edit the constants at the top of [`server.py`](server.py):

- `HOST`, `PORT`: address the server binds to (default `127.0.0.1:8000`). `HOST` must stay a loopback address, or the server refuses to start.
- `MAX_DURATION_SECONDS`: longest video accepted (default 1 hour).
- `MAX_REQUESTS_PER_MINUTE`, `CONVERT_TIMEOUT_SECONDS`, `MAX_DOWNLOAD_BYTES`, `MAX_MP3_BYTES`: other limits.
- `--audio-quality` in `build_command()`: MP3 bitrate (default `192K`).

## Limitations

- One video at a time. Playlists, channels and non-YouTube sites are rejected.
- Live streams and videos longer than 1 hour are rejected.
- Each run creates a new token, so an old link stops working when you restart the server.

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
| "Enter a link to a single YouTube video." | Use a `youtube.com/watch?v=...`, `youtu.be/...` or `/shorts/...` link. |
| "Too many requests" or "Another conversion is running" | Wait for the current conversion or a minute, then retry. |
| "Could not convert this video" | The video may be too long, live, private or region-locked, or `yt-dlp` is out of date. Check the terminal log. |

## Legal

Only download content you own, are licensed to use, or that is in the public domain. Downloading from YouTube may violate its Terms of Service or copyright law. You are responsible for how you use this tool.
