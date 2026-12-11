"""Local helper for index.html: serves the page and converts a YouTube video to MP3.

Run:  python3 server.py   (it prints, and opens, a one-time link)
Needs: pip install -r requirements.txt   and   ffmpeg on PATH

Security model (see SECURITY.md): the server only listens on loopback, requires a
random per-run token, validates Host/Origin, accepts only YouTube video and playlist
IDs, runs yt-dlp in a killable subprocess with size/duration/time limits, and serves
the page with a strict Content-Security-Policy.
"""
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

HERE = Path(__file__).resolve().parent
HOST, PORT = "127.0.0.1", 8000

MAX_BODY_BYTES = 4096             # largest accepted request body
MAX_URL_CHARS = 200               # longest accepted link
MAX_CONNECTIONS = 16              # simultaneous open connections
MAX_REQUESTS_PER_MINUTE = 10      # conversions per rolling minute
MAX_DURATION_SECONDS = 3600       # reject videos longer than this (and live streams)
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_MP3_BYTES = 150 * 1024 * 1024
CONVERT_TIMEOUT_SECONDS = 300     # hard limit for download + conversion
CLIENT_TIMEOUT_SECONDS = 15       # drop clients that stall (slowloris)
MAX_BATCH = 10                    # links per submit, and videos converted per submit
MAX_PLAYLISTS = 3                 # playlists read per submit
MAX_EXPANDS_PER_MINUTE = 5        # playlist lookups per rolling minute
EXPAND_TIMEOUT_SECONDS = 60       # hard limit for reading one playlist

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{13,64}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
BAD_LINK = "Enter a link to a single YouTube video."
BAD_TARGET = "Enter a link to a YouTube video or playlist."

log = logging.getLogger("yt-mp3")


class ConvertError(Exception):
    """Raised with a message that is safe to show to the user."""


class ClientGone(Exception):
    """The browser closed the connection (tab closed, page refreshed) mid-conversion."""


class InputError(ValueError):
    """The request is invalid. The message is fixed text that is safe to show."""


class HttpError(Exception):
    """Stops request handling with a specific status and a safe message."""

    def __init__(self, code, message, extra=None):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra


# --------------------------------------------------------------------------- input


def _parse_link(raw):
    """Check that raw is a plain https link; return its parts or raise InputError."""
    if not isinstance(raw, str):
        raise InputError(BAD_LINK)
    raw = raw.strip()
    if not raw or len(raw) > MAX_URL_CHARS or not raw.isascii():
        raise InputError(BAD_LINK)
    if any(ord(c) <= 32 or ord(c) == 127 for c in raw):
        raise InputError(BAD_LINK)
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise InputError(BAD_LINK) from None
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        raise InputError(BAD_LINK)
    return parts


def _video_id_from(parts) -> str:
    host = parts.hostname or ""
    segments = parts.path.strip("/").split("/")
    if host == "youtu.be" and len(segments) == 1:
        candidate = segments[0]
    elif host in YOUTUBE_HOSTS and parts.path == "/watch":
        candidate = parse_qs(parts.query).get("v", [""])[0]
    elif host in YOUTUBE_HOSTS and len(segments) == 2 and segments[0] in {"shorts", "embed", "live"}:
        candidate = segments[1]
    else:
        raise InputError(BAD_LINK)

    if not VIDEO_ID.fullmatch(candidate):
        raise InputError(BAD_LINK)
    return candidate


def parse_video_id(raw) -> str:
    """Return the 11-character video ID from a YouTube link, or raise InputError.

    Only the ID is kept; the download URL is rebuilt from it, so nothing else in the
    submitted text (other hosts, schemes, query options) can reach yt-dlp.
    """
    return _video_id_from(_parse_link(raw))


def parse_target(raw):
    """Return ("video", id) or ("playlist", id) for a YouTube link, or raise InputError.

    A playlist is only recognised as youtube.com/playlist?list=ID. A watch link that
    also carries a list= parameter stays a single video.
    """
    parts = _parse_link(raw)
    if (parts.hostname or "") in YOUTUBE_HOSTS and parts.path == "/playlist":
        playlist_id = parse_qs(parts.query).get("list", [""])[0]
        if not PLAYLIST_ID.fullmatch(playlist_id):
            raise InputError(BAD_TARGET)
        return "playlist", playlist_id
    return "video", _video_id_from(parts)


