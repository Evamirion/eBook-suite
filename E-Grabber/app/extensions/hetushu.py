"""
Extension for Hetushu / Hòa Đồ Thư (hetushu.com / hetubook.com / 和图书) - Chinese web novel site.

Structure (verified 2026-12-05):
  Book & ToC page: https://www.hetushu.com/book/{book_id}/index.html
  Chapter page:    https://www.hetushu.com/book/{book_id}/{chapter_id}.html
  Metadata:        .book_info (h2 title, author, cover, tags, .intro, status)
  Chapters:        dl#dir dd a (or .dir dd a, with multi-page catalog fallback)
  Content:         #content contains shuffled <div> paragraphs reordered at runtime by hetu.js.

Cloudflare & JS pipeline:
  1) Auto-discovers curl_cffi / cloudscraper / DrissionPage from Windows global Python.
  2) Tries curl_cffi (Chrome TLS/HTTP2 impersonation) -> cloudscraper/requests.
  3) Falls back to real Chrome/Edge (DrissionPage or zero-dependency stdlib CDP) to pass
     Cloudflare challenges, syncs cf_clearance cookies & User-Agent back to caller session
     (so cover_url downloads succeed), and reads hetu.js-ordered #content paragraphs.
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
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


cffi_requests = None
cloudscraper = None
ChromiumPage = None
ChromiumOptions = None
_LIBS_PROBED = False


def _discover_external_site_packages() -> None:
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
        candidates.extend(glob.glob(os.path.join(localappdata, "Programs", "Python", "Python3*", "Lib", "site-packages")))
    py_on_path = shutil.which("python")
    if py_on_path:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(py_on_path)), "Lib", "site-packages"))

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


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "無名", "无名", "和图书", "和圖書", "hetushu"}

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:www\.|m\.)?hetu(?:shu|book)\.com.*$",
    r"(?im)^.*?和[图圖][书書](?:网|網)?.*$",
    r"(?im)^.*?h\s*e\s*t\s*u\s*s\s*h\s*u.*$",
    r"(?im)^.*?(?:上一章|下一章|上一頁|下一頁|目录|目錄|返回目录|返回目錄|书签|書籤)$",
)

CLEAN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _find_browser_executable() -> str:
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
    for cmd in ("chrome", "google-chrome", "msedge", "microsoft-edge", "brave", "chromium"):
        found = shutil.which(cmd)
        if found:
            return found
    return ""


class _CDPWebSocket:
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
                raise ConnectionError("CDP handshake closed")
            header_bytes.extend(chunk)
        sep = header_bytes.index(b"\r\n\r\n") + 4
        if b"101" not in header_bytes[:sep].split(b"\r\n", 1)[0]:
            raise ConnectionError("CDP handshake failed")
        if sep < len(header_bytes):
            self._buf.extend(header_bytes[sep:])

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise EOFError("CDP closed")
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
        self._sock.sendall(header + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))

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
            if opcode == 0x9:
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0x8:
                raise EOFError("CDP closed")
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(data)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict = None) -> dict:
        self._msg_id += 1
        req_id = self._msg_id
        self._send_frame(json.dumps({"id": req_id, "method": method, "params": params or {}}).encode("utf-8"))
        while True:
            msg = json.loads(self._recv_message())
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass


class _StdlibCDPBrowser:
    """Controls local Chrome / Microsoft Edge via CDP using pure Python stdlib."""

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
        persistent = os.path.join(tempfile.gettempdir(), "hetushu_cdp_profile")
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
        tmp = tempfile.mkdtemp(prefix="hetushu_cdp_")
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
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
            raise RuntimeError("Không thể kết nối cổng CDP của Chrome/Edge.")

        self.ws = _CDPWebSocket(ws_url, timeout=30.0)
        self.ws.call("Page.enable")
        self.ws.call("Network.enable")

    def _collect_cookies_and_ua(self, url: str) -> tuple[dict[str, str], str]:
        cookies = {}
        ua = ""
        try:
            ck_res = self.ws.call("Network.getCookies", {"urls": [url]})
            for c in ck_res.get("cookies") or []:
                if c.get("name") and c.get("value"):
                    cookies[c["name"]] = c["value"]
            ua_res = self.ws.call("Runtime.evaluate", {"expression": "navigator.userAgent", "returnByValue": True})
            ua_val = (ua_res.get("result") or {}).get("value")
            if isinstance(ua_val, str) and ua_val.strip():
                ua = ua_val.strip()
        except Exception:
            pass
        return cookies, ua

    def fetch_html(self, url: str, is_blocked_fn, wait_seconds: float = 45.0) -> tuple[str, dict[str, str], str]:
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
                            "ready: document.readyState,"
                            "html: document.documentElement ? document.documentElement.outerHTML : ''"
                            "})"
                        ),
                        "returnByValue": True,
                    },
                )
                raw = ((res.get("result") or {}).get("value")) or ""
                if raw:
                    st = json.loads(raw)
                    cand = st.get("html") or ""
                    if cand:
                        html = cand
                    if st.get("ready") in ("interactive", "complete") and len(html) > 200 and not is_blocked_fn(200, html):
                        break
            except Exception:
                pass
            time.sleep(0.45)
        cookies, ua = self._collect_cookies_and_ua(url)
        return html, cookies, ua

    def fetch_chapter_ordered(self, url: str, is_blocked_fn, wait_seconds: float = 45.0) -> tuple[str, list[str], dict[str, str], str]:
        self.ensure_started()
        self.ws.call("Page.navigate", {"url": url})
        time.sleep(0.45)

        js_extract = """
        (() => {
            const html = document.documentElement ? document.documentElement.outerHTML : '';
            const box = document.querySelector('#content');
            if (!box) return JSON.stringify({ready: false, html, title: '', lines: []});
            const h2 = box.querySelector('h2') || document.querySelector('h2.h2, h1');
            const title = h2 ? (h2.textContent || '').trim() : '';
            const lines = [];
            let visibleCount = 0;
            for (const el of box.children) {
                const tag = el.tagName ? el.tagName.toLowerCase() : '';
                if (tag !== 'div' && tag !== 'p') continue;
                if (el.classList.contains('code') || el.classList.contains('mask')) continue;
                const st = window.getComputedStyle(el);
                if (st && (st.display === 'none' || st.visibility === 'hidden')) continue;
                const txt = (el.innerText || el.textContent || '').trim();
                if (!txt) continue;
                visibleCount++;
                lines.push(txt);
            }
            const ready = (visibleCount >= 2 && document.readyState === 'complete');
            return JSON.stringify({ready, html, title, lines});
        })()
        """
        deadline = time.time() + wait_seconds
        best_title = ""
        best_lines: list[str] = []
        while time.time() < deadline:
            try:
                res = self.ws.call("Runtime.evaluate", {"expression": js_extract, "returnByValue": True})
                raw = ((res.get("result") or {}).get("value")) or ""
                if raw:
                    data = json.loads(raw)
                    cand_html = data.get("html") or ""
                    if data.get("title"):
                        best_title = data["title"]
                    if data.get("lines"):
                        best_lines = data["lines"]
                    if data.get("ready") and not is_blocked_fn(200, cand_html):
                        break
            except Exception:
                pass
            time.sleep(0.4)
        cookies, ua = self._collect_cookies_and_ua(url)
        return best_title, best_lines, cookies, ua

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


class HetushuExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.2
    BROWSER_WAIT_SECONDS = 45

    def __init__(self):
        self._tls = threading.local()
        self._browser_lock = threading.Lock()
        self._drission_browser = None
        self._cdp_browser: _StdlibCDPBrowser = None
        self._cf_cookies: dict[str, str] = {}
        self._browser_ua: str = ""
        self._use_browser_directly: bool = False

    @property
    def name(self) -> str:
        return "Hetushu (和图书)"

    @property
    def site_url(self) -> str:
        return "https://www.hetushu.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["hetushu.com", "hetubook.com", "hetushu", "hetubook"]

    @property
    def icon(self) -> str:
        return "📖"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_book_id(url: str) -> str:
        m = re.search(r"/book/(\d+)", url or "", flags=re.IGNORECASE)
        return m.group(1) if m else ""

    @classmethod
    def _book_url(cls, url: str) -> str:
        clean = (url or "").strip().split("#")[0].split("?")[0]
        parsed = urlparse(clean)
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.hetushu.com'}"
        bid = cls._extract_book_id(clean)
        if bid:
            return f"{origin}/book/{bid}/index.html"
        return clean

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
        if session is None:
            return
        try:
            if self._cf_cookies and hasattr(session, "cookies"):
                session.cookies.update(self._cf_cookies)
            if self._browser_ua and hasattr(session, "headers"):
                session.headers["User-Agent"] = self._browser_ua
        except Exception:
            pass

    def _try_cffi(self, url: str, session=None, referer: str = None, retries: int = 2):
        self._sync_caller_cookies(session)
        try:
            cs = getattr(self._tls, "cffi_session", None)
            if cs is None:
                cs = cffi_requests.Session(impersonate="chrome")
                cs.headers["Accept-Language"] = "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7"
                self._tls.cffi_session = cs
            if self._cf_cookies:
                cs.cookies.update(self._cf_cookies)
            if "cf_clearance" in self._cf_cookies and self._browser_ua:
                cs.headers["User-Agent"] = self._browser_ua
        except Exception:
            return None

        headers = {"Referer": referer} if referer else None
        for attempt in range(retries + 1):
            try:
                resp = cs.get(url, headers=headers, timeout=self.REQUEST_TIMEOUT)
            except Exception:
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                return None

            if resp.status_code == 404:
                resp.raise_for_status()

            if not self._is_cloudflare_blocked(resp.status_code, resp.text):
                resp.encoding = "utf-8"
                try:
                    for k, v in cs.cookies.items():
                        if k and v:
                            self._cf_cookies[k] = v
                except Exception:
                    pass
                return resp.text

            if resp.status_code == 429 and attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            break
        return None

    def _try_requests_or_cloudscraper(self, url: str, session=None, referer: str = None, retries: int = 1):
        clients = []
        if cloudscraper is not None:
            try:
                cs = getattr(self._tls, "cloudscraper_session", None)
                if cs is None:
                    cs = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "mobile": False})
                    self._tls.cloudscraper_session = cs
                clients.append(cs)
            except Exception:
                pass
        if session is not None:
            clients.append(session)
        elif not clients:
            clients.append(requests.Session())

        req_headers = {
            "User-Agent": self._browser_ua or CLEAN_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7",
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
                    resp = client.get(url, headers=req_headers, timeout=self.REQUEST_TIMEOUT)
                except requests.RequestException:
                    if attempt < retries:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    break
                if resp.status_code >= 400 and resp.status_code not in (403, 429, 503):
                    resp.raise_for_status()
                if not self._is_cloudflare_blocked(resp.status_code, resp.text):
                    resp.encoding = "utf-8"
                    return resp.text
                if resp.status_code == 429 and attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                break
        return None

    def _ensure_drission_page(self):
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
        return self._drission_browser

    def _fetch_html_via_browser(self, url: str) -> str:
        with self._browser_lock:
            if ChromiumPage is not None:
                try:
                    page = self._ensure_drission_page()
                    page.get(url, retry=1, interval=1, timeout=30)
                    deadline = time.time() + self.BROWSER_WAIT_SECONDS
                    html = ""
                    while time.time() < deadline:
                        html = page.html or ""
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
                    if html and not self._is_cloudflare_blocked(200, html):
                        return html
                except Exception:
                    self._drission_browser = None

            exe = _find_browser_executable()
            if not exe:
                return ""
            if self._cdp_browser is None:
                self._cdp_browser = _StdlibCDPBrowser(exe)
            html, cookies, ua = self._cdp_browser.fetch_html(
                url, is_blocked_fn=self._is_cloudflare_blocked, wait_seconds=self.BROWSER_WAIT_SECONDS
            )
            if cookies:
                self._cf_cookies.update(cookies)
            if ua:
                self._browser_ua = ua
            return html

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        _ensure_optional_libs()

        if self._use_browser_directly:
            html = self._fetch_html_via_browser(url)
            if html and not self._is_cloudflare_blocked(200, html):
                self._push_cookies_to_caller(session)
                return html

        if cffi_requests is not None:
            html = self._try_cffi(url, session=session, referer=referer, retries=retries)
            if html is not None:
                self._push_cookies_to_caller(session)
                return html

        html = self._try_requests_or_cloudscraper(url, session=session, referer=referer, retries=1)
        if html is not None:
            self._push_cookies_to_caller(session)
            return html

        html = self._fetch_html_via_browser(url)
        if html and not self._is_cloudflare_blocked(200, html):
            if cffi_requests is None:
                self._use_browser_directly = True
            self._push_cookies_to_caller(session)
            return html

        raise RuntimeError(
            "Không thể vượt qua xác minh Cloudflare (403) của Hetushu "
            "(hãy kiểm tra cửa sổ Chrome/Edge vừa mở nếu có ô tích 'Verify you are human', rồi thử quét lại)."
        )

    def _fetch_chapter_via_browser(self, chapter_url: str, session=None) -> tuple[str, list[str]]:
        _ensure_optional_libs()
        with self._browser_lock:
            if ChromiumPage is not None:
                try:
                    page = self._ensure_drission_page()
                    page.get(chapter_url, retry=1, interval=1, timeout=30)
                    deadline = time.time() + self.BROWSER_WAIT_SECONDS
                    while time.time() < deadline:
                        html = page.html or ""
                        if html and not self._is_cloudflare_blocked(200, html):
                            res = page.run_js(
                                """
                                const box = document.querySelector('#content');
                                if (!box) return {ready: false, title: '', lines: []};
                                const h2 = box.querySelector('h2') || document.querySelector('h2.h2, h1');
                                const title = h2 ? (h2.textContent || '').trim() : '';
                                const lines = [];
                                for (const el of box.children) {
                                    const tag = el.tagName ? el.tagName.toLowerCase() : '';
                                    if (tag !== 'div' && tag !== 'p') continue;
                                    if (el.classList.contains('code') || el.classList.contains('mask')) continue;
                                    const st = window.getComputedStyle(el);
                                    if (st && (st.display === 'none' || st.visibility === 'hidden')) continue;
                                    const txt = (el.innerText || el.textContent || '').trim();
                                    if (txt) lines.push(txt);
                                }
                                return {ready: lines.length >= 2, title, lines};
                                """
                            )
                            if isinstance(res, dict) and res.get("ready"):
                                try:
                                    for c in page.cookies():
                                        if isinstance(c, dict) and c.get("name") and c.get("value"):
                                            self._cf_cookies[c["name"]] = c["value"]
                                    self._push_cookies_to_caller(session)
                                except Exception:
                                    pass
                                return str(res.get("title") or ""), list(res["lines"])
                        time.sleep(0.45)
                except Exception:
                    self._drission_browser = None

            exe = _find_browser_executable()
            if not exe:
                return "", []
            if self._cdp_browser is None:
                self._cdp_browser = _StdlibCDPBrowser(exe)
            title, lines, cookies, ua = self._cdp_browser.fetch_chapter_ordered(
                chapter_url, is_blocked_fn=self._is_cloudflare_blocked, wait_seconds=self.BROWSER_WAIT_SECONDS
            )
            if cookies:
                self._cf_cookies.update(cookies)
            if ua:
                self._browser_ua = ua
            self._push_cookies_to_caller(session)
            return title, lines

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _clean_line(txt: str) -> str:
        t = (txt or "").replace("\xa0", " ").strip()
        if not t:
            return ""
        for pat in WATERMARK_PATTERNS:
            t = re.sub(pat, "", t).strip()
        return t

    @classmethod
    def _text_to_html(cls, text: str) -> str:
        parts = []
        for ln in (text or "").replace("\r\n", "\n").splitlines():
            t = cls._clean_line(ln)
            if t:
                parts.append(f"<p>{html_lib.escape(t)}</p>")
        return "\n".join(parts)

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_url = self._book_url(url)
        soup = BeautifulSoup(self._get_html(book_url, session=session), "lxml")

        info_box = soup.select_one(".book_info") or soup

        title = ""
        for sel in (".book_info h2", "h2", "h1"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = el.get_text(" ", strip=True)
                break
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            title = re.split(r"[_\-|,，]", t)[0].strip()
        title = title or "Không rõ"

        author = ""
        for sel in (".book_info a[href*='author']", ".book_info div a", 'meta[property="og:novel:author"]'):
            el = soup.select_one(sel)
            if el:
                cand = (el.get("content") if el.name == "meta" else el.get_text(" ", strip=True)) or ""
                cand = cand.strip()
                if cand and cand.lower() not in PLACEHOLDER_AUTHORS:
                    author = cand
                    break
        if not author:
            m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r|｜]+)", info_box.get_text("\n", strip=True))
            if m_auth:
                author = m_auth.group(1).strip()
        if not author or author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        cover_url = ""
        img = info_box.select_one("img")
        if img and img.get("src"):
            cover_url = urljoin(book_url, img["src"].strip())
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content"):
                cover_url = urljoin(book_url, og_img["content"].strip())

        genres = []
        for a in info_box.select(".tag a, .tag span, a[href*='type=']"):
            g = a.get_text(" ", strip=True)
            if g and g not in genres and len(g) < 25:
                genres.append(g)

        status = ""
        box_classes = " ".join(info_box.get("class") or []).lower()
        box_text = info_box.get_text(" ", strip=True)
        if "finish" in box_classes or any(k in box_text for k in ("已完结", "已完結", "完本", "全本")):
            status = "Hoàn thành"
        elif any(k in box_text for k in ("连载", "連載", "更新中")):
            status = "Đang ra"

        description = ""
        intro_el = info_box.select_one(".intro, .description, #intro")
        if intro_el and intro_el.get_text(strip=True):
            description = self._text_to_html(intro_el.get_text("\n", strip=True))
        if not description:
            meta_desc = soup.select_one('meta[name="description"], meta[property="og:description"]')
            if meta_desc and meta_desc.get("content"):
                description = self._text_to_html(meta_desc["content"].strip())

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=book_url,
        )

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_url = self._book_url(url)
        bid = self._extract_book_id(book_url)

        seen = set()
        items: list[tuple[str, str]] = []
        visited_pages = set()
        next_page_url = book_url
        page_guard = 0

        while next_page_url and next_page_url not in visited_pages and page_guard < 30:
            visited_pages.add(next_page_url)
            page_guard += 1
            if page_guard > 1:
                time.sleep(self.PAGE_DELAY)

            soup = BeautifulSoup(self._get_html(next_page_url, session=session, referer=book_url), "lxml")
            links = soup.select("#dir dd a, .dir dd a")
            if not links:
                links = [
                    a for a in soup.find_all("a", href=True)
                    if re.search(rf"/book/{re.escape(bid)}/\d+\.html$", a["href"], flags=re.IGNORECASE)
                ]

            for a in links:
                href = urljoin(next_page_url, a.get("href", "").strip()).split("#")[0].split("?")[0]
                if not re.search(r"/\d+\.html$", href, flags=re.IGNORECASE):
                    continue
                if href in seen:
                    continue
                seen.add(href)
                title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                items.append((href, title))

            nxt = ""
            for a in soup.find_all("a", href=True):
                if a.get_text(" ", strip=True) in ("下一頁", "下一页"):
                    cand = urljoin(next_page_url, a["href"].strip()).split("#")[0]
                    if cand not in visited_pages and "catalog" in cand.lower():
                        nxt = cand
                        break
            next_page_url = nxt

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    @staticmethod
    def _decode_client_order(client_token: str) -> list[int]:
        if not client_token:
            return []
        try:
            decoded = base64.b64decode(client_token).decode("utf-8", errors="ignore")
            parts = re.split(r"[A-Z]+%", decoded)
            return [int(x) for x in parts if x.isdigit()]
        except Exception:
            return []

    def _extract_ordered_from_static_html(self, raw_html: str) -> tuple[str, list[str]]:
        soup = BeautifulSoup(raw_html, "lxml")
        box = soup.select_one("#content")
        if box is None:
            return "", []

        title = ""
        h2 = box.select_one("h2") or soup.select_one("h1, h2")
        if h2:
            title = re.sub(r"\s+", " ", h2.get_text(" ", strip=True)).strip()

        raw_divs = []
        star = 0
        seen_h2 = False
        for child in box.children:
            name = getattr(child, "name", None)
            if not name:
                continue
            if name == "h2":
                seen_h2 = True
                continue
            if name not in ("div", "p"):
                continue
            cls = " ".join(child.get("class") or []).lower()
            if "code" in cls or "mask" in cls:
                continue
            txt = self._clean_line(child.get_text(" ", strip=True))
            if not txt:
                continue
            if not seen_h2:
                star += 1
            raw_divs.append(txt)

        meta_client = soup.select_one('meta[name="client"]')
        order = self._decode_client_order(meta_client["content"]) if meta_client and meta_client.get("content") else []

        if order and len(raw_divs) > 0:
            reordered = [None] * (max(len(raw_divs), max(order) + 1))
            j = 0
            for val in order:
                if j >= len(raw_divs):
                    break
                if val < 5:
                    if val < len(reordered):
                        reordered[val] = raw_divs[j]
                else:
                    target = val - star
                    if 0 <= target < len(reordered):
                        reordered[target] = raw_divs[j]
                j += 1
            placed = {x for x in reordered if x is not None}
            ordered_lines = [x for x in reordered if x is not None]
            for d in raw_divs:
                if d not in placed:
                    ordered_lines.append(d)
            if ordered_lines:
                return title, ordered_lines

        return title, raw_divs

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        book_url = self._book_url(chapter_url)

        b_title, b_lines = self._fetch_chapter_via_browser(chapter_url, session=session)
        if b_lines:
            paras = []
            for ln in b_lines:
                clean = self._clean_line(ln)
                if clean:
                    paras.append(f"<p>{html_lib.escape(clean)}</p>")
            if paras:
                return ChapterContent(title=b_title, content_html="\n".join(paras))

        raw_html = self._get_html(chapter_url, session=session, referer=book_url)
        s_title, s_lines = self._extract_ordered_from_static_html(raw_html)
        paras = [f"<p>{html_lib.escape(ln)}</p>" for ln in s_lines if ln]
        return ChapterContent(title=s_title, content_html="\n".join(paras))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return self._book_url(base_url)