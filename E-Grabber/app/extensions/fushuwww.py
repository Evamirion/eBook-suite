"""
Extension for Fushuwww / Phụ Thư Võng (fushuwww.com / 腐书网) - Chinese web novel site.

URL patterns supported:
  Book page:    http://www.fushuwww.com/books/{book_id}.html
  Chapter page: http://www.fushuwww.com/books/{book_id}/{chapter_id}.html
                (or /{book_id}/{chapter_id}.html; supports multi-page chapters & paginated ToC)
  HTTP layer:   UTF-8/GB18030/Big5 auto-decoding + 3-tier anti-bot bypass
                (curl_cffi -> cloudscraper/requests -> DrissionPage / stdlib CDP)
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
from bs4 import BeautifulSoup, Comment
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




PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "無名", "无名", "fushuwww", "腐书网"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, select, option, svg, "
    "nav, header, footer, .ads, .ad, .advertisement, .bottem1, .bottem2, .page_chapter, "
    ".read_nav, .page_nav, .chapter_nav, .prenext, .txtinfo, #playerror"
)

NAV_TEXT_RE = re.compile(
    r"^(?:上一章|上一页|上一頁|下一章|下一页|下一頁|返回目录|目录|目錄|返回书页|加入书签|投推荐票|章节目录|首页)$"
)

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:www\.|m\.)?fushuwww\.com.*$",
    r"(?im)^.*?腐[书書](?:网|網)?.*$",
    r"(?im)^.*?(?:天才一秒记住|请记住本书首发域名|手机版阅读网址).*$",
    r"(?im)^.*?(?:本章未完|点击下一页继续阅读).*$",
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
    def __init__(self, executable: str):
        self.executable = executable
        self.proc = None
        self.port = None
        self.ws: _CDPWebSocket = None
        self.profile_dir = None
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
        self.profile_dir = tempfile.mkdtemp(prefix="fushuwww_cdp_")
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

        cookies, ua = {}, ""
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
        if self.profile_dir and os.path.isdir(self.profile_dir):
            shutil.rmtree(self.profile_dir, ignore_errors=True)
            self.profile_dir = None


class FushuwwwExtension(BaseExtension):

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
        return "Fushuwww (腐书网)"

    @property
    def site_url(self) -> str:
        return "https://www.fushuwww.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["fushuwww.com", "www.fushuwww.com", "fushuwww"]

    @property
    def icon(self) -> str:
        return "📖"

    def can_handle(self, url: str) -> bool:
        return "fushuwww" in (url or "").lower()

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_book_id(url: str) -> str:
        clean = (url or "").strip().split("#")[0].split("?")[0]
        m = re.search(r"/(?:books|book)/(\d+)", clean, flags=re.IGNORECASE)
        if m:
            return m.group(1)
        # Chapter URL pattern: /{dir}/{book_id}/{chapter_id}(_2).html
        m_chap = re.search(r"/\d+/(\d+)/\d+(?:_\d+)?\.html?$", clean, flags=re.IGNORECASE)
        if m_chap:
            return m_chap.group(1)
        m2 = re.search(r"/(\d+)(?:_\d+)?\.html?$", clean)
        return m2.group(1) if m2 else ""

    @classmethod
    def _origin(cls, url: str) -> str:
        parsed = urlparse(url or "")
        return f"{parsed.scheme or 'http'}://{parsed.netloc or 'www.fushuwww.com'}"

    @classmethod
    def _book_url(cls, url: str) -> str:
        origin = cls._origin(url)
        bid = cls._extract_book_id(url)
        if bid:
            return f"{origin}/books/{bid}.html"
        return (url or "").strip().split("#")[0].split("?")[0]

    # ───────────────────────── HTTP & encoding helpers ─────────────────────────

    @staticmethod
    def _decode_bytes(raw: bytes) -> str:
        raw = raw or b""
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
        if m:
            enc = m.group(1).strip().lower()
            if enc in ("gb2312", "gbk", "gb18030"):
                return raw.decode("gb18030", errors="replace")
            if enc in ("big5", "big5-hkscs", "cp950"):
                return raw.decode("big5", errors="replace")
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("gb18030", errors="replace")

    @staticmethod
    def _is_blocked(status_code: int, html: str = "") -> bool:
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
        ):
            return True
        return False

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

    def _try_cffi(self, url: str, referer: str = None, retries: int = 2):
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
            html = self._decode_bytes(resp.content)
            if not self._is_blocked(resp.status_code, html):
                try:
                    for k, v in cs.cookies.items():
                        if k and v:
                            self._cf_cookies[k] = v
                except Exception:
                    pass
                return html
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
                html = self._decode_bytes(resp.content)
                if not self._is_blocked(resp.status_code, html):
                    return html
                break
        return None

    def _fetch_via_browser(self, url: str) -> str:
        with self._browser_lock:
            if ChromiumPage is not None:
                try:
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
                        html = page.html or ""
                        if html and not self._is_blocked(200, html):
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
                    if html and not self._is_blocked(200, html):
                        return html
                except Exception:
                    self._drission_browser = None

            exe = _find_browser_executable()
            if not exe:
                return ""
            if self._cdp_browser is None:
                self._cdp_browser = _StdlibCDPBrowser(exe)
            html, cookies, ua = self._cdp_browser.fetch(
                url, is_blocked_fn=self._is_blocked, wait_seconds=self.BROWSER_WAIT_SECONDS
            )
            if cookies:
                self._cf_cookies.update(cookies)
            if ua:
                self._browser_ua = ua
            return html

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        _ensure_optional_libs()

        if self._use_browser_directly:
            html = self._fetch_via_browser(url)
            if html and not self._is_blocked(200, html):
                self._push_cookies_to_caller(session)
                return html

        if cffi_requests is not None:
            html = self._try_cffi(url, referer=referer, retries=retries)
            if html is not None:
                self._push_cookies_to_caller(session)
                return html

        html = self._try_requests_or_cloudscraper(url, session=session, referer=referer, retries=1)
        if html is not None:
            self._push_cookies_to_caller(session)
            return html

        html = self._fetch_via_browser(url)
        if html and not self._is_blocked(200, html):
            if cffi_requests is None:
                self._use_browser_directly = True
            self._push_cookies_to_caller(session)
            return html

        raise RuntimeError(f"Không thể tải trang từ {url} (bị chặn truy cập hoặc lỗi mạng).")

    def _soup(self, url: str, session=None, referer: str = None) -> BeautifulSoup:
        return BeautifulSoup(self._get_html(url, session=session, referer=referer), "lxml")

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _clean_text(raw: str) -> str:
        cleaned = (raw or "").replace("\xa0", " ")
        for pat in WATERMARK_PATTERNS:
            cleaned = re.sub(pat, "", cleaned)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    @classmethod
    def _text_to_html(cls, text: str) -> str:
        parts = []
        for ln in (text or "").replace("\r\n", "\n").splitlines():
            t = cls._clean_text(ln)
            if t:
                parts.append(f"<p>{html_lib.escape(t)}</p>")
        return "\n".join(parts)

    @staticmethod
    def _meta(soup: BeautifulSoup, prop_or_name: str) -> str:
        el = soup.select_one(f'meta[property="{prop_or_name}"], meta[name="{prop_or_name}"]')
        return (el.get("content") or "").strip() if el else ""

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_url = self._book_url(url)
        soup = self._soup(book_url, session)
        bid = self._extract_book_id(book_url)

        # Title
        title = self._meta(soup, "og:novel:book_name") or self._meta(soup, "og:title")
        if not title:
            for sel in ("#info h1", ".bookinfo h1", ".book-info h1", ".info h1", "h1"):
                el = soup.select_one(sel)
                if el and el.get_text(" ", strip=True):
                    title = el.get_text(" ", strip=True)
                    break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|,，(（]", soup.title.string.strip())[0].strip()
        title = title or "Không rõ"

        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        # Author
        author = self._meta(soup, "og:novel:author")
        if not author:
            for sel in ("#info p a", 'a[href*="author"]', ".author"):
                el = soup.select_one(sel)
                if el and el.get_text(" ", strip=True):
                    cand = el.get_text(" ", strip=True)
                    if cand.lower() not in PLACEHOLDER_AUTHORS:
                        author = cand
                        break
        if not author:
            m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r|｜]+)", page_text)
            if m_auth:
                author = re.split(r"\s+(?:类\s*别|分\s*类|状\s*态|更\s*新|字\s*数)", m_auth.group(1).strip())[0].strip()
        if not author or author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        # Cover URL
        cover_url = self._meta(soup, "og:image")
        if cover_url:
            cover_url = urljoin(book_url, cover_url)
        else:
            for sel in ("#fmimg img", ".bookimg img", ".cover img", ".book_img img"):
                img = soup.select_one(sel)
                if img and (img.get("src") or img.get("data-src")):
                    cover_url = urljoin(book_url, (img.get("src") or img.get("data-src")).strip())
                    break
        if not cover_url:
            for img in soup.find_all("img"):
                src = (img.get("src") or img.get("data-src") or "").strip()
                if not src or src.startswith("data:") or src.lower().endswith(".svg"):
                    continue
                low = src.lower()
                if any(k in low for k in ("cover", "files/article/image", "upload", "pic")) or (bid and bid in low):
                    if "logo" not in low and "icon" not in low:
                        cover_url = urljoin(book_url, src)
                        break

        # Genres
        genres = []
        og_cat = self._meta(soup, "og:novel:category")
        if og_cat:
            genres.append(og_cat)
        else:
            m_cat = re.search(r"(?:类\s*别|分\s*类)\s*[：:]\s*([^\n\r|｜]+)", page_text)
            if m_cat:
                c = m_cat.group(1).strip()
                if c and len(c) < 25:
                    genres.append(c)
        if not genres:
            for a in soup.select(".con_top a, .crumbs a, .breadcrumb a"):
                g = a.get_text(" ", strip=True)
                if g and g not in ("首页", "腐书网", title) and g not in genres and len(g) < 25:
                    genres.append(g)

        # Status
        st_str = self._meta(soup, "og:novel:status") or page_text
        status = ""
        if any(k in st_str for k in ("完结", "完結", "完本", "全本", "已完成")):
            status = "Hoàn thành"
        elif any(k in st_str for k in ("连载", "連載", "更新中")):
            status = "Đang ra"

        # Description
        description = ""
        for sel in ("#intro", ".intro", ".bookintro", ".desc", ".synopsis", '[itemprop="description"]'):
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) >= 4:
                description = self._text_to_html(el.get_text("\n", strip=True))
                break
        if not description:
            og_desc = self._meta(soup, "og:description") or self._meta(soup, "description")
            if og_desc:
                description = self._text_to_html(og_desc)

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

    def _extract_toc_from_soup(self, soup: BeautifulSoup, page_url: str, bid: str) -> list[tuple[str, str]]:
        # Primary Fushuwww chapter list container: <div class="f_mr fs16 det-con-ol oh"><ol id="chapterList">
        ol_list = soup.select_one("#chapterList, .det-con-ol ol, .det-con-ol")
        if ol_list is not None:
            res = self._filter_chapter_links(ol_list.find_all("a", href=True), page_url, bid)
            if res:
                return res

        for container in soup.select("#list, .listmain, #chapterlist, .chapter-list, .chapterlist, .mulu, .zjlist"):
            dl = container.find("dl") or container
            dts = dl.find_all("dt")
            if len(dts) >= 2:
                links = []
                for sib in dts[1].find_next_siblings(["dd", "li"]):
                    a = sib.find("a", href=True)
                    if a:
                        links.append(a)
                if links:
                    return self._filter_chapter_links(links, page_url, bid)
            links = container.select("dd a, li a") or container.find_all("a", href=True)
            res = self._filter_chapter_links(links, page_url, bid)
            if res:
                return res

        return self._filter_chapter_links(soup.find_all("a", href=True), page_url, bid)

    @staticmethod
    def _is_non_toc_link(a, title: str) -> bool:
        """O(1) check to skip '立即阅读', 'TXT下载', or '最新章节：...' links without scanning large containers."""
        if re.match(r"^(?:立即阅读|立即閱讀|开始阅读|開始閱讀|继续阅读|繼續閱讀|从头阅读|TXT下载|TXT下載)$", title, flags=re.IGNORECASE):
            return True

        # O(1) check on immediate previous sibling text node (e.g. "最新章节： <a ...>")
        prev = a.previous_sibling
        if prev is not None and isinstance(prev, str):
            if re.search(r"最\s*新\s*章\s*[节節]\s*[：:]?", prev):
                return True

        parent = a.parent
        for _ in range(2):
            if parent is None:
                break
            p_cls = " ".join(parent.get("class") or []).lower()
            p_id = (parent.get("id") or "").lower()
            if any(k in p_cls or k in p_id for k in ("latest", "newchap", "lastchap", "bookinfo", "book-info", "read-btn")):
                return True
            # Only inspect text on small inline/row wrappers, never on <ul>/<dl>/<div>/<section> chapter lists
            if parent.name in ("p", "span", "li", "dd", "dt") and len(parent.contents) <= 6:
                ptxt = parent.get_text(" ", strip=True)
                if len(ptxt) < 160 and re.search(r"最\s*新\s*章\s*[节節]\s*[：:]", ptxt):
                    return True
            parent = parent.parent
        return False

    @classmethod
    def _filter_chapter_links(cls, links, page_url: str, bid: str) -> list[tuple[str, str]]:
        seen = set()
        items: list[tuple[str, str]] = []
        for a in links:
            raw_href = (a.get("href") or "").strip()
            if not raw_href or raw_href.startswith(("javascript:", "#")):
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            if cls._is_non_toc_link(a, title):
                continue
            href = urljoin(page_url, raw_href).split("#")[0].split("?")[0]
            path = urlparse(href).path
            low_path = path.lower()
            if not re.search(r"/\d+\.html?$", path, flags=re.IGNORECASE):
                continue
            if bid and re.search(rf"/(?:books|book)/{re.escape(bid)}(?:_\d+)?\.html?$", path, flags=re.IGNORECASE):
                continue
            if any(tok in low_path for tok in ("/index_", "/list_", "/page_", "/catalog")):
                continue
            if bid and f"/{bid}/" not in path:
                continue
            if href in seen:
                continue
            seen.add(href)
            items.append((href, title))
        return items

    @staticmethod
    def _discover_toc_pages(soup: BeautifulSoup, cur_url: str, book_url: str, bid: str) -> list[str]:
        discovered: list[str] = []
        seen = set()

        def _add(u: str):
            if not u:
                return
            u_clean = urljoin(cur_url, u.strip()).split("#")[0]
            if not u_clean or u_clean == book_url or u_clean in seen:
                return
            if bid and bid not in u_clean:
                return
            seen.add(u_clean)
            discovered.append(u_clean)

        for sel in soup.find_all("select"):
            opts = sel.find_all("option")
            if len(opts) >= 2:
                vals = [(o.get("value") or "").strip() for o in opts if (o.get("value") or "").strip()]
                if vals and any(
                    (bid and bid in v) or "page=" in v.lower() or "index_" in v.lower() or re.search(r"_\d+\.html", v)
                    for v in vals
                ):
                    for v in vals:
                        _add(v)

        next_label_re = re.compile(r"^(?:下一页|下一頁|下页|下頁|Next)(?:\s*[>»]+)?$", re.IGNORECASE)
        for a in soup.find_all("a", href=True):
            txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            if next_label_re.match(txt) or txt in (">", ">>", "»"):
                raw_h = a["href"].strip()
                if txt in (">", ">>", "»") and not any(
                    k in raw_h.lower() for k in ("page=", "index_", f"{bid}_", "/list")
                ):
                    continue
                _add(raw_h)

        page_containers = soup.select(
            ".pagelist, .pages, .page, .pager, .pagination, .listpage, .index-container, [class*='page']"
        )
        candidate_links = []
        for c in page_containers:
            candidate_links.extend(c.find_all("a", href=True))
        if not candidate_links:
            candidate_links = soup.find_all("a", href=True)

        numbered_urls: list[tuple[int, str]] = []
        for a in candidate_links:
            raw_h = (a.get("href") or "").strip()
            if not raw_h or raw_h.startswith(("javascript:", "#")):
                continue
            full_h = urljoin(cur_url, raw_h).split("#")[0]
            if bid and bid not in full_h:
                continue
            m_sub = re.search(rf"/(?:books|book)/{re.escape(bid)}_(\d+)\.html?$", full_h, flags=re.IGNORECASE)
            m_idx = re.search(rf"/{re.escape(bid)}/(?:index|list|page)_(\d+)\.html?$", full_h, flags=re.IGNORECASE)
            m_qs = re.search(r"[?&](?:page|p)=(\d+)", full_h, flags=re.IGNORECASE)
            m = m_sub or m_idx or m_qs
            if m:
                numbered_urls.append((int(m.group(1)), full_h))

        if numbered_urls:
            numbered_urls.sort(key=lambda x: x[0])
            max_p = numbered_urls[-1][0]
            sample_u = numbered_urls[-1][1]
            if max_p <= 300:
                if re.search(rf"/books/{re.escape(bid)}_\d+\.html?$", sample_u, flags=re.IGNORECASE):
                    base_ext = ".html" if sample_u.lower().endswith(".html") else ".htm"
                    origin = f"{urlparse(cur_url).scheme}://{urlparse(cur_url).netloc}"
                    for n in range(2, max_p + 1):
                        _add(f"{origin}/books/{bid}_{n}{base_ext}")
                elif re.search(r"[?&](?:page|p)=\d+", sample_u, flags=re.IGNORECASE):
                    for n in range(2, max_p + 1):
                        _add(re.sub(r"([?&](?:page|p)=)\d+", rf"\g<1>{n}", sample_u, flags=re.IGNORECASE))
            for _, u in numbered_urls:
                _add(u)

        return discovered

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_url = self._book_url(url)
        bid = self._extract_book_id(book_url)

        seen_chaps = set()
        items: list[tuple[str, str]] = []
        visited_pages = set()
        queue: list[str] = [book_url]
        guard = 0

        while queue and guard < 300:
            cur_page = queue.pop(0)
            if cur_page in visited_pages:
                continue
            visited_pages.add(cur_page)
            guard += 1
            if guard > 1:
                time.sleep(self.PAGE_DELAY)

            soup = self._soup(cur_page, session=session, referer=book_url)

            if guard == 1:
                for a in soup.find_all("a", href=True):
                    txt = a.get_text(" ", strip=True)
                    if any(k in txt for k in ("全部章节", "章节目录", "完整目录", "查看目录")):
                        cand = urljoin(book_url, a["href"].strip()).split("#")[0]
                        if cand and cand != book_url and cand not in visited_pages:
                            cat_soup = self._soup(cand, session=session, referer=book_url)
                            cat_items = self._extract_toc_from_soup(cat_soup, cand, bid)
                            if cat_items:
                                soup = cat_soup
                                cur_page = cand
                                visited_pages.add(cand)
                                break

            page_items = self._extract_toc_from_soup(soup, cur_page, bid)
            for href, title in page_items:
                if href not in seen_chaps:
                    seen_chaps.add(href)
                    items.append((href, title))

            for nxt_u in self._discover_toc_pages(soup, cur_page, book_url, bid):
                if nxt_u not in visited_pages and nxt_u not in queue:
                    queue.append(nxt_u)

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def _extract_single_page_content(self, soup: BeautifulSoup) -> tuple[str, list[str]]:
        title = ""
        for sel in (".bookname h1", ".read_title h1", ".txtnav h1", "h1"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|]", soup.title.string.strip())[0].strip()

        candidates = []
        for sel in ("#content", "#chaptercontent", "#BookText", ".read-content", ".chapter-content", ".txtnav", ".content", "article"):
            for el in soup.select(sel):
                if len(el.get_text(strip=True)) >= 3:
                    candidates.append(el)

        if not candidates:
            scored = []
            for div in soup.find_all("div"):
                if div.find_parent(["nav", "header", "footer"]):
                    continue
                if len(div.find_all("a")) > 10:
                    continue
                p_cnt = len(div.find_all("p", recursive=False))
                br_cnt = len(div.find_all("br"))
                t_len = len(div.get_text(strip=True))
                score = p_cnt * 150 + br_cnt * 60 + t_len
                if (p_cnt >= 2 or br_cnt >= 3 or t_len >= 100) and t_len >= 40:
                    scored.append((score, div))
            scored.sort(key=lambda x: x[0], reverse=True)
            candidates = [d for _, d in scored[:3]]

        best_paras: list[str] = []
        best_chars = 0
        for cand in candidates:
            work = BeautifulSoup(str(cand), "lxml")
            root = work.body or work
            for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
                comment.extract()
            for junk in root.select(JUNK_SELECTORS):
                junk.decompose()
            for h1 in root.find_all("h1"):
                h1.decompose()
            for a in list(root.find_all("a")):
                if NAV_TEXT_RE.match(a.get_text(" ", strip=True)) or "fushuwww" in (a.get("href") or "").lower():
                    a.decompose()
            for br in root.find_all("br"):
                br.replace_with("\n")

            paras = []
            p_tags = root.find_all("p")
            if len(p_tags) >= 2:
                for p in p_tags:
                    txt = self._clean_text(p.get_text(" ", strip=True))
                    if txt and not NAV_TEXT_RE.match(txt):
                        paras.append(f"<p>{html_lib.escape(txt)}</p>")
            else:
                raw_txt = self._clean_text(root.get_text("\n"))
                for ln in raw_txt.splitlines():
                    t = ln.replace("\xa0", " ").strip()
                    if t and not NAV_TEXT_RE.match(t):
                        paras.append(f"<p>{html_lib.escape(t)}</p>")

            chars = sum(len(x) for x in paras)
            if chars > best_chars:
                best_chars = chars
                best_paras = paras
            if len(paras) >= 3 and chars >= 100:
                break

        return title, best_paras

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        book_url = self._book_url(chapter_url)
        cur_path = urlparse(chapter_url.split("#")[0].split("?")[0]).path
        base_path_stem = re.sub(r"(?:_\d+)?\.html?$", "", cur_path, flags=re.IGNORECASE)
        sub_path_re = re.compile(rf"^{re.escape(base_path_stem)}_(\d+)\.html?$", flags=re.IGNORECASE)

        all_paras: list[str] = []
        title = ""
        visited_paths = set()
        cur_url = chapter_url
        guard = 0

        while cur_url and guard < 30:
            c_path = urlparse(cur_url.split("#")[0].split("?")[0]).path
            if c_path in visited_paths:
                break
            visited_paths.add(c_path)
            guard += 1
            if guard > 1:
                time.sleep(self.PAGE_DELAY)

            soup = self._soup(cur_url, session=session, referer=book_url)
            p_title, paras = self._extract_single_page_content(soup)
            if not title and p_title:
                title = p_title
            all_paras.extend(paras)

            nxt = ""
            for a in soup.find_all("a", href=True):
                cand = urljoin(cur_url, a["href"].strip()).split("#")[0].split("?")[0]
                cand_path = urlparse(cand).path
                if sub_path_re.match(cand_path) and cand_path not in visited_paths:
                    nxt = cand
                    break
            cur_url = nxt

        return ChapterContent(title=title, content_html="\n".join(all_paras))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        origin = self._origin(base_url)
        bid = self._extract_book_id(base_url)
        if bid:
            return f"{origin}/books/{bid}/{chapter_num}.html"
        return self._book_url(base_url)