def safe_filename(name: str) -> str:
    stem = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', "_", Path(name).stem).strip(" .")
    return (stem or "audio")[:150] + ".mp3"


# ------------------------------------------------------------------------ conversion


def build_command(video_id: str, out_dir: str) -> list:
    # Argument list, never a shell string. "--" ends option parsing, and the URL is
    # rebuilt from a validated ID, so no input can be read as an option.
    return [
        sys.executable, "-m", "yt_dlp",
        "--ignore-config", "--no-cache-dir", "--quiet", "--no-warnings", "--no-progress",
        "--no-playlist", "--no-mtime",
        "--use-extractors", "^youtube$",
        "--match-filters", f"duration <= {MAX_DURATION_SECONDS} & !is_live",
        "--max-filesize", str(MAX_DOWNLOAD_BYTES),
        "--socket-timeout", "15", "--retries", "2", "--fragment-retries", "2",
        "--format", "bestaudio/best",
        "--extract-audio", "--audio-format", "mp3", "--audio-quality", "192K",
        "--paths", out_dir,
        "--output", "%(title).150B.%(ext)s",
        "--", f"https://www.youtube.com/watch?v={video_id}",
    ]


def _kill(proc: subprocess.Popen) -> None:
    if os.name == "posix":
        os.killpg(proc.pid, signal.SIGKILL)  # also stops ffmpeg
    else:
        proc.kill()
    proc.communicate()


_children = set()  # process IDs of running downloaders, so shutdown can stop them
_children_lock = threading.Lock()


def kill_children() -> None:
    """Stop any yt-dlp/ffmpeg process groups that are still running."""
    with _children_lock:
        pids = list(_children)
    for pid in pids:
        try:
            if os.name == "posix":
                os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass


def run_downloader(cmd: list, cwd: str, timeout: float, cancelled=None,
                   failure: str = "Could not convert this video.") -> bytes:
    """Run yt-dlp with limits. Returns what it printed on stdout."""
    # Minimal environment: tokens and other secrets in the parent's environment are
    # not passed to the child process.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    posix = os.name == "posix"
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, start_new_session=posix,
    )
    with _children_lock:
        _children.add(proc.pid)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                out, err = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    _kill(proc)
                    raise ConvertError("The conversion took too long and was stopped.") from None
                if cancelled is not None and cancelled():
                    _kill(proc)
                    raise ClientGone() from None
    finally:
        with _children_lock:
            _children.discard(proc.pid)
    if proc.returncode != 0:
        log.warning("yt-dlp exited with %s: %s", proc.returncode,
                    err.decode("utf-8", "replace")[-500:].replace("\n", " | "))
        raise ConvertError(failure)
    return out


def convert_to_mp3(video_id: str, out_dir: str, cancelled=None) -> Path:
    run_downloader(build_command(video_id, out_dir), out_dir, CONVERT_TIMEOUT_SECONDS, cancelled)
    files = [p for p in Path(out_dir).iterdir()
             if p.suffix == ".mp3" and p.is_file() and not p.is_symlink()]
    if len(files) != 1:
        # yt-dlp skips (exit 0, no file) videos that are too long, live or too large.
        raise ConvertError("Could not convert this video. It may be too long, live, "
                           "private or unavailable.")
    if files[0].stat().st_size > MAX_MP3_BYTES:
        raise ConvertError("The resulting file is too large.")
    return files[0]


def build_expand_command(playlist_id: str) -> list:
    # Same rules as build_command: argument list, "--", URL rebuilt from a validated ID.
    return [
        sys.executable, "-m", "yt_dlp",
        "--ignore-config", "--no-cache-dir", "--quiet", "--no-warnings",
        "--use-extractors", "^youtube:tab$",
        "--flat-playlist", "--playlist-end", str(MAX_BATCH + 1),  # one extra detects "more"
        "--socket-timeout", "15", "--retries", "2",
        "--print", "id",
        "--", f"https://www.youtube.com/playlist?list={playlist_id}",
    ]


