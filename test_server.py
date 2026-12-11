"""Security tests for server.py. Run: python3 -m unittest -v   (no network or ffmpeg needed)."""
import http.client
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import server

TOKEN = "test-token-123"
PAGE = "<script nonce=\"__NONCE__\">const TOKEN=\"__AUTH_TOKEN__\";</script>"
GOOD_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def fake_convert(video_id, out_dir, cancelled=None):
    path = Path(out_dir) / "../etc/passwd: evil?.mp3".replace("/", "_")
    path.write_bytes(b"ID3" + video_id.encode())
    return path


class ServerCase(unittest.TestCase):
    convert = staticmethod(fake_convert)
    rate_limit = 100

    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(("127.0.0.1", 0), server.Handler, page=PAGE, token=TOKEN,
                                convert=cls.convert, rate_limit=cls.rate_limit)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def request(self, method="GET", path="/", headers=None, body=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": f"127.0.0.1:{self.port}" if host is None else host}
        hdrs.update(headers or {})
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in hdrs.items():
            conn.putheader(k, v)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def post(self, payload=None, headers=None, raw=None, host=None):
        body = raw if raw is not None else json.dumps(payload).encode()
        hdrs = {"Content-Type": "application/json", "X-Auth-Token": TOKEN}
        hdrs.update(headers or {})
        return self.request("POST", "/convert", hdrs, body, host)


class TestParseVideoId(unittest.TestCase):
    def test_accepts_common_youtube_links(self):
        ok = {
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://youtube.com/watch?v=dQw4w9WgXcQ&t=10s&list=PL1": "dQw4w9WgXcQ",
            "https://m.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://music.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ?si=abc": "dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://www.youtube.com/embed/dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "  https://www.youtube.com/watch?v=dQw4w9WgXcQ  ": "dQw4w9WgXcQ",
        }
        for url, expected in ok.items():
            with self.subTest(url=url):
                self.assertEqual(server.parse_video_id(url), expected)

    def test_rejects_everything_else(self):
        bad = [
            None, 5, [], {}, "", "   ", "dQw4w9WgXcQ", "--exec=id",
            "http://www.youtube.com/watch?v=dQw4w9WgXcQ",              # not https
            "file:///etc/passwd", "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
            "javascript:alert(1)", "data:text/html,hi",
            "https://evil.com/watch?v=dQw4w9WgXcQ",
            "https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
            "https://evil.com/?x=youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com@evil.com/watch?v=dQw4w9WgXcQ",    # userinfo trick
            "https://user:pw@www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com:8080/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=short",                    # bad ID
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ%0a--exec",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ extra",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ\n--exec id",
            "https://www.youtube.com/watch?v=-dQw4w9WgXc;rm",
            "https://www.youtube.com/watch?v=" + "A" * 11 + "A",
            "https://www.youtube.com/playlist?list=PLx",
            "https://www.youtube.com/@channel",
            "https://www.youtube.com/watch",
            "https://youtu.be/",
            "https://youtu.be/dQw4w9WgXcQ/extra",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ" + "&a=b" * 100,  # too long
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ\u202e",
            "https://\u0443outube.com/watch?v=dQw4w9WgXcQ",             # homoglyph
            "https://[::1/watch?v=dQw4w9WgXcQ",
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    server.parse_video_id(url)


class TestBuildCommand(unittest.TestCase):
    def test_no_input_can_become_an_option(self):
        cmd = server.build_command("dQw4w9WgXcQ", "/tmp/out")
        self.assertIsInstance(cmd, list)
        sep = cmd.index("--")
        self.assertEqual(cmd[sep + 1:], ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"])
        for flag in ("--ignore-config", "--no-playlist", "--no-cache-dir"):
            self.assertIn(flag, cmd[:sep])
        self.assertEqual(cmd[cmd.index("--use-extractors") + 1], "^youtube$")
        self.assertIn("duration <= 3600 & !is_live", cmd)
        self.assertNotIn("--exec", cmd)

    def test_safe_filename(self):
        for name in ["../../etc/passwd.mp3", 'a:b*c?"d<e>f|g.mp3', "\x00\x1f.mp3", "...mp3", ".mp3", "x" * 500 + ".mp3"]:
            with self.subTest(name=name):
                out = server.safe_filename(name)
                self.assertTrue(out.endswith(".mp3"))
                self.assertLessEqual(len(out), 154)
                for ch in '/\\:*?"<>|\x00':
                    self.assertNotIn(ch, out)
                self.assertFalse(out.startswith("."))


class TestRunDownloader(unittest.TestCase):
    def test_timeout_kills_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "child-survived"
            child = Path(tmp) / "child.py"
            child.write_text(f"import time\ntime.sleep(2)\nopen({str(marker)!r}, 'w').close()\n")
            parent = Path(tmp) / "parent.py"
            parent.write_text("import subprocess, sys, time\n"
                              f"subprocess.Popen([sys.executable, {str(child)!r}])\n"
                              "time.sleep(60)\n")
            start = time.monotonic()
            with self.assertRaises(server.ConvertError) as ctx:
                server.run_downloader([sys.executable, str(parent)], tmp, timeout=1)
            self.assertIn("too long", str(ctx.exception))  # took the timeout path, not a crash
            self.assertLess(time.monotonic() - start, 5)
            time.sleep(3)
            self.assertFalse(marker.exists(), "grandchild process survived the timeout")

    def test_nonzero_exit_is_a_safe_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(server.ConvertError) as ctx:
                server.run_downloader([sys.executable, "-c", "import sys;sys.stderr.write('SECRET /path');sys.exit(1)"], tmp, 10)
            self.assertNotIn("SECRET", str(ctx.exception))

    def test_environment_is_minimal(self):
        import os
        os.environ["GITHUB_TOKEN"] = "leak-me"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                code = "import os,sys;sys.exit(3 if 'GITHUB_TOKEN' in os.environ else 0)"
                server.run_downloader([sys.executable, "-c", code], tmp, 10)  # raises if leaked
        finally:
            del os.environ["GITHUB_TOKEN"]


class TestAccessControl(ServerCase):
    def test_page_requires_token(self):
        for path in ["/", "/?k=", "/?k=wrong", "/?k=" + TOKEN[:-1], "/?x=" + TOKEN]:
            with self.subTest(path=path):
                resp, _ = self.request("GET", path)
                self.assertEqual(resp.status, 403)

    def test_page_served_with_valid_token_and_strict_headers(self):
        resp, body = self.request("GET", f"/?k={TOKEN}")
        self.assertEqual(resp.status, 200)
        csp = resp.getheader("Content-Security-Policy")
        nonce = csp.split("script-src 'nonce-")[1].split("'")[0]
        self.assertIn(f'nonce="{nonce}"', body.decode())
        self.assertIn(f'TOKEN="{TOKEN}"', body.decode())
        self.assertNotIn("unsafe-inline", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(resp.getheader("Referrer-Policy"), "no-referrer")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertNotIn("Python", resp.getheader("Server"))

    def test_nonce_is_unique_per_response(self):
        nonces = set()
        for _ in range(3):
            resp, _ = self.request("GET", f"/?k={TOKEN}")
            nonces.add(resp.getheader("Content-Security-Policy"))
        self.assertEqual(len(nonces), 3)

    def test_dns_rebinding_host_header_rejected(self):
        for host in ["evil.com", f"evil.com:{self.port}", "127.0.0.1", "127.0.0.1:1", "", f"127.0.0.1:{self.port}.evil.com"]:
            with self.subTest(host=host):
                resp, _ = self.request("GET", f"/?k={TOKEN}", host=host)
                self.assertEqual(resp.status, 403)
                resp, _ = self.post({"url": GOOD_URL}, host=host)
                self.assertEqual(resp.status, 403)

    def test_localhost_host_header_allowed(self):
        resp, _ = self.request("GET", f"/?k={TOKEN}", host=f"localhost:{self.port}")
        self.assertEqual(resp.status, 200)

    def test_no_static_file_serving_or_traversal(self):
        for path in ["/server.py", "/index.html", "/../server.py", "/%2e%2e/server.py", "/etc/passwd", "//etc/passwd",
                     "/.git/config", "/convert"]:
            with self.subTest(path=path):
                resp, body = self.request("GET", path)
                self.assertIn(resp.status, (403, 404, 405))
                self.assertNotIn(b"import ", body)

    def test_only_get_and_post_allowed(self):
        for method in ["PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
            with self.subTest(method=method):
                resp, _ = self.request(method, f"/?k={TOKEN}")
                self.assertEqual(resp.status, 405)

    def test_post_requires_token(self):
        for tok in [None, "", "wrong", TOKEN + "x"]:
            with self.subTest(token=tok):
                hdrs = {"X-Auth-Token": tok} if tok is not None else {}
                conn_hdrs = {"Content-Type": "application/json"}
                conn_hdrs.update(hdrs)
                body = json.dumps({"url": GOOD_URL}).encode()
                resp, _ = self.request("POST", "/convert", conn_hdrs, body)
                self.assertEqual(resp.status, 403)

    def test_cross_site_requests_rejected(self):
        for origin in ["https://evil.com", "http://evil.com", "null", f"http://127.0.0.1:{self.port}.evil.com",
                       f"http://127.0.0.1:{self.port + 1}"]:
            with self.subTest(origin=origin):
                resp, _ = self.post({"url": GOOD_URL}, {"Origin": origin})
                self.assertEqual(resp.status, 403)
        for site in ["cross-site", "same-site", "none"]:
            with self.subTest(site=site):
                resp, _ = self.post({"url": GOOD_URL}, {"Sec-Fetch-Site": site})
                self.assertEqual(resp.status, 403)

    def test_simple_form_post_content_types_rejected(self):
        for ctype in ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", ""]:
            with self.subTest(ctype=ctype):
                resp, _ = self.post({"url": GOOD_URL}, {"Content-Type": ctype})
                self.assertEqual(resp.status, 415)

    def test_no_cors_headers_ever(self):
        resp, _ = self.post({"url": GOOD_URL}, {"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        resp, _ = self.request("OPTIONS", "/convert", {"Origin": "https://evil.com",
                                                       "Access-Control-Request-Method": "POST"})
        self.assertEqual(resp.status, 405)
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))


class TestInputLimits(ServerCase):
    def test_oversized_body_rejected_without_reading_it(self):
        resp, _ = self.post(raw=b"x" * (server.MAX_BODY_BYTES + 1))
        self.assertEqual(resp.status, 413)

    def test_missing_or_bad_content_length(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/convert", skip_host=True)
        for k, v in {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json", "X-Auth-Token": TOKEN}.items():
            conn.putheader(k, v)
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 411)

    def test_malformed_json_and_wrong_shapes(self):
        for raw in [b"{", b"\xff\xfe", b"[]", b"null", b'"str"', b"123", b"{}", b'{"url": 5}', b'{"url": null}',
                    b'{"url": ["' + GOOD_URL.encode() + b'"]}']:
            with self.subTest(raw=raw):
                resp, body = self.post(raw=raw)
                self.assertEqual(resp.status, 400)
                self.assertNotIn(b"Traceback", body)

    def test_hostile_urls_rejected_with_generic_message(self):
        for url in ["file:///etc/passwd", "https://evil.com/x", "--exec=touch /tmp/pwned", GOOD_URL + "\n--exec id"]:
            with self.subTest(url=url):
                resp, body = self.post({"url": url})
                self.assertEqual(resp.status, 400)
                self.assertEqual(json.loads(body)["error"], server.BAD_LINK)

    def test_slow_client_is_dropped(self):
        original = server.Handler.timeout
        server.Handler.timeout = 1
        try:
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            sock.sendall(b"POST /convert HTTP/1.1\r\nHost: x\r\n")  # never finishes the headers
            start = time.monotonic()
            data = sock.recv(100)
            self.assertEqual(data, b"")
            self.assertLess(time.monotonic() - start, 5)
            sock.close()
        finally:
            server.Handler.timeout = original


class TestHappyPath(ServerCase):
    def test_converts_and_sanitises_filename(self):
        resp, body = self.post({"url": GOOD_URL})
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "audio/mpeg")
        self.assertEqual(body, b"ID3dQw4w9WgXcQ")
        self.assertEqual(resp.getheader("Content-Length"), str(len(body)))
        name = resp.getheader("X-Filename")
        self.assertNotIn("/", name)
        self.assertNotIn(":", name)
        self.assertIn("attachment", resp.getheader("Content-Disposition"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")


class TestBusyLockReleasedBeforeSend(ServerCase):
    """Regression: back-to-back requests must never see a stale 'busy' lock."""

    def test_sequential_requests_never_report_busy(self):
        for _ in range(100):
            resp, _ = self.post({"url": GOOD_URL})
            self.assertEqual(resp.status, 200)


class TestRateLimit(ServerCase):
    rate_limit = 3

    def test_rate_limit(self):
        statuses = [self.post({"url": GOOD_URL})[0].status for _ in range(5)]
        self.assertEqual(statuses[:3], [200, 200, 200])
        self.assertEqual(statuses[3:], [429, 429])
        resp, _ = self.post({"url": GOOD_URL})
        self.assertEqual(resp.getheader("Retry-After"), "60")

    def test_invalid_requests_do_not_use_rate_budget(self):
        self.srv.hits.clear()
        for _ in range(10):
            self.post({"url": "https://evil.com"})
        self.assertEqual(len(self.srv.hits), 0)


class SlowConvert:
    started = threading.Event()
    release = threading.Event()

    @classmethod
    def convert(cls, video_id, out_dir, cancelled=None):
        cls.started.set()
        cls.release.wait(10)
        return fake_convert(video_id, out_dir)


class TestSingleConversionAtATime(ServerCase):
    convert = staticmethod(SlowConvert.convert)

    def test_second_conversion_rejected_while_busy(self):
        results = []
        t = threading.Thread(target=lambda: results.append(self.post({"url": GOOD_URL})[0].status))
        t.start()
        self.assertTrue(SlowConvert.started.wait(5))
        resp, _ = self.post({"url": GOOD_URL})
        self.assertEqual(resp.status, 429)
        SlowConvert.release.set()
        t.join(10)
        self.assertEqual(results, [200])
        resp, _ = self.post({"url": GOOD_URL})  # lock released afterwards
        self.assertEqual(resp.status, 200)


class LongRunningConvert:
    """Runs a real subprocess through run_downloader so cancellation is tested end to end."""
    started = threading.Event()
    finished = threading.Event()
    killed = None

    @classmethod
    def convert(cls, video_id, out_dir, cancelled=None):
        cls.started.set()
        try:
            server.run_downloader([sys.executable, "-c", "import time; time.sleep(60)"], out_dir, 60, cancelled)
        finally:
            cls.finished.set()
        return fake_convert(video_id, out_dir)


class TestClientDisconnect(ServerCase):
    convert = staticmethod(LongRunningConvert.convert)

    def test_closing_the_connection_stops_the_work_and_frees_the_lock(self):
        body = json.dumps({"url": GOOD_URL}).encode()
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        sock.sendall((f"POST /convert HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                      f"Content-Type: application/json\r\nX-Auth-Token: {TOKEN}\r\n"
                      f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
        self.assertTrue(LongRunningConvert.started.wait(5))
        sock.close()  # the browser tab is closed / refreshed
        self.assertTrue(LongRunningConvert.finished.wait(10), "conversion kept running after the client left")
        for _ in range(20):  # the lock is released right after
            if not self.srv.busy.locked():
                break
            time.sleep(0.1)
        self.assertFalse(self.srv.busy.locked())


def failing_convert(video_id, out_dir, cancelled=None):
    raise RuntimeError("secret internal path /Users/someone/.ssh/id_rsa")


def user_error_convert(video_id, out_dir, cancelled=None):
    raise server.ConvertError("Could not convert this video.")


class TestErrorHandling(ServerCase):
    convert = staticmethod(failing_convert)

    def test_internal_errors_are_not_leaked(self):
        resp, body = self.post({"url": GOOD_URL})
        self.assertEqual(resp.status, 500)
        self.assertNotIn(b"secret", body)
        self.assertNotIn(b"Traceback", body)
        self.assertEqual(json.loads(body)["error"], "Conversion failed.")
        self.assertEqual(self.post({"url": GOOD_URL})[0].status, 500)  # busy lock released after errors


class TestConvertErrorMessage(ServerCase):
    convert = staticmethod(user_error_convert)

    def test_convert_error_returns_safe_message(self):
        resp, body = self.post({"url": GOOD_URL})
        self.assertEqual(resp.status, 502)
        self.assertEqual(json.loads(body)["error"], "Could not convert this video.")


class TestBinding(unittest.TestCase):
    def test_default_host_is_loopback(self):
        import ipaddress
        self.assertTrue(ipaddress.ip_address(server.HOST).is_loopback)


if __name__ == "__main__":
    unittest.main()
