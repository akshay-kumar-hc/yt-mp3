# Security

`server.py` runs on your own machine and converts videos on request. This file lists what it defends against, how, and what it can't protect you from.

## Threat model

The main risks for a local web service like this are:

1. **Another website** in your browser sending requests to `127.0.0.1:8000` (cross-site request forgery, DNS rebinding).
2. **Another machine or user** reaching the server over the network.
3. **Malicious input** (a crafted "link") that makes `yt-dlp` fetch internal URLs, read local files, or run commands.
4. **Resource abuse**: huge downloads, endless conversions, many connections.
5. **Script injection** into the page.

## Protections

| Risk | Protection | Where |
| --- | --- | --- |
| Network access | Listens on `127.0.0.1` only, and refuses to start on any other address. Each request must also come from a loopback address. | `main()`, `Handler._trusted()` |
| Other websites | Random 256-bit token generated on every start. The page is only served with `?k=<token>`, and `POST /convert` needs it in an `X-Auth-Token` header. The comparison is constant-time. | `Handler._token_ok()` |
| Cross-site requests | `Origin` must be the server itself, `Sec-Fetch-Site` must be `same-origin`, `Content-Type` must be `application/json` (which browsers won't send cross-site without a CORS preflight). No CORS headers are ever sent, and `OPTIONS` is refused. | `Handler.do_POST()` |
| DNS rebinding | The `Host` header must be `127.0.0.1:<port>` or `localhost:<port>`. | `Handler._trusted()` |
| Server-side request forgery, local file reads | Only `https` links to YouTube hosts are accepted. The server extracts the 11-character video ID and rebuilds the URL itself, so no other host, scheme (`file:`, `ftp:`), port or credentials can reach `yt-dlp`. `yt-dlp` is also limited to its YouTube extractor. | `parse_video_id()`, `--use-extractors` |
| Option and command injection | `yt-dlp` is started with an argument list (no shell), `--ignore-config`, and `--` before the URL. The only variable part is a validated ID matching `[A-Za-z0-9_-]{11}`. | `build_command()` |
| Resource abuse | One conversion at a time, 10 per minute, 16 open connections, 2 KB request bodies, 15 s client socket timeout, 300 s conversion limit (the whole process group is killed), videos over 1 hour and live streams rejected, 100 MB download and 150 MB MP3 caps. | constants at the top of `server.py` |
| Script injection (XSS) | Strict `Content-Security-Policy` with a per-response nonce: no inline handlers, no external resources, no framing, no `eval`. The page writes messages with `textContent`, never `innerHTML`. | `Handler.do_GET()`, `index.html` |
| Path traversal and unsafe file names | The server serves no files from disk, only the one page and `/convert`. Output goes to a private temp directory that is deleted afterwards. The saved name is sanitized in both the server and the page. | `safe_filename()` |
| Secret leakage | The `yt-dlp` child process gets a minimal environment (`PATH`, `HOME`, `LANG`, `LC_ALL`). Errors shown to the user are generic; details go to the local log only. The token is redacted from logs and `Server`/version headers are suppressed. | `run_downloader()`, `log_message()` |
| Other hardening | `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy`, `Cross-Origin-Opener-Policy`, `Permissions-Policy`. | `Handler._headers()` |

## Verification

`test_server.py` starts the real server and checks these protections (30 tests, no network or `ffmpeg` needed):

```bash
python3 -m unittest -v
```

It covers hostile links (`file:`, userinfo tricks, look-alike domains, newline and option injection), missing or wrong tokens, forged `Origin`, `Host` and `Sec-Fetch-Site`, wrong content types, oversized and malformed bodies, slow clients, rate and concurrency limits, path traversal, leaked error details, and process-group cleanup on timeout.

## What this does not protect against

Be aware of these limits:

- **Malware or other users on the same computer.** Anything running as you can read the token from the terminal output or the page, and any local user can reach `127.0.0.1`. Don't run this on a shared machine.
- **Bugs in `yt-dlp` and `ffmpeg`.** They parse untrusted media. Keep both updated (`pip install -U yt-dlp`, update `ffmpeg`).
- **Plain HTTP.** Traffic stays on your own machine (loopback), so it isn't exposed to the network. Do **not** put this behind a reverse proxy or port forward to make it public. It has no user accounts and isn't designed for that.
- **Copyright and Terms of Service.** See the note in the README.

## If you change it

- Keep `HOST` on a loopback address.
- Don't add `Access-Control-Allow-Origin` headers.
- Don't loosen the link check or pass user text to `yt-dlp` directly.
- Re-run the tests after any change.

## Reporting a vulnerability

Please open a private security advisory on the GitHub repository (Security tab → Report a vulnerability) rather than a public issue.