def expand_playlist(playlist_id: str, cancelled=None) -> list:
    """Return up to MAX_BATCH + 1 video IDs from a playlist, in order, without duplicates."""
    with tempfile.TemporaryDirectory(prefix="yt-mp3-") as tmp:
        out = run_downloader(build_expand_command(playlist_id), tmp, EXPAND_TIMEOUT_SECONDS,
                             cancelled, failure="Could not read this playlist. It may be private or unavailable.")
    ids = list(dict.fromkeys(line for line in out.decode("ascii", "ignore").split()
                             if VIDEO_ID.fullmatch(line)))
    if not ids:
        raise ConvertError("This playlist is empty or unavailable.")
    return ids[:MAX_BATCH + 1]


# -------------------------------------------------------------------------- server


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, handler, page: str, token: str, convert=convert_to_mp3,
                 rate_limit: int = MAX_REQUESTS_PER_MINUTE, expand=expand_playlist,
                 expand_rate_limit: int = MAX_EXPANDS_PER_MINUTE):
        super().__init__(address, handler)
        port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.allowed_origins = {f"http://{h}" for h in self.allowed_hosts}
        self.page, self.token, self.convert, self.rate_limit = page, token, convert, rate_limit
        self.expand, self.expand_rate_limit = expand, expand_rate_limit
        self.hits, self.expand_hits, self.hits_lock = deque(), deque(), threading.Lock()
        self.busy = threading.Lock()  # one conversion at a time
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):  # too many open connections
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def _limited(self, hits: deque, limit: int) -> bool:
        now = time.monotonic()
        with self.hits_lock:
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= limit:
                return True
            hits.append(now)
            return False

    def rate_limited(self) -> bool:
        return self._limited(self.hits, self.rate_limit)

    def expand_limited(self) -> bool:
        return self._limited(self.expand_hits, self.expand_rate_limit)


