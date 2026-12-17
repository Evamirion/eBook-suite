"""
Extension for 8Book / Infinite Novel (8book.com / 無限小說) - Traditional Chinese web novel site.

Structure (verified 2026-12-05):
  Book page:    https://8book.com/novelbooks/{book_id}/
  Chapter page: https://8book.com/read/{book_id}/?{chapter_id}
  Reader DOM:   #subtitle (chapter title), #text (chapter body),
                #pch/#ppbt (prev), #nch/#npbt (next), "下一頁" (multi-page chapter)

Pipeline:
  1) Auto-discovers curl_cffi / DrissionPage from Windows global Python even inside a venv.
  2) Tries fast HTTP (curl_cffi -> requests) first; if #text is JS-loaded or blocked,
     falls back to DrissionPage or built-in zero-dependency Chrome/Edge CDP (_StdlibCDPBrowser)
     with clean non-headless User-Agent override and Cloudflare/JS-wait handling.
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
    global cffi_requests, ChromiumPage, ChromiumOptions, _LIBS_PROBED
    if _LIBS_PROBED and (cffi_requests is not None or ChromiumPage is not None):
        return
    _LIBS_PROBED = True
    for attempt in range(2):
        if cffi_requests is None:
            try:
                cffi_requests = importlib.import_module("curl_cffi.requests")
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


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "無名", "无名", "8book", "無限小說", "无限小说"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, select, option, svg, "
    "nav, header, footer, .ads, .ad, .advertisement, .read_btn_gp, .btn-group, "
    ".pagination, .page_nav, .bottom_nav, #pch, #ppbt, #nch, #npbt"
)

OBFUSCATED_8BOOK_RE = re.compile(
    r"[⒏8８⒏⑧⑻ВbｂьＯσｏоοoＫkкｃсcｍmм．。·.\s]{6,18}",
    re.IGNORECASE,
)

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:www\.)?8book\.com.*$",
    r"(?im)^.*?無限小說(?:網)?.*$",
    r"(?im)^.*?无限小说(?:网)?.*$",
    r"(?im)^.*?(?:上一頁|下一頁|上一章|下一章|上一篇|下一篇|返回目錄|目錄).*$",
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

    for cmd in ("chrome", "google-chrome", "msedge", "microsoft-edge", "brave", "chromium", "chromium-browser"):
        found = shutil.which(cmd)
        if found:
            return found
    return ""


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

            if opcode == 0x9:
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0x8:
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
    """Chrome/Edge controller using only Python stdlib for JS-rendered pages."""

    def __init__(self, executable: str, headless: bool = True):
        self.executable = executable
        self.headless = headless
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
        self.profile_dir = tempfile.mkdtemp(prefix="8book_cdp_")

        args = [
            self.executable,
            f"--remote-debugging-port={self.port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--window-size=1020,740",
        ]
        if self.headless:
            args.extend(["--headless=new", "--disable-gpu"])
        if os.name != "nt":
            args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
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
            raise RuntimeError("Không thể khởi chạy trình duyệt nền để đọc nội dung 8book.com.")

        self.ws = _CDPWebSocket(ws_url, timeout=30.0)
        self.ws.call("Page.enable")
        self.ws.call("Network.enable")
        try:
            self.ws.call("Network.setUserAgentOverride", {"userAgent": CLEAN_UA})
        except Exception:
            pass

    def fetch(self, url: str, ready_js: str, wait_seconds: float = 20.0) -> tuple[str, dict[str, str]]:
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
                            f"JSON.stringify({{ok: Boolean({ready_js}), "
                            "html: document.documentElement ? document.documentElement.outerHTML : ''}})"
                        ),
                        "returnByValue": True,
                    },
                )
                raw = ((res.get("result") or {}).get("value")) or ""
                if raw:
                    data = json.loads(raw)
                    if data.get("html"):
                        html = data["html"]
                    if data.get("ok"):
                        break
            except Exception:
                pass
            time.sleep(0.35)

        cookies = {}
        try:
            ck_res = self.ws.call("Network.getCookies", {"urls": [url]})
            for c in ck_res.get("cookies") or []:
                if c.get("name") and c.get("value"):
                    cookies[c["name"]] = c["value"]
        except Exception:
            pass
        return html, cookies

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


class EightBookExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.2

    def __init__(self):
        self._tls = threading.local()
        self._browser_lock = threading.Lock()
        self._drission_browser = None
        self._cdp_browser: _StdlibCDPBrowser = None
        self._cf_cookies: dict[str, str] = {}
        self._prefer_browser: bool = False

    @property
    def name(self) -> str:
        return "8Book (無限小說)"

    @property
    def site_url(self) -> str:
        return "https://8book.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["8book.com", "8book"]

    @property
    def icon(self) -> str:
        return "📚"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_book_id(url: str) -> str:
        m = re.search(r"/(?:novelbooks|read)/(\d+)", url or "", flags=re.IGNORECASE)
        return m.group(1) if m else ""

    @classmethod
    def _book_url(cls, url: str) -> str:
        clean = (url or "").strip().split("#")[0]
        parsed = urlparse(clean)
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc or '8book.com'}"
        book_id = cls._extract_book_id(clean)
        if book_id:
            return f"{origin}/novelbooks/{book_id}/"
        return clean.split("?")[0]

    # ───────────────────────── HTTP & encoding helpers ─────────────────────────

    def _session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if "User-Agent" not in s.headers or "python-requests" in str(s.headers.get("User-Agent", "")).lower():
            s.headers.update({
                "User-Agent": CLEAN_UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8,vi;q=0.7",
            })
        if self._cf_cookies:
            try:
                s.cookies.update(self._cf_cookies)
            except Exception:
                pass
        return s

    @staticmethod
    def _decode_bytes(raw: bytes) -> str:
        raw = raw or b""
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
        if m:
            enc = m.group(1).strip().lower()
            if enc in ("big5", "big5-hkscs", "cp950"):
                return raw.decode("big5", errors="replace")
            if enc in ("gb2312", "gbk", "gb18030"):
                return raw.decode("gb18030", errors="replace")
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("big5", errors="replace")

    @classmethod
    def _decode_response(cls, resp) -> str:
        return cls._decode_bytes(getattr(resp, "content", b""))

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        _ensure_optional_libs()
        headers = {"Referer": referer} if referer else {}

        # Try curl_cffi first if available (Chrome TLS fingerprint)
        if cffi_requests is not None:
            cs = getattr(self._tls, "cffi_session", None)
            if cs is None:
                try:
                    cs = cffi_requests.Session(impersonate="chrome")
                    cs.headers["Accept-Language"] = "zh-TW,zh;q=0.9,en;q=0.8,vi;q=0.7"
                    self._tls.cffi_session = cs
                except Exception:
                    cs = None
            if cs is not None:
                if self._cf_cookies:
                    try:
                        cs.cookies.update(self._cf_cookies)
                    except Exception:
                        pass
                for attempt in range(retries + 1):
                    try:
                        resp = cs.get(url, headers=headers or None, timeout=self.REQUEST_TIMEOUT)
                        if resp.status_code == 200:
                            return self._decode_response(resp)
                    except Exception:
                        pass
                    if attempt < retries:
                        time.sleep(0.4 * (attempt + 1))

        s = self._session(session)
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers or None, timeout=self.REQUEST_TIMEOUT)
                resp.raise_for_status()
                return self._decode_response(resp)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
        raise last_exc

    def _get_html_browser(self, url: str, ready_js: str) -> str:
        _ensure_optional_libs()
        with self._browser_lock:
            # 1. Prefer DrissionPage if installed (already handles Cloudflare & JS seamlessly)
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
                    page.get(url, retry=1, interval=1, timeout=25)
                    deadline = time.time() + 20.0
                    html = ""
                    while time.time() < deadline:
                        try:
                            ok = page.run_js(f"return Boolean({ready_js});")
                            html = page.html or ""
                            if ok and html:
                                break
                        except Exception:
                            pass
                        time.sleep(0.4)
                    try:
                        for c in page.cookies():
                            if isinstance(c, dict) and c.get("name") and c.get("value"):
                                self._cf_cookies[c["name"]] = c["value"]
                    except Exception:
                        pass
                    if html:
                        return html
                except Exception:
                    self._drission_browser = None

            # 2. Zero-dependency Stdlib CDP (try headless first, fall back to visible window if blocked)
            exe = _find_browser_executable()
            if not exe:
                return ""

            for headless_mode in (True, False):
                if self._cdp_browser is None or self._cdp_browser.headless != headless_mode:
                    if self._cdp_browser is not None:
                        self._cdp_browser.close()
                    self._cdp_browser = _StdlibCDPBrowser(exe, headless=headless_mode)

                html, cookies = self._cdp_browser.fetch(url, ready_js=ready_js, wait_seconds=18.0)
                if cookies:
                    self._cf_cookies.update(cookies)
                _, paras, _ = self._parse_chapter_page(html, url)
                if paras or not headless_mode:
                    return html
            return ""

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _text_to_html(text: str) -> str:
        parts = []
        for line in (text or "").replace("\r\n", "\n").split("\n"):
            line = line.replace("\xa0", " ").strip()
            if line:
                parts.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(parts)

    @classmethod
    def _clean_line(cls, line: str) -> str:
        txt = (line or "").replace("\xa0", " ").strip()
        if not txt:
            return ""
        if OBFUSCATED_8BOOK_RE.fullmatch(txt):
            return ""
        for pat in WATERMARK_PATTERNS:
            txt = re.sub(pat, "", txt).strip()
        return txt

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_url = self._book_url(url)
        html = self._get_html(book_url, session=session)
        soup = BeautifulSoup(html, "lxml")

        title = ""
        for sel in ("h1", ".book_name", ".novel_name", ".title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = el.get_text(" ", strip=True)
                break
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            title = re.split(r"[_\-|]", t)[0].strip()
        title = title or "Không rõ"

        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        author = ""
        for sel in ('a[href*="/author"]', ".author", '[itemprop="author"]'):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                author = el.get_text(" ", strip=True)
                break
        if not author:
            m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r|｜]+)", page_text)
            if m_auth:
                author = re.split(r"\s+(?:類別|分類|狀態|更新|字數)", m_auth.group(1).strip())[0].strip()
        if author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        cover_url = ""
        for img in soup.find_all("img"):
            src = (img.get("src") or img.get("data-src") or "").strip()
            if not src or src.startswith("data:") or src.lower().endswith(".svg"):
                continue
            low = src.lower()
            if any(k in low for k in ("cover", "book", "novel", "pic", "upload", "img")):
                if "logo" not in low and "icon" not in low:
                    cover_url = urljoin(book_url, src)
                    break
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"], meta[name="twitter:image"]')
            if og_img and og_img.get("content"):
                cover_url = urljoin(book_url, og_img["content"].strip())

        genres = []
        for a in soup.select('a[href*="/booklists/"], .breadcrumb a, .tags a, .genre a'):
            g = a.get_text(" ", strip=True)
            if g and g not in ("首頁", "首页", "無限小說", "更新", "連載", "完結", title) and g not in genres and len(g) < 25:
                genres.append(g)

        status = ""
        m_st = re.search(r"(?:狀\s*態|状\s*态)\s*[：:]\s*([^\n\r]+)", page_text)
        st_str = m_st.group(1).strip() if m_st else page_text
        if any(k in st_str for k in ("完結", "完结", "全本", "已完結")):
            status = "Hoàn thành"
        elif any(k in st_str for k in ("連載", "连载", "更新中")):
            status = "Đang ra"

        description = ""
        for sel in (".intro", "#intro", ".description", ".synopsis", ".book_intro", '[itemprop="description"]'):
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) >= 15:
                description = self._text_to_html(el.get_text("\n", strip=True))
                break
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

    def _extract_toc_links(self, soup: BeautifulSoup, book_url: str) -> list[tuple[str, str]]:
        book_id = self._extract_book_id(book_url)
        seen = set()
        items = []

        for a in soup.find_all("a", href=True):
            raw_href = (a.get("href") or "").strip()
            if "/read/" not in raw_href.lower():
                continue
            href = urljoin(book_url, raw_href).split("#")[0]
            if book_id and f"/read/{book_id}" not in href:
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            # Skip "開始看第1集" / "開始閱讀" shortcut buttons
            if re.match(r"^開始(?:看|閱讀)", title):
                continue
            if href in seen:
                continue
            seen.add(href)
            items.append((href, title))
        return items

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_url = self._book_url(url)
        html = self._get_html(book_url, session=session)
        soup = BeautifulSoup(html, "lxml")

        items = self._extract_toc_links(soup, book_url)
        if not items:
            b_html = self._get_html_browser(book_url, "document.querySelectorAll('a[href*=\"/read/\"]').length > 0")
            if b_html:
                items = self._extract_toc_links(BeautifulSoup(b_html, "lxml"), book_url)

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def _parse_chapter_page(self, raw_html: str, page_url: str) -> tuple[str, list[str], str]:
        if not raw_html:
            return "", [], ""
        soup = BeautifulSoup(raw_html, "lxml")

        title = ""
        for sel in ("#subtitle", "h1", ".chapter-title", ".title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break

        content_el = None
        for sel in ("#text", "#content", "#chaptercontent", ".read-content", ".chapter-content", "article"):
            cand = soup.select_one(sel)
            if cand and len(cand.get_text(strip=True)) >= 20:
                content_el = cand
                break

        if content_el is None:
            best_div, best_score = None, 0
            for div in soup.find_all("div"):
                if div.find_parent(["nav", "header", "footer"]):
                    continue
                if len(div.find_all("a")) > 10:
                    continue
                br_cnt = len(div.find_all("br"))
                p_cnt = len(div.find_all("p", recursive=False))
                txt_len = len(div.get_text(strip=True))
                score = (br_cnt + p_cnt) * 80 + txt_len
                if (br_cnt >= 3 or p_cnt >= 2) and txt_len >= 60 and score > best_score:
                    best_score = score
                    best_div = div
            content_el = best_div

        paras = []
        if content_el is not None:
            work = BeautifulSoup(str(content_el), "lxml")
            root = work.body or work
            for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
                comment.extract()
            for junk in root.select(JUNK_SELECTORS):
                junk.decompose()
            for br in root.find_all("br"):
                br.replace_with("\n")

            p_tags = root.find_all("p")
            if len(p_tags) >= 2:
                for p in p_tags:
                    txt = self._clean_line(p.get_text(" ", strip=True))
                    if txt:
                        paras.append(f"<p>{html_lib.escape(txt)}</p>")
            else:
                for ln in root.get_text("\n").splitlines():
                    txt = self._clean_line(ln)
                    if txt:
                        paras.append(f"<p>{html_lib.escape(txt)}</p>")

        next_subpage = ""
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            if txt in ("下一頁", "下一篇"):
                cand = urljoin(page_url, a["href"].strip()).split("#")[0]
                if cand and cand != page_url and "/read/" in cand:
                    next_subpage = cand
                    break

        return title, paras, next_subpage

    def _try_inline_or_external_txt(self, raw_html: str, page_url: str, session=None) -> str:
        """If static HTML loads chapter text via a direct .txt/.js URL in <script>, fetch it directly."""
        if not raw_html:
            return ""
        for m in re.finditer(r'["\']((?:https?:)?//[^"\']+\.(?:txt|js|json)|/[^"\']*?(?:txt|chapter|read)[^"\']*\.(?:txt|json))["\']', raw_html, flags=re.IGNORECASE):
            cand_url = urljoin(page_url, m.group(1))
            if any(bad in cand_url.lower() for bad in ("jquery", "bootstrap", "analytics", "gtag", "adsbygoogle")):
                continue
            try:
                txt = self._get_html(cand_url, session=session, referer=page_url, retries=1)
                if txt and len(txt.strip()) > 60 and "<html" not in txt[:200].lower():
                    return txt
            except Exception:
                pass
        return ""

    def _fetch_chapter_html(self, url: str, session=None, referer: str = None) -> tuple[str, list[str]]:
        if not self._prefer_browser:
            try:
                html = self._get_html(url, session=session, referer=referer)
                _, paras, _ = self._parse_chapter_page(html, url)
                if paras:
                    return html, paras
                ext_txt = self._try_inline_or_external_txt(html, url, session=session)
                if ext_txt:
                    lines = [
                        f"<p>{html_lib.escape(self._clean_line(ln))}</p>"
                        for ln in ext_txt.splitlines()
                        if self._clean_line(ln)
                    ]
                    if lines:
                        return html, lines
            except Exception:
                pass

        ready_js = (
            "(() => {"
            "const el = document.querySelector('#text, #content, #chaptercontent, .read-content, .chapter-content');"
            "return Boolean(el && (el.textContent || '').trim().length > 40);"
            "})()"
        )
        b_html = self._get_html_browser(url, ready_js)
        if b_html:
            _, b_paras, _ = self._parse_chapter_page(b_html, url)
            if b_paras:
                self._prefer_browser = True
                return b_html, b_paras

        return "", []

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        book_url = self._book_url(chapter_url)
        all_paras: list[str] = []
        title = ""

        cur_url = chapter_url
        visited = set()
        guard = 0

        while cur_url and cur_url not in visited and guard < 20:
            visited.add(cur_url)
            guard += 1
            if guard > 1:
                time.sleep(self.PAGE_DELAY)

            raw_html, paras = self._fetch_chapter_html(cur_url, session=session, referer=book_url)
            if not raw_html and not paras:
                break

            page_title, parsed_paras, next_subpage = self._parse_chapter_page(raw_html, cur_url)
            if not title and page_title:
                title = page_title
            all_paras.extend(paras or parsed_paras)
            cur_url = next_subpage

        return ChapterContent(title=title, content_html="\n".join(all_paras))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        book_id = self._extract_book_id(base_url)
        parsed = urlparse(base_url or "")
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc or '8book.com'}"
        if book_id:
            return f"{origin}/read/{book_id}/?{chapter_num}"
        return self._book_url(base_url)