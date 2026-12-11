# yt-mp3

A static HTML page, backed by a small local Python server, that converts a YouTube link to MP3 and saves it into a folder you choose.

A page that is purely static can't do this alone. Browsers block cross-site requests to YouTube and can't run `yt-dlp` or `ffmpeg`. So the work is split in two:

| File | Role |
| --- | --- |
| [`index.html`](index.html) | The page: link box, **Choose folder** button, **Download MP3** button. |
| [`server.py`](server.py) | Local helper (standard library + `yt-dlp`). Serves the page and does the download and MP3 conversion. |

## Requirements

- Python 3.8 or later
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

1. Open http://127.0.0.1:8000. Don't open `index.html` by double-clicking it, because the page needs the server.
2. Paste a YouTube link.
3. Click **Choose folder** and pick where the MP3 should be saved.
4. Click **Download MP3**.

## How it works

1. The page posts the link to `POST /convert` on the local server.
2. The server downloads the best audio stream with `yt-dlp`, converts it to 192 kbps MP3 with `ffmpeg` in a temporary directory, and returns the file.
3. The page writes the file into the chosen folder through the browser's File System Access API. If no folder was chosen, it triggers a normal browser download.

The server listens on `127.0.0.1` only, so it isn't reachable from other machines.

## Browser support

| Browser | Save to chosen folder | Default download folder |
| --- | --- | --- |
| Chrome, Edge | Yes | Yes |
| Firefox, Safari | No (no directory picker) | Yes |

## Configuration

Edit the constants at the top of [`server.py`](server.py):

- `HOST`, `PORT`: address the server binds to (default `127.0.0.1:8000`).
- `preferredquality` in `to_mp3()`: MP3 bitrate in kbps (default `192`).

## Limitations

- One video at a time. Playlists are ignored (`noplaylist` is set).
- The whole MP3 is held in memory while it's sent, so very long videos use more memory.
- The server handles requests without authentication. Keep it bound to `127.0.0.1`.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ModuleNotFoundError: No module named 'yt_dlp'` | Run `pip install -r requirements.txt`. |
| `ffprobe/ffmpeg not found` error in the page | Install `ffmpeg` and make sure it's on your `PATH`. |
| Downloads suddenly start failing | YouTube changes often. Run `pip install -U yt-dlp`. |
| "Folder selection needs Chrome or Edge" | Use Chrome or Edge, or skip the picker to use your default download folder. |
| Port already in use | Change `PORT` in `server.py`. |

## Legal

Only download content you own, are licensed to use, or that is in the public domain. Downloading from YouTube may violate its Terms of Service or copyright law. You are responsible for how you use this tool.