class Handler(BaseHTTPRequestHandler):
    server_version = "yt-mp3"
    sys_version = ""
    protocol_version = "HTTP/1.0"
    timeout = CLIENT_TIMEOUT_SECONDS

    def log_message(self, fmt, *args):
        text = (fmt % args).encode("unicode_escape").decode("ascii")
        text = re.sub(r"([?&]k=)[^\s&\"]*", r"\1<redacted>", text)  # never log the token
        log.info("%s %s", self.client_address[0], text)

    # -- responses ---------------------------------------------------------------

    def _headers(self, code, ctype, length, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _send(self, code, body: bytes, ctype="text/plain; charset=utf-8", extra=None):
        self._headers(code, ctype, len(body), extra)
        self.wfile.write(body)

    def _error(self, code, message, extra=None):
        self._send(code, json.dumps({"error": message}).encode(), "application/json", extra)

    # -- request checks ----------------------------------------------------------

    def _trusted(self) -> bool:
        """Loopback peer and an expected Host header (blocks DNS rebinding)."""
        try:
            if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                return False
        except ValueError:
            return False
        return self.headers.get("Host", "") in self.server.allowed_hosts

    def _client_gone(self) -> bool:
        """True once the browser has closed its end of the connection."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _token_ok(self, supplied: str) -> bool:
        return hmac.compare_digest(supplied.encode(), self.server.token.encode())

    # -- methods -----------------------------------------------------------------

    def do_GET(self):
        if not self._trusted():
            return self._send(403, b"Forbidden")
        parts = urlsplit(self.path)
        if not self.path.startswith("/") or parts.path != "/":
            return self._send(404, b"Not found")
        if not self._token_ok(parse_qs(parts.query).get("k", [""])[0]):
            return self._send(403, b"Open the link printed in the terminal where server.py is running.")
        nonce = secrets.token_urlsafe(16)
        html = self.server.page.replace("__NONCE__", nonce).replace("__AUTH_TOKEN__", self.server.token)
        csp = ("default-src 'none'; "
               f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
               "connect-src 'self'; img-src 'none'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")
        self._send(200, html.encode(), "text/html; charset=utf-8", {"Content-Security-Policy": csp})

    def do_POST(self):
        if not self._trusted():
            return self._send(403, b"Forbidden")
        path = urlsplit(self.path).path
        if path not in ("/convert", "/expand"):
            return self._send(404, b"Not found")
        try:
            data = self._read_json()
            if path == "/convert":
                self._convert(data)
            else:
                self._expand(data)
        except HttpError as exc:
            self._error(exc.code, exc.message, exc.extra)
        except InputError as exc:
            self._error(400, str(exc))
        except ConvertError as exc:
            self._error(502, str(exc))
        except (ClientGone, BrokenPipeError, ConnectionResetError, TimeoutError):
            log.info("Client went away")
        except Exception:
            log.exception("Unexpected error")
            self._error(500, "Conversion failed.")

    def _read_json(self):
        # Cross-site requests: no CORS headers are ever sent, the page's own origin
        # is the only one accepted, and a secret header is required.
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.allowed_origins:
            raise HttpError(403, "Forbidden.")
        if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            raise HttpError(403, "Forbidden.")
        if not self._token_ok(self.headers.get("X-Auth-Token", "")):
            raise HttpError(403, "Forbidden.")
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            raise HttpError(415, "Unsupported content type.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(411, "Content-Length is required.") from None
        if not 0 < length <= MAX_BODY_BYTES:
            raise HttpError(413, "Request too large.")
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "Invalid request.") from None

    def _acquire_busy(self, limited) -> None:
        """Apply the rate limit, then take the single-conversion lock."""
        if limited():
            raise HttpError(429, "Too many requests. Wait a minute and try again.", {"Retry-After": "60"})
        if not self.server.busy.acquire(blocking=False):
            raise HttpError(429, "Another conversion is running. Try again when it finishes.",
                            {"Retry-After": "10"})

    def _convert(self, data):
        video_id = parse_video_id(data.get("url") if isinstance(data, dict) else None)
        self._acquire_busy(self.server.rate_limited)
        holding = True  # the lock covers the conversion only, not sending the file
        try:
            log.info("Converting video %s", video_id)
            with tempfile.TemporaryDirectory(prefix="yt-mp3-") as tmp:
                try:
                    mp3 = self.server.convert(video_id, tmp, cancelled=self._client_gone)
                finally:
                    holding = False
                    self.server.busy.release()
                self._stream_file(mp3)
        finally:
            if holding:  # e.g. the temp directory could not be created
                self.server.busy.release()

    def _expand(self, data):
        """Turn up to MAX_BATCH video and playlist links into a capped list of video IDs."""
        urls = data.get("urls") if isinstance(data, dict) else None
        if not isinstance(urls, list) or not 1 <= len(urls) <= MAX_BATCH:
            raise InputError(f"Enter between 1 and {MAX_BATCH} links.")
        targets = []
        for number, raw in enumerate(urls, 1):
            try:
                targets.append(parse_target(raw))
            except InputError:
                raise InputError(f"Link {number} is not a YouTube video or playlist link.") from None
        playlists = list(dict.fromkeys(value for kind, value in targets if kind == "playlist"))
        if len(playlists) > MAX_PLAYLISTS:
            raise InputError(f"Add at most {MAX_PLAYLISTS} playlists at a time.")

        expanded = {}
        if playlists:  # only reading a playlist needs yt-dlp, so only that is limited
            self._acquire_busy(self.server.expand_limited)
            try:
                for playlist_id in playlists:
                    log.info("Reading playlist %s", playlist_id)
                    expanded[playlist_id] = self.server.expand(playlist_id, cancelled=self._client_gone)
            finally:
                self.server.busy.release()

        ids = []
        for kind, value in targets:
            for video_id in ([value] if kind == "video" else expanded[value]):
                if video_id not in ids:
                    ids.append(video_id)
        body = {"ids": ids[:MAX_BATCH], "truncated": len(ids) > MAX_BATCH}
        self._send(200, json.dumps(body).encode(), "application/json")

    def _stream_file(self, path: Path):
        name = safe_filename(path.name)
        self._headers(200, "audio/mpeg", path.stat().st_size, {
            "X-Filename": quote(name),
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        })
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                self.wfile.write(chunk)

    def _not_allowed(self):
        self._send(405, b"Method not allowed", extra={"Allow": "GET, POST"})

    do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if not ipaddress.ip_address(HOST).is_loopback:
        sys.exit("Refusing to listen on a non-loopback address.")
    token = secrets.token_urlsafe(32)
    page = (HERE / "index.html").read_text(encoding="utf-8")
    server = Server((HOST, PORT), Handler, page=page, token=token)
    url = f"http://127.0.0.1:{PORT}/?k={token}"
    print(f"Open this link (valid until you stop the server):\n  {url}", flush=True)
    webbrowser.open(url)

    def stop(*_):
        raise KeyboardInterrupt  # lets "kill" and ./run.sh stop shut down cleanly

    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        kill_children()
        server.server_close()


if __name__ == "__main__":
    main()
