"""
Extension for EmpireNovel (empirenovel.com) - English light novel / web novel site.

Structure (verified 2026-11-28):
  Novel page:   https://www.empirenovel.com/novel/{slug}
  ToC pages:    https://www.empirenovel.com/novel/{slug}?page={n}  (.pagination a)
  Chapter page: https://www.empirenovel.com/novel/{slug}/{chapter_num}
  Title:        h1:not(.show_title)  (fallback: meta[property='og:title'])
  Cover:        div.cover img        (fallback: meta[property='og:image'])
  Author:       .show_details .d-flex.justify-content-between ("Author" -> span),
                [itemprop='author'] a, or a[href*='/author/']
  Genres:       a[itemprop='genre'], div:nth-child(1) > ul a (strip leading '#')
  Status:       .show_details .d-flex.justify-content-between ("Status" -> span)
  Summary:      [itemprop='description'], div.col-sm.pe-sm-0 > div:nth-child(1)
  Chapters:     a.chapter_link (remove .small timestamp; newest first across ?page=1..N,
                reversed after collecting all pages)
  Content:      #read-novel

Cloudflare bypass pipeline (works in venv, global Python, and packaged .exe):
  1) Auto-discovers curl_cffi / DrissionPage even if installed in Windows global Python outside venv.
  2) Tries curl_cffi (Chrome TLS JA3/JA4 + HTTP/2 impersonation) if available.
  3) Tries cloudscraper / caller session if not blocked.
  4) Falls back to DrissionPage OR a built-in zero-dependency Chrome/Edge CDP client
     (_StdlibCDPBrowser using pure Python stdlib: subprocess + urllib.request + socket WebSocket)
     that controls pre-installed Microsoft Edge / Google Chrome on Windows with zero pip packages.
"""
import atexit
import base64
import glob
import html as html_lib
import importlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlparse, urljoin, parse_qs
import requests
from bs4 import BeautifulSoup, Comment
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent

cffi_requests = None
cloudscraper = None
ChromiumPage = None
ChromiumOptions = None
_LIBS_PROBED = False


def _discover_external_site_packages() -> None:
    """If app runs in a venv or embedded Python while user ran 'pip install' in global cmd,
    append compatible global/user site-packages directories on Windows."""
    if os.name != "nt":
        return

    ver = f"Python{sys.version_info.major}{sys.version_info.minor}"
    candidates = []

    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    if appdata:
        candidates.append(os.path.join(appdata, "Python", ver, "site-packages"))
        candidates.extend(glob.glob(os.path.join(appdata, "Python", "Python3*", "site-packages")))
    if localappdata:
        candidates.append(os.path.join(localappdata, "Programs", "Python", ver, "Lib", "site-packages"))
        candidates.extend(
            glob.glob(os.path.join(localappdata, "Programs", "Python", "Python3*", "Lib", "site-packages"))
        )

    py_on_path = shutil.which("python")
    if py_on_path:
        py_dir = os.path.dirname(os.path.abspath(py_on_path))
        candidates.append(os.path.join(py_dir, "Lib", "site-packages"))

    existing = {os.path.normcase(os.path.abspath(p)) for p in sys.path if p}
    for path in candidates:
        if path and os.path.isdir(path):
            norm = os.path.normcase(os.path.abspath(path))
            if norm not in existing:
                sys.path.append(path)
                existing.add(norm)


def _ensure_optional_libs() -> None:
    global cffi_requests, cloudscraper, ChromiumPage, ChromiumOptions, _LIBS_PROBED
    if _LIBS_PROBED and (cffi_requests is not None or ChromiumPage is not None):
        return
    _LIBS_PROBED = True

    for attempt in range(2):
        if cffi_requests is None:
            try:
                cffi_requests = importlib.import_module("curl_cffi.requests")
            except Exception:
                pass
        if cloudscraper is None:
            try:
                cloudscraper = importlib.import_module("cloudscraper")
            except Exception:
                pass
        if ChromiumPage is None:
            try:
                dp = importlib.import_module("DrissionPage")
                ChromiumPage = getattr(dp, "ChromiumPage", None)
                ChromiumOptions = getattr(dp, "ChromiumOptions", None)
            except Exception:
                pass

        if cffi_requests is not None and ChromiumPage is not None:
            break
        if attempt == 0:
            _discover_external_site_packages()


_ensure_optional_libs()


def _find_browser_executable() -> str:
    """Locate installed Chrome, Microsoft Edge (pre-installed on Windows 10/11), Brave, or Chromium."""
    if os.name == "nt":
        env_dirs = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = (
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
        )
        for base_dir in env_dirs:
            if not base_dir:
                continue
            for rel in rel_paths:
                full = os.path.join(base_dir, rel)
                if os.path.isfile(full):
                    return full

    for cmd in ("chrome", "google-chrome", "msedge", "microsoft-edge", "brave", "chromium", "chromium-browser"):
        found = shutil.which(cmd)
        if found:
            return found
    return ""


# ───────────────────────── Zero-Dependency Stdlib CDP Client ─────────────────────────


