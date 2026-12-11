"""Local helper for index.html: serves the page and converts a YouTube URL to MP3.

Run:  python server.py   then open http://127.0.0.1:8000
Needs: pip install yt-dlp   and   ffmpeg on PATH
"""
import json
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from yt_dlp import YoutubeDL

HERE = Path(__file__).parent
HOST, PORT = "127.0.0.1", 8000


def to_mp3(url: str, out_dir: str) -> Path:
    opts = {
        "format": "bestaudio/best",
        "outtmpl": f"{out_dir}/%(title)s.%(ext)s",
        "noplaylist": True,
        "quiet": True,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    }
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    return next(Path(out_dir).glob("*.mp3"))


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if self.path != "/convert":
            return self._send(404, b"Not found", "text/plain")
        try:
            length = int(self.headers.get("Content-Length", 0))
            url = json.loads(self.rfile.read(length))["url"].strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("Enter a valid http(s) link.")
            with tempfile.TemporaryDirectory() as tmp:
                mp3 = to_mp3(url, tmp)
                self._send(200, mp3.read_bytes(), "audio/mpeg",
                           {"X-Filename": quote(mp3.name)})
        except Exception as e:  # report any failure to the page
            self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")


if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
