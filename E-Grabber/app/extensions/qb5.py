"""
Extension for QB5 / Toàn Bản Tiểu Thuyết Võng (qb5.io / 全本小说网) - Chinese web novel site.

URL patterns supported:
  Book page:    https://www.qb5.io/xs-{book_id}/  (or /xs-{book_id}.html)
  Chapter page: https://www.qb5.io/xs-{book_id}/{chapter_id}.html
                (supports multi-page chapters _2.html, paginated ToC, UTF-8/GB18030 decoding,
                and 3-tier anti-bot bypass: curl_cffi -> cloudscraper/requests -> DrissionPage/CDP)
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


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "無名", "无名", "qb5", "全本小说网"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, select, option, svg, "
    "nav, header, footer, aside, .ads, .ad, .advertisement, .bottem, .bottem1, .bottem2, "
    ".read_nav, .page_nav, .chapter_nav, .prenext, .page_chapter, .txtinfo"
)

NAV_TEXT_RE = re.compile(
    r"^(?:上一章|上一页|上一頁|下一章|下一页|下一頁|返回目录|目录|目錄|返回书页|加入书签|投推荐票|章节目录|首页)$"
)

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:www\.|m\.)?qb5\.io.*$",
    r"(?im)^.*?全本小说网.*$",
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
        persistent = os.path.join(tempfile.gettempdir(), "qb5_cdp_profile")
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
        tmp = tempfile.mkdtemp(prefix="qb5_cdp_")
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
                    ready = st.get("ready")
                    if len(html) > 200 and not is_blocked_fn(200, html):
                        if ready == "complete" or (ready == "interactive" and time.time() >= deadline - 2.0):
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
        if self._temp_profile and self.profile_dir and os.path.isdir(self.profile_dir):
            shutil.rmtree(self.profile_dir, ignore_errors=True)
            self.profile_dir = None


class Qb5Extension(BaseExtension):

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
        return "QB5 (全本小说网)"

    @property
    def site_url(self) -> str:
        return "https://www.qb5.io"

    @property
    def supported_domains(self) -> list[str]:
        return ["qb5.io", "www.qb5.io", "m.qb5.io", "qb5"]

    @property
    def icon(self) -> str:
        return "📘"

    def can_handle(self, url: str) -> bool:
        return "qb5.io" in (url or "").lower()

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_book_id(url: str) -> str:
        clean = (url or "").strip().split("#")[0].split("?")[0]
        m = re.search(r"/(?:xs-|book_|book/)(\d+)", clean, flags=re.IGNORECASE)
        return m.group(1) if m else ""

    @classmethod
    def _origin(cls, url: str) -> str:
        parsed = urlparse(url or "")
        return f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.qb5.io'}"

    @classmethod
    def _book_url(cls, url: str) -> str:
        origin = cls._origin(url)
        bid = cls._extract_book_id(url)
        if bid:
            return f"{origin}/xs-{bid}/"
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

    def _fetch_via_browser_with_load_more(self, url: str, bid: str = "") -> str:
        js_trigger = (
            "(function(){"
            "var btn = document.querySelector('[onclick*=\"load_more\"], .load_more, #load_more');"
            "if (btn && typeof btn.click === 'function') { btn.click(); return 'clicked'; }"
            f"if (typeof load_more === 'function') {{ load_more('{bid}'); return 'called'; }}"
            "return 'none';"
            "})()"
        )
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
                    if html and "load_more" in html:
                        init_links = len(re.findall(r"<a\b[^>]*href=", html, flags=re.IGNORECASE))
                        try:
                            page.run_js(js_trigger)
                        except Exception:
                            pass
                        exp_deadline = time.time() + 15.0
                        stable = 0
                        last_cnt = init_links
                        while time.time() < exp_deadline:
                            time.sleep(0.5)
                            cur_html = page.html or ""
                            cur_cnt = len(re.findall(r"<a\b[^>]*href=", cur_html, flags=re.IGNORECASE))
                            if cur_cnt > init_links + 5:
                                html = cur_html
                                if cur_cnt == last_cnt:
                                    stable += 1
                                    if stable >= 2:
                                        break
                                else:
                                    stable = 0
                                    last_cnt = cur_cnt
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
            if html and "load_more" in html and self._cdp_browser.ws is not None:
                init_links = len(re.findall(r"<a\b[^>]*href=", html, flags=re.IGNORECASE))
                try:
                    self._cdp_browser.ws.call("Runtime.evaluate", {"expression": js_trigger, "returnByValue": True})
                    exp_deadline = time.time() + 15.0
                    stable = 0
                    last_cnt = init_links
                    while time.time() < exp_deadline:
                        time.sleep(0.5)
                        res = self._cdp_browser.ws.call(
                            "Runtime.evaluate",
                            {"expression": "document.documentElement ? document.documentElement.outerHTML : ''", "returnByValue": True},
                        )
                        cur_html = (res.get("result") or {}).get("value") or ""
                        cur_cnt = len(re.findall(r"<a\b[^>]*href=", cur_html, flags=re.IGNORECASE))
                        if cur_cnt > init_links + 5:
                            html = cur_html
                            if cur_cnt == last_cnt:
                                stable += 1
                                if stable >= 2:
                                    break
                            else:
                                stable = 0
                                last_cnt = cur_cnt
                except Exception:
                    pass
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

        raise RuntimeError(f"Không thể tải trang từ {url} (bị chặn hoặc lỗi mạng).")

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

        title = self._meta(soup, "og:novel:book_name") or self._meta(soup, "og:title")
        if not title:
            for sel in ("#info h1", ".bookinfo h1", ".info h1", "h1"):
                el = soup.select_one(sel)
                if el and el.get_text(" ", strip=True):
                    title = el.get_text(" ", strip=True)
                    break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|,，(（]", soup.title.string.strip())[0].strip()
        title = title or "Không rõ"

        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        author = self._meta(soup, "og:novel:author")
        if not author:
            for sel in ('a[href*="author"]', ".author", "#info p a"):
                el = soup.select_one(sel)
                if el and el.get_text(" ", strip=True):
                    cand = re.sub(r"^作\s*者\s*[：:]?\s*", "", el.get_text(" ", strip=True)).strip()
                    if cand.lower() not in PLACEHOLDER_AUTHORS:
                        author = cand
                        break
        if not author:
            m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r|｜]+)", page_text)
            if m_auth:
                author = re.split(r"\s+(?:类\s*别|分\s*类|状\s*态|更\s*新|字\s*數|字\s*数)", m_auth.group(1).strip())[0].strip()
        if not author or author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        cover_url = self._meta(soup, "og:image")
        if cover_url:
            cover_url = urljoin(book_url, cover_url)
        else:
            for sel in ("#fmimg img", ".bookimg img", ".cover img", ".img img"):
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

        genres = []
        og_cat = self._meta(soup, "og:novel:category")
        if og_cat:
            genres.append(og_cat)
        for a in soup.select(".con_top a, .crumbs a, .breadcrumb a, .tags a, a[href*='sort']"):
            g = a.get_text(" ", strip=True)
            if g and g not in ("首页", "全本小说网", "连载中", "已完结", title) and g not in genres and len(g) < 25:
                genres.append(g)

        st_str = self._meta(soup, "og:novel:status") or page_text
        status = ""
        if any(k in st_str for k in ("完结", "完結", "完本", "全本", "已完成")):
            status = "Hoàn thành"
        elif any(k in st_str for k in ("连载", "連載", "更新中")):
            status = "Đang ra"

        description = ""
        for sel in ("#intro", ".intro", ".bookintro", ".description", ".synopsis", '[itemprop="description"]'):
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

    @staticmethod
    def _is_non_toc_link(a, title: str) -> bool:
        if re.match(r"^(?:立即阅读|立即閱讀|开始阅读|開始閱讀|继续阅读|繼續閱讀|从头阅读|TXT下载|上一页|上一頁|下一页|下一頁|首页|首頁|尾页|尾頁|末页|末頁)$", title, flags=re.IGNORECASE):
            return True
        prev = a.previous_sibling
        if prev is not None and isinstance(prev, str):
            if re.search(r"最\s*新\s*章\s*[節节]\s*[：:]?", prev):
                return True
        parent = a.parent
        for _ in range(2):
            if parent is None:
                break
            p_cls = " ".join(parent.get("class") or []).lower()
            p_id = (parent.get("id") or "").lower()
            if any(k in p_cls or k in p_id for k in ("latest", "newchap", "lastchap", "read-btn", "pagelist", "pagination", "fenye", "listpage")):
                return True
            if parent.name in ("p", "span", "li", "dd", "dt") and len(parent.contents) <= 6:
                ptxt = parent.get_text(" ", strip=True)
                if len(ptxt) < 160 and re.search(r"最\s*新\s*章\s*[節节]\s*[：:]", ptxt):
                    return True
            parent = parent.parent
        return False

    @classmethod
    def _filter_chapter_links(
        cls, links, page_url: str, bid: str, strict_bid: bool = True
    ) -> list[tuple[str, str]]:
        seen = set()
        seen_paths = set()
        items: list[tuple[str, str]] = []
        base_netloc = urlparse(page_url).netloc.lower()
        for a in links:
            raw_href = (a.get("href") or "").strip()
            if not raw_href or raw_href.startswith(("javascript:", "#")):
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            if cls._is_non_toc_link(a, title):
                continue
            href = urljoin(page_url, raw_href).split("#")[0].split("?")[0]
            parsed = urlparse(href)
            if base_netloc and parsed.netloc and parsed.netloc.lower() != base_netloc:
                continue
            low_path = parsed.path.lower()
            if not low_path or low_path == "/":
                continue
            if any(seg in low_path for seg in ("/sort", "/top", "/rank", "/search", "/author", "/tag", "/login", "/register", "/user", "/shuku", "/quanben", "/wanben", "/index_")):
                continue
            if re.search(r"/(?:dir|all|list|mulu|catalog)(?:_\d+)?(?:\.html?|/)?$", low_path):
                continue
            if bid and re.search(rf"^/(?:xs-|book_|book/|novel/)?{re.escape(bid)}/?$", low_path):
                continue
            if strict_bid and bid:
                if not re.search(
                    rf"(?:^|/)[^/]*{re.escape(bid)}[-/_][a-z0-9_-]+(?:\.html?|/)?$",
                    low_path,
                ):
                    continue
            else:
                if not re.search(r"/[a-z0-9_-]+\.html?$|/\d+/?$", low_path):
                    continue
            m_sub = re.search(r"^(.+)_(\d+)(\.html?)$", low_path)
            if m_sub and int(m_sub.group(2)) >= 2:
                base_candidate = m_sub.group(1) + m_sub.group(3)
                if base_candidate in seen_paths:
                    continue
            if href in seen:
                continue
            seen.add(href)
            seen_paths.add(low_path)
            items.append((href, title))
        return items

    @staticmethod
    def _collect_dl_links(dl) -> list:
        dts = dl.find_all("dt")
        if dts:
            first_dt_txt = dts[0].get_text(" ", strip=True)
            if len(dts) >= 2 and re.search(r"最\s*新|更\s*新|latest|recent", first_dt_txt, flags=re.IGNORECASE):
                dt_links = []
                for sib in dts[1].find_next_siblings(["dd", "li"]):
                    a = sib.find("a", href=True)
                    if a:
                        dt_links.append(a)
                if dt_links:
                    return dt_links
        return dl.find_all("a", href=True)

    def _extract_toc_from_soup(self, soup: BeautifulSoup, page_url: str, bid: str) -> list[tuple[str, str]]:
        named_merged: list[tuple[str, str]] = []
        named_seen = set()

        for container in soup.select(
            "#chapterList, #list, #list-chapterAll, .listmain, #chapterlist, .chapter-list, .mulu, .zjlist, .book_list, .catalog, .list_box"
        ):
            c_cls = " ".join(container.get("class") or []).lower()
            c_id = (container.get("id") or "").lower()
            if any(k in c_cls or k in c_id for k in ("latest", "newlist", "lastchap")):
                continue
            dl = container.find("dl") if container.name != "dl" else container
            links = self._collect_dl_links(dl) if dl else container.find_all("a", href=True)
            res = self._filter_chapter_links(links, page_url, bid, strict_bid=True)
            if not res:
                res = self._filter_chapter_links(links, page_url, bid, strict_bid=False)
            for href, title in res:
                if href not in named_seen:
                    named_seen.add(href)
                    named_merged.append((href, title))

        struct_merged: list[tuple[str, str]] = []
        struct_seen = set()
        for container in soup.select("dl, ul"):
            c_cls = " ".join(container.get("class") or []).lower()
            c_id = (container.get("id") or "").lower()
            if any(k in c_cls or k in c_id for k in ("latest", "newlist", "lastchap", "nav", "menu", "header", "footer")):
                continue
            if container.find_parent(["nav", "header", "footer"]):
                continue
            links = self._collect_dl_links(container) if container.name == "dl" else container.find_all("a", href=True)
            res = self._filter_chapter_links(links, page_url, bid, strict_bid=True)
            if not res:
                res = self._filter_chapter_links(links, page_url, bid, strict_bid=False)
            if len(res) >= 2:
                for href, title in res:
                    if href not in struct_seen:
                        struct_seen.add(href)
                        struct_merged.append((href, title))

        if len(struct_merged) > len(named_merged):
            merged = struct_merged
        elif named_merged:
            merged = named_merged
        else:
            merged = struct_merged

        if merged:
            return merged

        return self._filter_chapter_links(soup.find_all("a", href=True), page_url, bid, strict_bid=True)

    @staticmethod
    def _discover_toc_pages(soup: BeautifulSoup, cur_url: str, book_url: str, bid: str) -> list[str]:
        pages: list[str] = []
        seen = set()

        def _add(u: str):
            if not u:
                return
            full = urljoin(cur_url, u.strip()).split("#")[0]
            if not full or full == book_url or full == cur_url or full in seen:
                return
            if bid and bid not in full:
                return
            seen.add(full)
            pages.append(full)

        next_re = re.compile(
            r"^(?:下一页|下一頁|下页|下頁|Next|全部章节|全部章節|完整目录|完整目錄|查看全部|展开全部|展開全部|更多章节|更多章節)(?:\s*[>»]+)?$",
            re.IGNORECASE,
        )
        bid_esc = re.escape(bid) if bid else r"\d+"
        page_href_re = re.compile(
            rf"(?:/index_?\d+\.html?|[_/]page[_/]?\d+|/(?:dir|all|list|mulu|catalog)(?:_\d+)?(?:\.html?|/)?$|[?&](?:page|p|pn)=\d+|{bid_esc}_\d+(?:\.html?|/)?$|{bid_esc}/\d{{1,3}}/?$)",
            re.IGNORECASE,
        )

        for sel in soup.find_all("select"):
            for opt in sel.find_all("option"):
                val = (opt.get("value") or "").strip()
                if not val or val.startswith(("javascript:", "#")):
                    continue
                if re.match(r"^\d+$", val) and bid:
                    _add(f"{book_url.rstrip('/')}/index_{val}.html")
                elif re.search(r"index_?\d+|page|list|dir|all|_|/\d+/?$", val, flags=re.IGNORECASE):
                    _add(val)

        for el in soup.select("[data-href], [data-url], [onclick]"):
            txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if next_re.match(txt):
                cand = (el.get("data-href") or el.get("data-url") or "").strip()
                if not cand and el.get("onclick"):
                    m_oc = re.search(r"['\"]([^'\"]+)['\"]", el["onclick"])
                    if m_oc:
                        cand = m_oc.group(1)
                if cand:
                    _add(cand)

        for a in soup.find_all("a", href=True):
            txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("javascript:", "#")):
                continue
            in_pager = a.find_parent(class_=re.compile(r"page|pager|pagination|fenye|fy", re.IGNORECASE)) is not None
            if next_re.match(txt) or (in_pager and re.match(r"^(?:\d+|>|>>|»)$", txt)):
                _add(href)
            elif page_href_re.search(href):
                _add(href)
        return pages

    @staticmethod
    def _parse_raw_html_to_soup(raw_html: str) -> BeautifulSoup:
        soup_lxml = BeautifulSoup(raw_html, "lxml")
        raw_link_count = len(re.findall(r"<a\b[^>]*href=", raw_html, flags=re.IGNORECASE))
        lxml_link_count = len(soup_lxml.find_all("a", href=True))
        if raw_link_count > lxml_link_count + 20:
            soup_hp = BeautifulSoup(raw_html, "html.parser")
            if len(soup_hp.find_all("a", href=True)) > lxml_link_count:
                return soup_hp
        return soup_lxml

    def _fetch_toc_soup(self, page_url: str, session=None, referer: str = None) -> BeautifulSoup:
        if "_soup" in self.__dict__ or type(self)._soup is not Qb5Extension._soup:
            return self._soup(page_url, session=session, referer=referer)
        raw_html = self._get_html(page_url, session=session, referer=referer)
        return self._parse_raw_html_to_soup(raw_html)

    @staticmethod
    def _extract_load_more_url(raw_html: str, book_url: str, bid: str) -> str:
        if not raw_html or "list.json" not in raw_html:
            return ""
        origin = Qb5Extension._origin(book_url)
        # Try to find the JS snippet calling list.json
        m_fn = re.search(r"function\s+load_more\s*\([^)]*\)\s*\{([\s\S]{0,1500}?)\}", raw_html)
        snippet = m_fn.group(1) if m_fn else raw_html

        # Extract b parameter value if present in snippet or raw_html
        b_val = ""
        m_b_lit = re.search(r"[?&]b=([a-zA-Z0-9_%-]+)", snippet)
        if m_b_lit:
            b_val = m_b_lit.group(1)
        else:
            m_b_var = re.search(r"""[?&]b=['"]\s*\+\s*([a-zA-Z_$][\w$]*)""", snippet)
            if m_b_var:
                vname = re.escape(m_b_var.group(1))
                m_v = re.search(rf"""(?:var|let|const)\s+{vname}\s*=\s*['"]([^'"]+)['"]""", raw_html)
                if m_v:
                    b_val = m_v.group(1)
            if not b_val:
                m_b_obj = re.search(r"""\bb\s*:\s*['"]([^'"]+)['"]""", snippet)
                if m_b_obj:
                    b_val = m_b_obj.group(1)

        # Look for explicit URL path in snippet
        m_url = re.search(r'''['"]([^'"]*c=xs&a=list\.json[^'"]*)['"]''', snippet)
        if m_url:
            raw_u = m_url.group(1)
            raw_u = re.sub(r"callback=\?", "callback=qb5cb", raw_u)
            if "book_id=" not in raw_u and bid:
                raw_u += f"&book_id={bid}"
            elif re.search(r"book_id=(?:$|&)", raw_u) and bid:
                raw_u = re.sub(r"book_id=(?=$|&)", f"book_id={bid}", raw_u)
            if b_val and "b=" not in raw_u:
                raw_u += f"&b={b_val}"
            return urljoin(origin + "/", raw_u)

        if bid:
            url = f"{origin}/?c=xs&a=list.json&callback=qb5cb&book_id={bid}"
            if b_val:
                url += f"&b={b_val}"
            return url
        return ""

    @classmethod
    def _parse_load_more_payload(
        cls, payload: str, book_url: str, bid: str, use_du_prefix: bool = True
    ) -> list[tuple[str, str]]:
        txt = (payload or "").strip()
        if not txt:
            return []
        m_jsonp = re.match(r"^[a-zA-Z_$][\w$]*\s*\(([\s\S]*)\)\s*;?\s*$", txt)
        if m_jsonp:
            txt = m_jsonp.group(1).strip()

        if txt.startswith("<"):
            soup = BeautifulSoup(txt, "lxml")
            return cls._filter_chapter_links(soup.find_all("a", href=True), book_url, bid, strict_bid=True)

        try:
            data = json.loads(txt)
        except Exception:
            return []

        origin = cls._origin(book_url)
        items: list[tuple[str, str]] = []
        seen = set()

        def _walk(obj):
            if isinstance(obj, str):
                if "<a" in obj.lower():
                    s = BeautifulSoup(obj, "lxml")
                    for h, t in cls._filter_chapter_links(s.find_all("a", href=True), book_url, bid, strict_bid=True):
                        if h not in seen:
                            seen.add(h)
                            items.append((h, t))
                return
            if isinstance(obj, list):
                for el in obj:
                    if isinstance(el, dict):
                        title = str(
                            el.get("title")
                            or el.get("name")
                            or el.get("chaptername")
                            or el.get("chapter_name")
                            or el.get("cname")
                            or ""
                        ).strip()
                        raw_href = str(el.get("url") or el.get("href") or el.get("link") or "").strip()
                        if not raw_href:
                            cid = el.get("id") or el.get("chapter_id") or el.get("cid") or el.get("chapterid")
                            if cid is not None and bid:
                                prefix = "du-" if use_du_prefix else ""
                                raw_href = f"/xs-{bid}/{prefix}{cid}.html"
                        if raw_href:
                            full = urljoin(origin + "/", raw_href).split("#")[0].split("?")[0]
                            if full not in seen:
                                seen.add(full)
                                items.append((full, title))
                    elif isinstance(el, (list, tuple)) and len(el) >= 2:
                        raw_href = str(el[0]).strip()
                        title = str(el[1]).strip()
                        if raw_href and not raw_href.startswith("http") and "/" not in raw_href and bid:
                            prefix = "du-" if use_du_prefix else ""
                            raw_href = f"/xs-{bid}/{prefix}{raw_href}.html"
                        if raw_href:
                            full = urljoin(origin + "/", raw_href).split("#")[0].split("?")[0]
                            if full not in seen:
                                seen.add(full)
                                items.append((full, title))
                    else:
                        _walk(el)
                return
            if isinstance(obj, dict):
                for key in ("data", "list", "chapters", "items", "rows", "result", "html", "content", "info"):
                    if key in obj:
                        _walk(obj[key])
                if not items:
                    for v in obj.values():
                        if isinstance(v, (list, dict, str)):
                            _walk(v)

        _walk(data)
        return items

    @staticmethod
    def _split_toc_at_load_more(
        raw_html: str, initial_items: list[tuple[str, str]]
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        m_lm = re.search(r"load_more\s*\(", raw_html)
        if not m_lm or not initial_items:
            return initial_items, []
        lm_pos = m_lm.start()
        split_idx = len(initial_items)
        for idx, (href, _) in enumerate(initial_items):
            path = urlparse(href).path
            pos = raw_html.find(path)
            if pos != -1 and pos > lm_pos:
                split_idx = idx
                break
        return initial_items[:split_idx], initial_items[split_idx:]

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_url = self._book_url(url)
        bid = self._extract_book_id(book_url)

        seen_chaps = set()
        items: list[tuple[str, str]] = []
        visited_pages = set()
        queue: list[str] = [book_url]
        guard = 0
        custom_soup = "_soup" in self.__dict__ or type(self)._soup is not Qb5Extension._soup

        while queue and guard < 200:
            cur_page = queue.pop(0)
            if cur_page in visited_pages:
                continue
            visited_pages.add(cur_page)
            guard += 1
            if guard > 1:
                time.sleep(self.PAGE_DELAY)

            if custom_soup:
                soup = self._soup(cur_page, session=session, referer=book_url)
                raw_html = str(soup)
            else:
                raw_html = self._get_html(cur_page, session=session, referer=book_url)
                soup = self._parse_raw_html_to_soup(raw_html)

            page_items = self._extract_toc_from_soup(soup, cur_page, bid)

            if guard == 1 and "load_more" in raw_html:
                use_du = any("/du-" in href for href, _ in page_items)
                more_items: list[tuple[str, str]] = []
                ajax_url = self._extract_load_more_url(raw_html, book_url, bid)
                if ajax_url and not custom_soup:
                    try:
                        payload = self._get_html(ajax_url, session=session, referer=book_url)
                        more_items = self._parse_load_more_payload(payload, book_url, bid, use_du_prefix=use_du)
                    except Exception:
                        more_items = []
                if more_items:
                    head, tail = self._split_toc_at_load_more(raw_html, page_items)
                    page_items = head + more_items + tail
                elif not custom_soup:
                    exp_html = self._fetch_via_browser_with_load_more(cur_page, bid=bid)
                    if exp_html and len(exp_html) > len(raw_html):
                        exp_soup = self._parse_raw_html_to_soup(exp_html)
                        exp_items = self._extract_toc_from_soup(exp_soup, cur_page, bid)
                        if len(exp_items) > len(page_items):
                            page_items = exp_items
                            soup = exp_soup

            for href, title in page_items:
                if href not in seen_chaps:
                    seen_chaps.add(href)
                    items.append((href, title))

            for nxt in self._discover_toc_pages(soup, cur_page, book_url, bid):
                if nxt not in visited_pages and nxt not in queue:
                    queue.append(nxt)

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def _extract_single_page_content(self, soup: BeautifulSoup) -> tuple[str, list[str]]:
        title = ""
        for sel in (".bookname h1", ".read_title h1", "h1", ".chapter-title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|]", soup.title.string.strip())[0].strip()

        candidates = []
        for sel in ("#content", "#chaptercontent", "#BookText", ".read-content", ".chapter-content", ".content", "article"):
            for el in soup.select(sel):
                if len(el.get_text(strip=True)) >= 3:
                    candidates.append(el)

        if not candidates:
            scored = []
            for div in soup.find_all("div"):
                if div.find_parent(["nav", "header", "footer", "aside"]):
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
                if NAV_TEXT_RE.match(a.get_text(" ", strip=True)) or "qb5.io" in (a.get("href") or "").lower():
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
            return f"{origin}/xs-{bid}/du-{chapter_num}.html"
        return self._book_url(base_url)