class _CDPWebSocket:
    """Minimal RFC 6455 WebSocket client over localhost TCP using only Python stdlib."""

    def __init__(self, ws_url: str, timeout: float = 30.0):
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._buf = bytearray()
        self._msg_id = 0

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)

        header_bytes = bytearray()
        while b"\r\n\r\n" not in header_bytes:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed unexpectedly")
            header_bytes.extend(chunk)

        sep = header_bytes.index(b"\r\n\r\n") + 4
        status_line = header_bytes[:sep].split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise ConnectionError(f"CDP WebSocket handshake failed: {status_line.decode('latin1', 'replace')}")
        if sep < len(header_bytes):
            self._buf.extend(header_bytes[sep:])

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise EOFError("CDP WebSocket connection closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        n = len(payload)
        first = 0x80 | (opcode & 0x0F)
        mask = os.urandom(4)
        if n < 126:
            header = struct.pack("!BB", first, 0x80 | n)
        elif n < 65536:
            header = struct.pack("!BBH", first, 0x80 | 126, n)
        else:
            header = struct.pack("!BBQ", first, 0x80 | 127, n)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(header + mask + masked)

    def _recv_message(self) -> str:
        fragments = []
        while True:
            b0, b1 = self._recv_exact(2)
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else None
            data = self._recv_exact(length)
            if mask_key:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))

            if opcode == 0x9:  # Ping -> Pong
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0x8:  # Close
                raise EOFError("CDP WebSocket closed by browser")
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(data)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict = None) -> dict:
        self._msg_id += 1
        req_id = self._msg_id
        payload = json.dumps({"id": req_id, "method": method, "params": params or {}}).encode("utf-8")
        self._send_frame(payload, opcode=0x1)
        while True:
            raw = self._recv_message()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error in {method}: {msg['error']}")
                return msg.get("result") or {}

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass


