"""
Extension for DocLN / Hako (docln.net / docln.sbs / ln.hako.vn) - Vietnamese Light Novel website.

Supports:
- Series metadata: title, author, cover (background-image style or og:image), genres, status, summary
- Multi-volume Table of Contents (.volume-list -> .list-chapters)
- Chapter content (#chapter-content) with both text paragraphs and Light Novel illustrations (<img>)
- 3-tier anti-bot fallback (requests -> curl_cffi -> zero-dependency stdlib Chrome/Edge CDP)
"""
import atexit
import base64
import html as html_lib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    HAS_CFFI = False


# ───────────────────────── Zero-Dependency Stdlib CDP Client ─────────────────────────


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
        persistent = os.path.join(tempfile.gettempdir(), "docln_cdp_profile")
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

        tmp = tempfile.mkdtemp(prefix="docln_cdp_")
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


JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, svg, nav, header, footer, "
    '[aria-hidden="true"], .ads, .ad, .advertisement, [class*="ads-"], [id*="ads-"], '
    ".note-reg, .note-content"
)


class DocLNExtension(BaseExtension):

    BROWSER_WAIT_SECONDS = 45

    def __init__(self):
        self._tls = threading.local()
        self._cdp_browser: _StdlibCDPBrowser = None
        self._browser_lock = threading.Lock()
        self._cf_cookies: dict[str, str] = {}
        self._browser_ua: str = ""
        self._use_browser_directly: bool = False
        self._cffi_warmed: bool = False

    @property
    def name(self) -> str:
        return "DocLN"

    @property
    def site_url(self) -> str:
        return "https://docln.net"

    @property
    def supported_domains(self) -> list[str]:
        return ["docln.net", "docln.sbs", "ln.hako.vn", "hako.re"]

    @property
    def icon(self) -> str:
        return "📖"

    def can_handle(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower().lstrip("www.")
        if not any(host == d or host.endswith("." + d) for d in self.supported_domains):
            return False
        return any(seg in parsed.path for seg in ("/truyen/", "/sang-tac/", "/ai-dich/"))

    # ───────────────────────── URL & Anti-Bot Helpers ─────────────────────────

    @staticmethod
    def _base_url(url: str) -> str:
        p = urlparse(url)
        return f"{p.scheme or 'https'}://{p.netloc or 'docln.net'}"

    @staticmethod
    def _series_url(url: str) -> str:
        """Normalize any book/chapter/comment URL back to the canonical series page URL."""
        p = urlparse(url)
        path = re.sub(r"/c\d+[^/]*$", "", p.path.rstrip("/"))
        return f"{p.scheme or 'https'}://{p.netloc or 'docln.net'}{path}"

    @staticmethod
    def _is_cf_challenge(status_code: int, text: str) -> bool:
        if status_code in (403, 429, 503):
            return True
        if not text:
            return True
        low = text[:4500].lower()
        markers = (
            "just a moment",
            "cf-browser-verification",
            "challenge-platform",
            "enable javascript and cookies to continue",
            "checking your browser",
            "ddos-guard",
        )
        return any(m in low for m in markers)

    def _default_headers(self, referer: str = "") -> dict[str, str]:
        ua = self._browser_ua or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        headers = {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if referer:
            headers["Referer"] = referer
        return headers

    def get_image_headers(self, image_url: str, referer_url: str = None) -> dict[str, str]:
        headers = {
            "User-Agent": self._browser_ua or (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": referer_url or f"{self.site_url}/",
        }
        return headers

    def _get_cffi_session(self):
        sess = getattr(self._tls, "cffi_session", None)
        if sess is None:
            sess = cffi_requests.Session(impersonate="chrome124")
            self._tls.cffi_session = sess
        return sess

    def _get_cdp_browser(self) -> _StdlibCDPBrowser:
        if self._cdp_browser is None:
            exe = _find_browser_executable()
            if not exe:
                raise RuntimeError("Không tìm thấy trình duyệt Chrome hoặc Microsoft Edge để vượt Cloudflare.")
            self._cdp_browser = _StdlibCDPBrowser(exe)
        return self._cdp_browser

    def _apply_cookies(self, session) -> None:
        if session is not None and self._cf_cookies:
            for k, v in self._cf_cookies.items():
                try:
                    session.cookies.set(k, v)
                except Exception:
                    pass

    def _fetch_via_cdp(self, url: str) -> str:
        with self._browser_lock:
            browser = self._get_cdp_browser()
            html, cookies, ua = browser.fetch(
                url,
                is_blocked_fn=self._is_cf_challenge,
                wait_seconds=self.BROWSER_WAIT_SECONDS,
            )
            if cookies:
                self._cf_cookies.update(cookies)
            if ua:
                self._browser_ua = ua
            if html and not self._is_cf_challenge(200, html):
                return html
        return ""

    def _fetch_html(self, url: str, session=None, referer: str = "") -> str:
        headers = self._default_headers(referer or self._base_url(url) + "/")

        # Tier 1: Fast standard requests.Session
        if not self._use_browser_directly:
            s = session or requests.Session()
            self._apply_cookies(s)
            try:
                resp = s.get(url, headers=headers, timeout=25)
                resp.encoding = "utf-8"
                if resp.status_code == 200 and not self._is_cf_challenge(resp.status_code, resp.text):
                    return resp.text
            except Exception:
                pass

        # Tier 2: curl_cffi TLS impersonation (if installed)
        if HAS_CFFI and not self._use_browser_directly:
            try:
                cs = self._get_cffi_session()
                self._apply_cookies(cs)
                if not self._cffi_warmed:
                    self._cffi_warmed = True
                    cs.get(self._base_url(url) + "/", headers=headers, timeout=20)
                resp = cs.get(url, headers=headers, timeout=25)
                if resp.status_code == 200 and not self._is_cf_challenge(resp.status_code, resp.text):
                    return resp.text
            except Exception:
                pass

        # Tier 3: Stdlib Chrome/Edge CDP
        html = self._fetch_via_cdp(url)
        if html:
            # Try syncing cookies back to requests for fast subsequent chapters
            if self._cf_cookies and session is not None:
                self._apply_cookies(session)
            else:
                self._use_browser_directly = True
            return html

        raise ConnectionError(f"Không thể tải trang từ DocLN (bị chặn hoặc lỗi mạng): {url}")

    def _soup(self, url: str, session=None, referer: str = "") -> BeautifulSoup:
        return BeautifulSoup(self._fetch_html(url, session=session, referer=referer), "lxml")

    # ───────────────────────── Novel Info ─────────────────────────

    @staticmethod
    def _extract_bg_url(style_str: str) -> str:
        if not style_str:
            return ""
        m = re.search(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", style_str, re.IGNORECASE)
        return m.group(1).strip() if m else ""

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        series_url = self._series_url(url)
        base = self._base_url(series_url)
        soup = self._soup(series_url, session=session, referer=base + "/")

        # Title
        title = ""
        for sel in (".series-name a", ".series-name", "h1"):
            el = soup.select_one(sel)
            if el and el.get_text(strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title:
            og_t = soup.select_one('meta[property="og:title"]')
            if og_t and og_t.get("content"):
                title = re.sub(r"\s*[-|]\s*Cổng Light Novel.*$", "", og_t["content"], flags=re.IGNORECASE).strip()

        # Author & Status from .series-information .info-item
        author = "Không rõ"
        status = ""
        for item in soup.select(".series-information .info-item, .info-item"):
            name_el = item.select_one(".info-name")
            val_el = item.select_one(".info-value")
            if not name_el or not val_el:
                continue
            label = name_el.get_text(" ", strip=True).lower()
            val_txt = re.sub(r"\s+", " ", val_el.get_text(" ", strip=True)).strip()
            if "tác giả" in label and val_txt:
                author = val_txt
            elif "tình trạng" in label and val_txt:
                low_v = val_txt.lower()
                if "hoàn thành" in low_v or "đã hoàn" in low_v:
                    status = "Hoàn thành"
                elif "đang" in low_v:
                    status = "Đang ra"
                elif "tạm ngưng" in low_v or "ngưng" in low_v:
                    status = "Tạm ngưng"
                else:
                    status = val_txt

        if author == "Không rõ":
            a_el = soup.select_one('a[href*="/tac-gia/"]')
            if a_el and a_el.get_text(strip=True):
                author = a_el.get_text(strip=True)

        # Cover URL
        cover_url = ""
        bg_el = soup.select_one(".series-cover .img-in-ratio, .series-cover [style*='background-image']")
        if bg_el:
            cover_url = self._extract_bg_url(bg_el.get("style", "")) or (bg_el.get("data-bg") or "").strip()
        if not cover_url:
            img_el = soup.select_one(".series-cover img")
            if img_el:
                cover_url = (img_el.get("src") or img_el.get("data-src") or "").strip()
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content"):
                cover_url = og_img["content"].strip()
        if cover_url:
            cover_url = urljoin(series_url, cover_url)

        # Genres
        genres: list[str] = []
        for g in soup.select(".series-gerne-item, .series-information a[href*='/the-loai/']"):
            txt = g.get_text(" ", strip=True)
            if txt and txt not in genres:
                genres.append(txt)

        # Description
        description = ""
        sum_el = soup.select_one(".summary-content")
        if sum_el:
            for more in sum_el.select(".summary-more, a.more-link"):
                more.decompose()
            paras = [re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip() for p in sum_el.select("p")]
            paras = [p for p in paras if p]
            if paras:
                description = "\n".join(f"<p>{html_lib.escape(p)}</p>" for p in paras)
            else:
                txt = sum_el.get_text("\n", strip=True)
                lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                description = "\n".join(f"<p>{html_lib.escape(ln)}</p>" for ln in lines)

        return NovelInfo(
            title=title or "Không rõ",
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=series_url,
        )

    # ───────────────────────── Chapter List ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        series_url = self._series_url(url)
        base = self._base_url(series_url)
        soup = self._soup(series_url, session=session, referer=base + "/")

        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()

        vols = soup.select(".volume-list")
        multi_vol = len(vols) > 1

        if vols:
            for vol in vols:
                vol_title = ""
                vt_el = vol.select_one(".sect-title, .volume-title")
                if vt_el:
                    vol_title = re.sub(r"\s+", " ", vt_el.get_text(" ", strip=True)).strip()

                links = vol.select(".list-chapters .chapter-name a") or vol.select(".list-chapters a")
                for a in links:
                    href = (a.get("href") or "").strip()
                    if not href:
                        continue
                    full_url = urljoin(series_url, href).split("#")[0]
                    if full_url in seen_urls:
                        continue
                    seen_urls.add(full_url)

                    ch_title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                    if not ch_title:
                        ch_title = f"Chương {len(chapters) + 1}"
                    if multi_vol and vol_title and vol_title.lower() not in ch_title.lower():
                        display_title = f"{vol_title} - {ch_title}"
                    else:
                        display_title = ch_title

                    chapters.append(ChapterInfo(index=len(chapters) + 1, title=display_title, url=full_url))
        else:
            for a in soup.select(".list-chapters .chapter-name a, .list-chapters a"):
                href = (a.get("href") or "").strip()
                if not href:
                    continue
                full_url = urljoin(series_url, href).split("#")[0]
                if full_url in seen_urls:
                    continue
                seen_urls.add(full_url)
                ch_title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip() or f"Chương {len(chapters) + 1}"
                chapters.append(ChapterInfo(index=len(chapters) + 1, title=ch_title, url=full_url))

        return chapters

    # ───────────────────────── Chapter Content ─────────────────────────

    @staticmethod
    def _clean_src(img_tag, base_url: str) -> str:
        for attr in ("data-src", "data-original", "src"):
            val = (img_tag.get(attr) or "").strip()
            if val and not val.startswith("data:") and "loading" not in val.lower():
                return urljoin(base_url, val)
        return ""

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        series_url = self._series_url(chapter_url)
        soup = self._soup(chapter_url, session=session, referer=series_url)

        # Title: combine volume + chapter title if both exist cleanly, or use chapter title (.title-top h4)
        ch_title = ""
        h4 = soup.select_one(".title-top h4, h4.title-item")
        h2 = soup.select_one(".title-top h2")
        if h4 and h4.get_text(strip=True):
            ch_title = re.sub(r"\s+", " ", h4.get_text(" ", strip=True)).strip()
            if h2 and h2.get_text(strip=True):
                vol_t = re.sub(r"\s+", " ", h2.get_text(" ", strip=True)).strip()
                # Keep chapter title clean; prepend volume only if it's a volume label not already in title
                if vol_t and vol_t.lower() not in ch_title.lower() and re.search(r"\b(tập|vol|volume)\b", vol_t, re.I):
                    ch_title = f"{vol_t} - {ch_title}"
        elif h2 and h2.get_text(strip=True):
            ch_title = re.sub(r"\s+", " ", h2.get_text(" ", strip=True)).strip()
        elif soup.select_one("h1"):
            ch_title = re.sub(r"\s+", " ", soup.select_one("h1").get_text(" ", strip=True)).strip()

        content_el = soup.select_one("#chapter-content") or soup.select_one(".chapter-content")
        if not content_el:
            return ChapterContent(title=ch_title, content_html="")

        work = BeautifulSoup(str(content_el), "lxml")
        root = work.select_one("#chapter-content") or work.select_one(".chapter-content") or work.body or work

        for comment in root.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()

        html_parts: list[str] = []

        def emit_paragraph(text: str):
            cleaned = re.sub(r"[ \t\u00a0]+", " ", text).strip()
            if cleaned:
                html_parts.append(f"<p>{html_lib.escape(cleaned)}</p>")

        def walk_node(node):
            if isinstance(node, NavigableString):
                for ln in str(node).splitlines():
                    emit_paragraph(ln)
                return
            if not isinstance(node, Tag):
                return
            name = (node.name or "").lower()
            if name == "img":
                src = self._clean_src(node, chapter_url)
                if src:
                    html_parts.append(f'<p><img src="{html_lib.escape(src, quote=True)}" /></p>')
                return
            if name in ("p", "div", "blockquote", "li", "h1", "h2", "h3", "h4"):
                # If block contains images, process children carefully so images aren't lost
                if node.find("img"):
                    buf: list[str] = []
                    for child in node.children:
                        if isinstance(child, Tag) and (child.name or "").lower() == "img":
                            if buf:
                                emit_paragraph("".join(buf))
                                buf.clear()
                            src = self._clean_src(child, chapter_url)
                            if src:
                                html_parts.append(f'<p><img src="{html_lib.escape(src, quote=True)}" /></p>')
                        elif isinstance(child, Tag) and child.find("img"):
                            if buf:
                                emit_paragraph("".join(buf))
                                buf.clear()
                            walk_node(child)
                        elif isinstance(child, Tag) and (child.name or "").lower() == "br":
                            if buf:
                                emit_paragraph("".join(buf))
                                buf.clear()
                        else:
                            buf.append(child.get_text("", strip=False) if isinstance(child, Tag) else str(child))
                    if buf:
                        emit_paragraph("".join(buf))
                else:
                    for br in node.find_all("br"):
                        br.replace_with("\n")
                    for ln in node.get_text("", strip=False).splitlines():
                        emit_paragraph(ln)
            else:
                for c in node.children:
                    walk_node(c)

        for child in root.children:
            walk_node(child)

        return ChapterContent(title=ch_title, content_html="\n".join(html_parts))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return self._series_url(base_url)