class _StdlibCDPBrowser:
    """Controls local Chrome / Microsoft Edge via CDP using 100% Python standard library."""

    def __init__(self, executable: str):
        self.executable = executable
        self.proc = None
        self.port = None
        self.ws: _CDPWebSocket = None
        self.profile_dir = None
        self._temp_profile = False
        atexit.register(self.close)

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def _http_json(self, path: str, timeout: float = 3.0):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def _prepare_profile_dir(self) -> str:
        persistent = os.path.join(tempfile.gettempdir(), "empirenovel_cdp_profile")
        lock_file = os.path.join(persistent, "SingletonLock")
        try:
            os.makedirs(persistent, exist_ok=True)
            if not os.path.exists(lock_file):
                first_run = os.path.join(persistent, "First Run")
                if not os.path.exists(first_run):
                    open(first_run, "w").close()
                self._temp_profile = False
                return persistent
        except Exception:
            pass

        tmp = tempfile.mkdtemp(prefix="empirenovel_cdp_")
        try:
            open(os.path.join(tmp, "First Run"), "w").close()
        except Exception:
            pass
        self._temp_profile = True
        return tmp

    def ensure_started(self) -> None:
        if self.ws is not None and self.proc is not None and self.proc.poll() is None:
            try:
                self.ws.call("Runtime.evaluate", {"expression": "1", "returnByValue": True})
                return
            except Exception:
                self.ws.close()
                self.ws = None

        self.close()
        self.port = self._free_port()
        self.profile_dir = self._prepare_profile_dir()

        args = [
            self.executable,
            f"--remote-debugging-port={self.port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--disable-features=msEdgeFirstRunExperience,msImplicitSignin",
            "--window-size=1020,740",
        ]
        if os.name != "nt" and not os.environ.get("DISPLAY"):
            args.extend(["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])

        args.append("about:blank")
        self.proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        ws_url = ""
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                targets = self._http_json("/json/list", timeout=1.5)
                if isinstance(targets, list):
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
                if ws_url:
                    break
            except Exception:
                pass
            time.sleep(0.25)

        if not ws_url:
            self.close()
            raise RuntimeError("Không thể kết nối cổng CDP của trình duyệt Chrome/Edge.")

        self.ws = _CDPWebSocket(ws_url, timeout=30.0)
        self.ws.call("Page.enable")
        self.ws.call("Network.enable")

    def fetch(self, url: str, is_blocked_fn, wait_seconds: float = 45.0) -> tuple[str, dict[str, str], str]:
        self.ensure_started()
        self.ws.call("Page.navigate", {"url": url})
        time.sleep(0.4)

        deadline = time.time() + wait_seconds
        html = ""
        while time.time() < deadline:
            try:
                res = self.ws.call(
                    "Runtime.evaluate",
                    {
                        "expression": (
                            "JSON.stringify({"
                            "href: String(location.href || ''),"
                            "neterr: Boolean(document.querySelector('#main-frame-error, body.neterror')),"
                            "ready: document.readyState,"
                            "html: document.documentElement ? document.documentElement.outerHTML : ''"
                            "})"
                        ),
                        "returnByValue": True,
                    },
                )
                raw_val = ((res.get("result") or {}).get("value")) or ""
                if raw_val:
                    state = json.loads(raw_val)
                    href = state.get("href") or ""
                    if href.startswith("chrome-error://") or state.get("neterr"):
                        return "", {}, ""
                    ready = state.get("ready", "")
                    candidate = state.get("html") or ""
                    if candidate:
                        html = candidate
                    if len(html) > 200 and not is_blocked_fn(200, html):
                        if ready == "complete" or (ready == "interactive" and time.time() >= deadline - 2.0):
                            break
            except Exception:
                pass
            time.sleep(0.45)

        cookies = {}
        ua = ""
        try:
            ck_res = self.ws.call("Network.getCookies", {"urls": [url]})
            for c in ck_res.get("cookies") or []:
                if c.get("name") and c.get("value"):
                    cookies[c["name"]] = c["value"]
            ua_res = self.ws.call(
                "Runtime.evaluate",
                {"expression": "navigator.userAgent", "returnByValue": True},
            )
            ua_val = (ua_res.get("result") or {}).get("value")
            if isinstance(ua_val, str) and ua_val.strip():
                ua = ua_val.strip()
        except Exception:
            pass

        return html, cookies, ua

    def close(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        if self._temp_profile and self.profile_dir and os.path.isdir(self.profile_dir):
            shutil.rmtree(self.profile_dir, ignore_errors=True)
            self.profile_dir = None


# ───────────────────────── Extension Implementation ─────────────────────────

PLACEHOLDER_AUTHORS = {"unknown", "<unknown>", "updating", "n/a", "empirenovel", "empire novel", ""}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, svg, nav, header, footer, "
    '[aria-hidden="true"], .ads, .ad, .advertisement, [class*="ads-"], [id*="ads-"], '
    ".share-buttons, .sharedaddy, .jp-relatedposts"
)

NAV_LINK_RE = re.compile(
    r"^(prev(?:ious)?(?:\s+chapter)?|next(?:\s+chapter)?|index|table\s+of\s+contents|toc)$",
    re.IGNORECASE,
)


class EmpireNovelExtension(BaseExtension):

    PAGE_DELAY = 0.25
    MAX_TOC_PAGES = 500
    BROWSER_WAIT_SECONDS = 45

    def __init__(self):
        self._tls = threading.local()
        self._drission_browser = None
        self._cdp_browser: _StdlibCDPBrowser = None
        self._browser_lock = threading.Lock()
        self._cf_cookies: dict[str, str] = {}
        self._browser_ua: str = ""
        self._use_browser_directly: bool = False
        self._cffi_warmed: bool = False

    @property
    def name(self) -> str:
        return "EmpireNovel"

    @property
    def site_url(self) -> str:
        return "https://www.empirenovel.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["empirenovel.com", "empirenovel"]

    @property
    def icon(self) -> str:
        return "👑"

    def can_handle(self, url: str) -> bool:
        return "empirenovel.com" in (url or "").lower()

    def get_image_headers(self, page_url: str = "") -> dict:
        return {
            "User-Agent": (
                self._browser_ua
                or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": page_url or (self.site_url + "/"),
        }

    # ───────────────────────── URL helpers ─────────────────────────

    def _base_url(self, url: str) -> str:
        parsed = urlparse(url or "")
        return f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.empirenovel.com'}"

    @staticmethod
    def _book_url(url: str) -> str:
        """Accept a novel URL, paginated ToC URL, or chapter URL and return the novel URL."""
        clean = (url or "").strip().split("#")[0].split("?")[0].rstrip("/")
        m = re.match(r"^(https?://[^/]+/novel/[^/]+)", clean, flags=re.IGNORECASE)
        if m:
            return m.group(1)
        return clean

    @staticmethod
    def _normalize_url(raw: str, base_url: str) -> str:
        raw = (raw or "").strip()
        if not raw or raw.startswith(("data:", "javascript:")):
            return ""
        if raw.startswith("//"):
            return "https:" + raw
        return urljoin(base_url, raw)

    # ───────────────────────── Cloudflare bypass HTTP layer ─────────────────────────

    @staticmethod
    def _is_cloudflare_blocked(status_code: int, html: str = "") -> bool:
        if status_code in (403, 429, 503):
            return True
        if not html:
            return True
        low = html.lower()
        head_chunk = low[:35000]
        if "just a moment..." in head_chunk and (
            "cloudflare" in low or "__cf_chl_" in low or "challenge-platform" in low
        ):
            return True
        if (
            "attention required! | cloudflare" in head_chunk
            or 'id="challenge-running"' in low
            or 'id="challenge-stage"' in low
            or "__cf_chl_opt" in low
            or "cf-browser-verification" in low
        ):
            return True
        return False

    def _sync_caller_cookies(self, session) -> None:
        if session is None or not hasattr(session, "cookies"):
            return
        try:
            for k, v in session.cookies.items():
                if k and v and k not in self._cf_cookies:
                    self._cf_cookies[k] = v
        except Exception:
            pass

    def _push_cookies_to_caller(self, session) -> None:
        """Sync Cloudflare cookies & User-Agent back to caller session so cover_url downloads succeed."""
        if session is None:
            return
        try:
            if self._cf_cookies and hasattr(session, "cookies"):
                session.cookies.update(self._cf_cookies)
            if self._browser_ua and hasattr(session, "headers"):
                session.headers["User-Agent"] = self._browser_ua
        except Exception:
            pass

    def _get_cffi_session(self):
        s = getattr(self._tls, "cffi_session", None)
        if s is None:
            s = cffi_requests.Session(impersonate="chrome")
            s.headers["Accept-Language"] = "en-US,en;q=0.9,vi;q=0.8"
            self._tls.cffi_session = s
        if self._cf_cookies:
            s.cookies.update(self._cf_cookies)
        if "cf_clearance" in self._cf_cookies and self._browser_ua:
            s.headers["User-Agent"] = self._browser_ua
        return s

    def _try_cffi(self, url: str, session=None, referer: str = None, retries: int = 2):
        self._sync_caller_cookies(session)
        try:
            s = self._get_cffi_session()
        except Exception:
            return None

        headers = {"Referer": referer} if referer else None

        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers, timeout=30)
            except Exception:
                if attempt < retries:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                return None

            if resp.status_code == 404:
                resp.raise_for_status()

            if not self._is_cloudflare_blocked(resp.status_code, resp.text):
                try:
                    for k, v in s.cookies.items():
                        if k and v:
                            self._cf_cookies[k] = v
                except Exception:
                    pass
                return resp.text

            if not self._cffi_warmed:
                self._cffi_warmed = True
                try:
                    s.get(self.site_url + "/", timeout=20)
                    headers = {"Referer": self.site_url + "/"}
                    continue
                except Exception:
                    pass

            if resp.status_code == 429 and attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            break

        if "cf_clearance" in self._cf_cookies:
            self._use_browser_directly = True
        return None

    def _try_requests_or_cloudscraper(self, url: str, session=None, referer: str = None, retries: int = 1):
        clients = []
        if cloudscraper is not None:
            try:
                cs = getattr(self._tls, "cloudscraper_session", None)
                if cs is None:
                    cs = cloudscraper.create_scraper(
                        browser={"browser": "chrome", "platform": "windows", "mobile": False}
                    )
                    self._tls.cloudscraper_session = cs
                clients.append(cs)
            except Exception:
                pass

        if session is not None:
            clients.append(session)
        elif not clients:
            clients.append(requests.Session())

        req_headers = {
            "User-Agent": (
                self._browser_ua
                or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
        }
        if referer:
            req_headers["Referer"] = referer

        for client in clients:
            if self._cf_cookies and hasattr(client, "cookies"):
                try:
                    client.cookies.update(self._cf_cookies)
                except Exception:
                    pass

            for attempt in range(retries + 1):
                try:
                    resp = client.get(url, headers=req_headers, timeout=30)
                except requests.RequestException:
                    if attempt < retries:
                        time.sleep(0.6 * (attempt + 1))
                        continue
                    break

                if resp.status_code >= 400 and resp.status_code not in (403, 429, 503):
                    resp.raise_for_status()

                resp.encoding = "utf-8"
                if not self._is_cloudflare_blocked(resp.status_code, resp.text):
                    return resp.text

                if resp.status_code == 429 and attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                break

        return None

    def _fetch_via_drission(self, url: str) -> str:
        if ChromiumPage is None:
            return ""
        if self._drission_browser is None:
            co = ChromiumOptions()
            co.auto_port()
            exe = _find_browser_executable()
            if exe:
                co.set_browser_path(exe)
            co.set_argument("--disable-blink-features=AutomationControlled")
            co.set_argument("--no-first-run")
            co.set_argument("--no-default-browser-check")
            self._drission_browser = ChromiumPage(addr_or_opts=co)

        page = self._drission_browser
        page.get(url, retry=1, interval=1, timeout=30)

        deadline = time.time() + self.BROWSER_WAIT_SECONDS
        html = ""
        while time.time() < deadline:
            try:
                html = page.html or ""
            except Exception:
                html = ""
            if html and not self._is_cloudflare_blocked(200, html):
                break
            time.sleep(0.5)

        try:
            for c in page.cookies():
                if isinstance(c, dict) and c.get("name") and c.get("value"):
                    self._cf_cookies[c["name"]] = c["value"]
            ua = page.run_js("return navigator.userAgent;")
            if isinstance(ua, str) and ua.strip():
                self._browser_ua = ua.strip()
        except Exception:
            pass
        return html

    def _fetch_via_stdlib_cdp(self, url: str) -> str:
        exe = _find_browser_executable()
        if not exe:
            return ""
        if self._cdp_browser is None:
            self._cdp_browser = _StdlibCDPBrowser(exe)
        html, cookies, ua = self._cdp_browser.fetch(
            url,
            is_blocked_fn=self._is_cloudflare_blocked,
            wait_seconds=self.BROWSER_WAIT_SECONDS,
        )
        if cookies:
            self._cf_cookies.update(cookies)
        if ua:
            self._browser_ua = ua
        return html

    def _fetch_via_browser(self, url: str) -> str:
        with self._browser_lock:
            if ChromiumPage is not None:
                try:
                    html = self._fetch_via_drission(url)
                    if html and not self._is_cloudflare_blocked(200, html):
                        return html
                except Exception:
                    self._drission_browser = None

            return self._fetch_via_stdlib_cdp(url)

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        _ensure_optional_libs()

        if self._use_browser_directly:
            html = self._fetch_via_browser(url)
            if html and not self._is_cloudflare_blocked(200, html):
                self._push_cookies_to_caller(session)
                return html

        # Tier 1: curl_cffi (Chrome TLS + HTTP/2 impersonation)
        if cffi_requests is not None:
            html = self._try_cffi(url, session=session, referer=referer, retries=retries)
            if html is not None:
                self._push_cookies_to_caller(session)
                return html

        # Tier 2: cloudscraper / caller session
        html = self._try_requests_or_cloudscraper(url, session=session, referer=referer, retries=1)
        if html is not None:
            self._push_cookies_to_caller(session)
            return html

        # Tier 3: Real Chrome / Microsoft Edge (DrissionPage or zero-dependency Stdlib CDP)
        html = self._fetch_via_browser(url)
        if html and not self._is_cloudflare_blocked(200, html):
            if cffi_requests is None:
                self._use_browser_directly = True
            self._push_cookies_to_caller(session)
            return html

        raise RuntimeError(
            "Không thể vượt qua xác minh Cloudflare của EmpireNovel (hãy kiểm tra cửa sổ Chrome/Edge "
            "vừa mở nếu có ô tích 'Verify you are human', rồi thử quét lại)."
        )

    def _soup(self, url: str, session=None, referer: str = None, retries: int = 2) -> BeautifulSoup:
        html = self._get_html(url, session=session, referer=referer, retries=retries)
        return BeautifulSoup(html, "lxml")

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _text_to_html(text: str) -> str:
        parts = []
        for line in (text or "").replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if line:
                parts.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(parts)

    @staticmethod
    def _clean_watermark_text(raw: str) -> str:
        patterns = (
            r"(?im)^.*?(?:read\s+(?:latest|free)\s+(?:chapters?|novels?)\s+(?:at|on)\s+)?(?:www\.)?empirenovel\.com.*$",
            r"(?im)^.*?empire\s*novel\s*-\s*the\s+best\s+website\s+to\s+read\s+light\s+novels.*$",
        )
        cleaned = raw or ""
        for pat in patterns:
            cleaned = re.sub(pat, "", cleaned)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    @staticmethod
    def _detail_pair(soup: BeautifulSoup, label_names: tuple[str, ...]) -> str:
        """Extract value from <div class='d-flex justify-content-between'>Label <span>Value</span></div>."""
        for row in soup.select(".show_details .d-flex.justify-content-between, .d-flex.justify-content-between"):
            span = row.find("span")
            if not span:
                continue
            val = span.get_text(" ", strip=True)
            full_txt = row.get_text(" ", strip=True)
            label_txt = full_txt[: max(0, len(full_txt) - len(val))].strip(" :：").lower()
            if any(lbl in label_txt for lbl in label_names):
                return val
        return ""

    # ───────────────────────── novel info ─────────────────────────

    @staticmethod
    def _is_bad_cover_url(url: str) -> bool:
        if not url:
            return True
        low = url.lower().split("?")[0].split("#")[0]
        if low.endswith((".svg", ".ico")):
            return True
        if "/uploads/novel/" in low:
            return False
        bad_tokens = (
            "placeholder",
            "loading",
            "spinner",
            "no-cover",
            "nocover",
            "default-cover",
            "blank.",
            "1x1.",
            "/logo",
            "favicon",
        )
        return any(tok in low for tok in bad_tokens)

    def _pick_img_url(self, tag, book_url: str) -> str:
        if tag is None:
            return ""
        attrs = (
            "data-src",
            "data-lazy-src",
            "data-original",
            "data-url",
            "data-bg",
            "data-background",
            "data-srcset",
            "srcset",
            "src",
        )
        for attr in attrs:
            raw = tag.get(attr)
            if not raw:
                continue
            if "srcset" in attr:
                # Pick first valid candidate from srcset
                for entry in str(raw).split(","):
                    part = entry.strip().split()
                    if not part:
                        continue
                    cand = self._normalize_url(part[0], book_url)
                    if cand and not self._is_bad_cover_url(cand):
                        return cand
            else:
                cand = self._normalize_url(str(raw), book_url)
                if cand and not self._is_bad_cover_url(cand):
                    return cand

        style = tag.get("style") or ""
        m = re.search(r"background(?:-image)?\s*:\s*url\((['\"]?)([^)'\"]+)\1\)", style, flags=re.IGNORECASE)
        if m:
            cand = self._normalize_url(m.group(2), book_url)
            if cand and not self._is_bad_cover_url(cand):
                return cand
        return ""

    def _extract_cover_url(self, soup: BeautifulSoup, book_url: str) -> str:
        slug = urlparse(book_url).path.rstrip("/").rsplit("/", 1)[-1].lower()

        # 1. Direct EmpireNovel /uploads/novel/ cover path anywhere in img/source/style
        upload_candidates = []
        for el in soup.find_all(["img", "source"]):
            cand = self._pick_img_url(el, book_url)
            if cand and "/uploads/novel/" in cand.lower():
                upload_candidates.append(cand)
        for el in soup.select("[style*='background']"):
            cand = self._pick_img_url(el, book_url)
            if cand and "/uploads/novel/" in cand.lower():
                upload_candidates.append(cand)

        if upload_candidates:
            # Prefer cover matching this novel's slug and full-size (non-thumb)
            def _score(u: str) -> tuple[int, int]:
                ul = u.lower()
                return (
                    1 if (slug and f"/uploads/novel/{slug}/" in ul) else 0,
                    1 if ("/cover/" in ul and "thumb" not in ul) else 0,
                )

            upload_candidates.sort(key=_score, reverse=True)
            return upload_candidates[0]

        # 2. Explicit cover container / element selectors
        cover_selectors = (
            "div.cover img",
            ".novel-cover img",
            ".book-cover img",
            ".show_cover img",
            ".cover-img img",
            "img.cover",
            "img[itemprop='image']",
            "div.cover picture source",
            ".novel-cover picture source",
            "div.cover",
            ".novel-cover",
            ".book-cover",
            ".show_cover",
            ".cover-img",
            "figure img",
        )
        for sel in cover_selectors:
            for el in soup.select(sel):
                cand = self._pick_img_url(el, book_url)
                if cand:
                    return cand

        # 3. OpenGraph / Twitter / link rel=image_src
        for sel, attr in (
            ('meta[property="og:image"]', "content"),
            ('meta[name="og:image"]', "content"),
            ('meta[property="og:image:secure_url"]', "content"),
            ('meta[name="twitter:image"]', "content"),
            ('meta[property="twitter:image"]', "content"),
            ('link[rel="image_src"]', "href"),
        ):
            el = soup.select_one(sel)
            if el and el.get(attr):
                cand = self._normalize_url(el.get(attr, ""), book_url)
                if cand and not self._is_bad_cover_url(cand):
                    return cand

        # 4. JSON-LD structured data
        for script in soup.select('script[type="application/ld+json"]'):
            raw_json = (script.string or script.get_text() or "").strip()
            if not raw_json:
                continue
            try:
                data = json.loads(raw_json)
            except Exception:
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                img_val = item.get("image")
                if isinstance(img_val, list) and img_val:
                    img_val = img_val[0]
                if isinstance(img_val, dict):
                    img_val = img_val.get("url") or img_val.get("contentUrl")
                if isinstance(img_val, str) and img_val.strip():
                    cand = self._normalize_url(img_val.strip(), book_url)
                    if cand and not self._is_bad_cover_url(cand):
                        return cand

        # 5. Any non-icon image inside main novel info container
        for el in soup.select(".show_details img, .novel-info img, .book-info img, main img"):
            cand = self._pick_img_url(el, book_url)
            if cand:
                return cand

        return ""



    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book = self._book_url(url)
        soup = self._soup(book, session)

        # Title
        title = ""
        for h1 in soup.find_all("h1"):
            classes = h1.get("class") or []
            if "show_title" not in classes:
                txt = h1.get_text(" ", strip=True)
                if txt:
                    title = txt
                    break
        if not title:
            og_title = soup.select_one('meta[property="og:title"]')
            if og_title and og_title.get("content"):
                title = re.sub(
                    r"\s*[-|]\s*Empire\s*Novel.*$",
                    "",
                    og_title["content"],
                    flags=re.IGNORECASE,
                ).strip()
        if not title and soup.select_one("h1"):
            title = soup.select_one("h1").get_text(" ", strip=True)
        title = title or "Không rõ"

        # Author
        author = self._detail_pair(soup, ("author",))
        if not author:
            for sel in (
                '[itemprop="author"] a',
                '[itemprop="author"]',
                'a[href*="/author/"]',
                "div:nth-child(2) > div > span > a",
            ):
                el = soup.select_one(sel)
                if el and el.get_text(" ", strip=True):
                    author = el.get_text(" ", strip=True)
                    break
        if author.strip().lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        # Cover URL
        cover_url = self._extract_cover_url(soup, book)

        # Genres
        genres = []
        genre_links = (
            soup.select('a[itemprop="genre"]')
            or soup.select('a[href*="/genre/"], a[href*="/genres/"], a[href*="/category/"], a[href*="/tag/"]')
            or soup.select("div.col-sm ul a")
        )
        for a in genre_links:
            g = a.get_text(" ", strip=True).lstrip("#").strip()
            if g and g not in genres and len(g) < 50:
                genres.append(g)

        # Status
        raw_status = self._detail_pair(soup, ("status",)).strip()
        st_low = raw_status.lower()
        if st_low in ("completed", "complete", "finished"):
            status = "Hoàn thành"
        elif st_low in ("ongoing", "publishing", "serializing", "active", "in progress"):
            status = "Đang ra"
        elif st_low in ("hiatus", "on hiatus", "dropped", "paused"):
            status = "Tạm ngưng"
        else:
            status = raw_status

        # Description / Synopsis
        description = ""
        desc_el = (
            soup.select_one('[itemprop="description"]')
            or soup.select_one("#synopsis, .synopsis, #description, .description")
        )
        if not desc_el:
            col_first = soup.select_one("div.col-sm.pe-sm-0 > div:nth-child(1)")
            if col_first and "show_details" not in (col_first.get("class") or []):
                desc_el = col_first

        if desc_el:
            clone = BeautifulSoup(str(desc_el), "lxml")
            for junk in clone.select(
                "script, style, button, h1, h2, h3, h4, .show_details, ul, "
                '#dots, .dots, [id*="dots" i], [class*="dots" i]'
            ):
                junk.decompose()
            for tog in list(clone.find_all(["a", "button", "span"])):
                t_low = re.sub(r"\s+", " ", tog.get_text(" ", strip=True)).strip().lower()
                if t_low in ("...", "…", "more", "less", "read more", "read less", "show more", "show less", "see more", "see less"):
                    tog.decompose()
            for br in clone.find_all("br"):
                br.replace_with("\n")
            for inline in list(clone.find_all(["span", "em", "i", "strong", "b", "u", "font", "small"])):
                inline.unwrap()
            clone.smooth()
            paras = [
                re.sub(r"\s+", " ", p_tag.get_text(" ", strip=True)).strip()
                for p_tag in clone.find_all("p")
            ]
            paras = [x for x in paras if x]
            if paras:
                description = "\n".join(f"<p>{html_lib.escape(x)}</p>" for x in paras)
            else:
                raw_desc = clone.get_text("\n")
                raw_desc = re.sub(r"(?i)^\s*(synopsis|summary|description)\s*[:：]?\s*", "", raw_desc).strip()
                lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_desc.splitlines()]
                lines = [ln for ln in lines if ln and ln not in ("...", "…")]
                if lines:
                    description = "\n".join(f"<p>{html_lib.escape(ln)}</p>" for ln in lines)

        if not description:
            og_desc = soup.select_one('meta[property="og:description"], meta[name="description"]')
            if og_desc and og_desc.get("content"):
                description = self._text_to_html(og_desc["content"].strip())

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=book,
        )

    # ───────────────────────── chapter list ─────────────────────────

    def _extract_toc_links(self, soup: BeautifulSoup, book_url: str) -> list[tuple[str, str]]:
        """Extract (url, title) pairs from a single EmpireNovel ToC page."""
        links = soup.select("a.chapter_link")
        if not links:
            slug_path = urlparse(book_url).path.rstrip("/")
            links = [
                a for a in soup.select(f'a[href*="{slug_path}/"]')
                if not a.find_parent(class_="pagination")
            ]

        items = []
        for a in links:
            href = self._normalize_url(a.get("href", ""), book_url)
            if not href or "?page=" in href or href.rstrip("/") == book_url.rstrip("/"):
                continue
            a_clone = BeautifulSoup(str(a), "lxml")
            for sub in a_clone.select(".small, small, time, .date, .chapter-date"):
                sub.decompose()
            title = re.sub(r"\s+", " ", a_clone.get_text(" ", strip=True)).strip()
            items.append((href, title))
        return items

    @staticmethod
    def _last_toc_page(soup: BeautifulSoup) -> int:
        max_page = 1
        for a in soup.select(".pagination a, a[href*='?page=']"):
            href = a.get("href") or ""
            qs = parse_qs(urlparse(href).query)
            for val in qs.get("page", []):
                if val.isdigit():
                    max_page = max(max_page, int(val))
        return max_page

    @staticmethod
    def _trailing_chap_num(url: str):
        clean = (url or "").split("#")[0].split("?")[0].rstrip("/")
        m = re.search(r"/novel/[^/]+/(\d+)$", clean, flags=re.IGNORECASE)
        return int(m.group(1)) if m else None

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book = self._book_url(url)
        first_soup = self._soup(book, session)

        toc, seen = [], set()
        for href, title in self._extract_toc_links(first_soup, book):
            if href not in seen:
                seen.add(href)
                toc.append((href, title))

        last_page = min(self._last_toc_page(first_soup), self.MAX_TOC_PAGES)
        pagination_incomplete = False

        for page_num in range(2, last_page + 1):
            time.sleep(self.PAGE_DELAY)
            page_url = f"{book}?page={page_num}"
            try:
                page_soup = self._soup(page_url, session, referer=book)
            except (requests.RequestException, RuntimeError):
                pagination_incomplete = True
                break

            page_items = self._extract_toc_links(page_soup, book)
            if not page_items:
                break
            for href, title in page_items:
                if href not in seen:
                    seen.add(href)
                    toc.append((href, title))

        # Fallback if Cloudflare rate-limits mid-pagination (#3066) on sequential /novel/{slug}/{n} URLs
        if pagination_incomplete and toc:
            nums = [self._trailing_chap_num(h) for h, _ in toc]
            if all(n is not None for n in nums):
                min_collected = min(nums)
                for n in range(min_collected - 1, 0, -1):
                    synth_url = f"{book}/{n}"
                    if synth_url not in seen:
                        seen.add(synth_url)
                        toc.append((synth_url, f"Chapter {n}"))

        # EmpireNovel lists newest chapter first across pages -> reverse into reading order (1..N)
        if len(toc) >= 2:
            first_n = self._trailing_chap_num(toc[0][0])
            last_n = self._trailing_chap_num(toc[-1][0])
            if first_n is None or last_n is None or first_n > last_n:
                toc.reverse()

        return [
            ChapterInfo(index=i + 1, title=title or f"Chapter {i + 1}", url=href)
            for i, (href, title) in enumerate(toc)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def _extract_lines_in_order(self, root) -> list[str]:
        """Extract all text lines from #read-novel in DOM order without dropping bare text or non-<p> blocks."""
        from bs4 import NavigableString, Tag

        BLOCK_TAGS = {"p", "div", "section", "article", "blockquote", "li", "h1", "h2", "h3", "h4", "h5", "h6"}
        chunks: list[str] = []
        inline_buf: list[str] = []

        def flush_inline():
            if inline_buf:
                text = "".join(inline_buf)
                inline_buf.clear()
                if text.strip():
                    chunks.append(text)

        def walk(node):
            if isinstance(node, NavigableString):
                inline_buf.append(str(node))
                return
            if not isinstance(node, Tag):
                return
            name = (node.name or "").lower()
            if name == "br":
                inline_buf.append("\n")
                return
            if name in BLOCK_TAGS:
                flush_inline()
                has_child_block = any(
                    isinstance(c, Tag) and (c.name or "").lower() in BLOCK_TAGS
                    for c in node.descendants
                    if c is not node
                )
                if has_child_block:
                    for c in node.children:
                        walk(c)
                    flush_inline()
                else:
                    txt = node.get_text("", strip=False)
                    if txt.strip():
                        chunks.append(txt)
            else:
                for c in node.children:
                    walk(c)

        for child in root.children:
            walk(child)
        flush_inline()

        raw_lines: list[str] = []
        for chunk in chunks:
            for sub_ln in self._clean_watermark_text(chunk).splitlines():
                cleaned_ln = re.sub(r"[ \t]+", " ", sub_ln).strip()
                if cleaned_ln:
                    raw_lines.append(cleaned_ln)
        return raw_lines

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        book = self._book_url(chapter_url)
        soup = self._soup(chapter_url, session, referer=book)

        content_el = (
            soup.select_one("#read-novel")
            or soup.select_one(".read-novel, #chapter-content, .chapter-content, article")
        )

        # Extract chapter title (prefer headings inside #read-novel, adjacent to #read-novel, or explicit chapter title)
        title = ""
        for sel in (
            "#read-novel h1, #read-novel h2, #read-novel h3, #read-novel h4",
            ".read-novel h1, .read-novel h2, .read-novel h3, .read-novel h4",
            ".chapter-title, h1.chapter-title, h2.chapter-title, h3.chapter-title",
        ):
            for el in soup.select(sel):
                candidate = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                if candidate:
                    title = candidate
                    break
            if title:
                break

        if not title and content_el is not None:
            for sib in content_el.find_all_previous(["h1", "h2", "h3", "h4"], limit=4):
                if "show_title" in (sib.get("class") or []):
                    continue
                candidate = re.sub(r"\s+", " ", sib.get_text(" ", strip=True)).strip()
                if candidate and re.search(
                    r"^(?:chapter|ch\.?|prologue|epilogue|interlude|side\s+story|bonus)\b",
                    candidate,
                    flags=re.IGNORECASE,
                ):
                    title = candidate
                    break

        if not content_el:
            if not title and soup.title and soup.title.string:
                t = re.sub(r"\s*[-|]\s*Empire\s*Novel.*$", "", soup.title.string, flags=re.IGNORECASE).strip()
                if " - " in t:
                    t = t.rsplit(" - ", 1)[-1].strip()
                if re.search(r"\b(?:chapter|ch\.?)\s*\d+", t, flags=re.IGNORECASE):
                    title = t
            return ChapterContent(title=title, content_html="")

        work = BeautifulSoup(str(content_el), "lxml")
        root = work.select_one("#read-novel") or work.body or work

        # Remove comments and unwanted elements
        for comment in root.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()
        for a in list(root.find_all("a")):
            if NAV_LINK_RE.match(a.get_text(" ", strip=True)):
                a.decompose()

        # Remove leading heading inside #read-novel if it duplicates the chapter title
        first_heading = root.find(["h1", "h2", "h3", "h4"])
        if first_heading:
            h_txt = re.sub(r"\s+", " ", first_heading.get_text(" ", strip=True)).strip()
            if not title and h_txt:
                title = h_txt
            if h_txt and (h_txt.lower() == title.lower() or "chapter" in h_txt.lower()):
                first_heading.decompose()

        for br in root.find_all("br"):
            br.replace_with("\n")

        raw_lines = self._extract_lines_in_order(root)

        # Some chapters lack <h3> and put the chapter title on the very first line inside #read-novel
        if not title and raw_lines:
            first_ln = raw_lines[0]
            is_chap_line = bool(
                re.match(
                    r"^(?:chapter|ch\.?|prologue|epilogue|interlude|side\s+story|bonus)\b|^\d+\s*[:：.\-–—]\s*\S+",
                    first_ln,
                    flags=re.IGNORECASE,
                )
            )
            if is_chap_line and len(first_ln) <= 160:
                title = first_ln
                raw_lines.pop(0)

        if not title:
            for el in soup.select("h3, h2"):
                candidate = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                if candidate and re.search(
                    r"^(?:chapter|ch\.?|prologue|epilogue|interlude|side\s+story|bonus)\b",
                    candidate,
                    flags=re.IGNORECASE,
                ):
                    title = candidate
                    break

        if not title and soup.title and soup.title.string:
            t = re.sub(r"\s*[-|]\s*Empire\s*Novel.*$", "", soup.title.string, flags=re.IGNORECASE).strip()
            if " - " in t:
                t = t.rsplit(" - ", 1)[-1].strip()
            if re.search(r"\b(?:chapter|ch\.?)\s*\d+", t, flags=re.IGNORECASE):
                title = t

        if not title:
            for sel in ("h1:not(.show_title)", "h2"):
                el = soup.select_one(sel)
                if el:
                    candidate = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                    if candidate:
                        title = candidate
                        break

        content_html = "\n".join(f"<p>{html_lib.escape(ln)}</p>" for ln in raw_lines)

        return ChapterContent(title=title, content_html=content_html)

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return f"{self._book_url(base_url)}/{chapter_num}"