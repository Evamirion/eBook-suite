"""
Extension for AliceSW (alicesw.com / alicesw.tw) - Chinese novel website.

The site is a Next.js app backed by a JSON API (verified 2026-11-28):

  Book page (public URL):  /books/{book_no}          e.g. /books/286410
  Read page:               /read/{chapter_no}

  The API uses the INTERNAL book id (not book_no). The internal id is embedded
  in the book page's Next.js flight data: {"id":34548,...,"book_no":286410,...}

  GET /api/v1/books/{id}            -> {"code":200,"data":{title, author{pen_name},
                                        cover_url, category{name}, tags[{name}], ...}}
  GET /api/v1/books/{id}/chapters   -> {"code":200,"data":[{chapter_no, chapter_number,
                                        display_number, display_title, title, word_count,...}]}
                                        (full list, in reading order)
  GET /api/v1/chapters/{chapter_no} -> {"code":200,"data":{chapter{display_title,...},
                                        content (plain text, \\n separated), can_read,
                                        next_chapter_no, prev_chapter_no}}

Authentication:
  AliceSW uses a Bearer token (JWT) for full chapter access. When no saved token
  is present (or when it expires / returns 401 / can_read=False), this extension
  opens a real Chrome/Edge window via stdlib CDP so the user can log in once,
  automatically captures the Bearer token (from fetch/XHR Authorization headers
  or localStorage/sessionStorage) + cookies, and persists them locally to
  ~/.egrabber/alicesw_auth.json for reuse across sessions.
"""
import atexit
import base64
import json
import os
import re
import shutil
import socket
import struct
import sys
import subprocess
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


NAV_TEXTS = (
    "开始阅读", "继续阅读", "从头阅读", "立即阅读", "阅读", "试读",
    "上一章", "下一章", "上一页", "下一页", "目录", "返回目录", "最新章节",
)

JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


# ───────────────────────── Zero-Dependency Stdlib CDP Login ─────────────────────────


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


def _prompt_credentials_tk(initial_user: str = "") -> tuple[str, str]:
    """Open a small thread-safe Tkinter dialog (via subprocess) to ask for AliceSW account & password."""
    script = r"""
import json, sys, tkinter as tk
from tkinter import ttk

init_user = sys.argv[1] if len(sys.argv) > 1 else ""
result = {"username": "", "password": ""}

root = tk.Tk()
root.title("Đăng nhập AliceSW")
root.resizable(False, False)
root.attributes("-topmost", True)

frame = ttk.Frame(root, padding=16)
frame.grid(sticky="nsew")

ttk.Label(frame, text="Tài khoản / Email:").grid(row=0, column=0, sticky="w", pady=(0, 6))
user_var = tk.StringVar(value=init_user)
user_entry = ttk.Entry(frame, textvariable=user_var, width=32)
user_entry.grid(row=0, column=1, pady=(0, 6), padx=(8, 0))

ttk.Label(frame, text="Mật khẩu:").grid(row=1, column=0, sticky="w", pady=(0, 10))
pass_var = tk.StringVar()
pass_entry = ttk.Entry(frame, textvariable=pass_var, show="*", width=32)
pass_entry.grid(row=1, column=1, pady=(0, 10), padx=(8, 0))

def submit(event=None):
    u = user_var.get().strip()
    p = pass_var.get()
    if u and p:
        result["username"] = u
        result["password"] = p
        root.destroy()

def cancel():
    root.destroy()

btn_frame = ttk.Frame(frame)
btn_frame.grid(row=2, column=0, columnspan=2, sticky="e")
ttk.Button(btn_frame, text="Hủy (Đăng nhập tay)", command=cancel).pack(side="left", padx=(0, 8))
ttk.Button(btn_frame, text="Lưu & Đăng nhập", command=submit).pack(side="left")

root.bind("<Return>", submit)
root.update_idletasks()
w, h = root.winfo_width(), root.winfo_height()
x = (root.winfo_screenwidth() - w) // 2
y = (root.winfo_screenheight() - h) // 2
root.geometry(f"+{x}+{y}")
(pass_entry if init_user else user_entry).focus_set()
root.mainloop()
print(json.dumps(result, ensure_ascii=False))
"""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script, initial_user or ""],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            return str(data.get("username") or "").strip(), str(data.get("password") or "")
    except Exception:
        pass
    return "", ""


class _CDPLoginBrowser:
    """Opens a visible Chrome/Edge window via CDP so the user can log in and captures Bearer token + cookies."""

    HOOK_SCRIPT = r"""
    (() => {
        if (window.__egrabber_hooked) return;
        window.__egrabber_hooked = true;
        window.__egrabber_bearer = window.__egrabber_bearer || "";
        const capture = (val) => {
            if (typeof val === "string" && /^Bearer\s+\S+/i.test(val.trim())) {
                window.__egrabber_bearer = val.trim().replace(/^Bearer\s+/i, "");
            }
        };
        const origFetch = window.fetch;
        if (typeof origFetch === "function") {
            window.fetch = function(input, init) {
                try {
                    const h = (init && init.headers) || (input && input.headers);
                    if (h) {
                        if (typeof h.get === "function") {
                            capture(h.get("Authorization") || h.get("authorization"));
                        } else if (typeof h === "object") {
                            capture(h.Authorization || h.authorization);
                        }
                    }
                } catch (e) {}
                return origFetch.apply(this, arguments);
            };
        }
        const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
        XMLHttpRequest.prototype.setRequestHeader = function(name, value) {
            try {
                if (String(name).toLowerCase() === "authorization") {
                    capture(value);
                }
            } catch (e) {}
            return origSetHeader.apply(this, arguments);
        };
    })();
    """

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
        persistent = os.path.join(tempfile.gettempdir(), "alicesw_cdp_profile")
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

        tmp = tempfile.mkdtemp(prefix="alicesw_cdp_")
        try:
            open(os.path.join(tmp, "First Run"), "w").close()
        except Exception:
            pass
        self._temp_profile = True
        return tmp

    def start(self) -> None:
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
            "--window-size=1020,760",
            "about:blank",
        ]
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
        self.ws.call("Page.addScriptToEvaluateOnNewDocument", {"source": self.HOOK_SCRIPT})

    @staticmethod
    def _extract_token_from_storage(storage: dict) -> str:
        """Find a Bearer token / JWT in localStorage or sessionStorage."""
        if not isinstance(storage, dict):
            return ""

        # 1. Exact JWT anywhere in storage values (most reliable)
        preferred_keys = ("token", "access_token", "accesstoken", "auth_token", "jwt", "auth")
        for k, v in storage.items():
            if not isinstance(v, str):
                continue
            if any(pk in k.lower() for pk in preferred_keys):
                m = JWT_RE.search(v)
                if m:
                    return m.group(0)
                # Try JSON-wrapped token
                if v.strip().startswith("{"):
                    try:
                        obj = json.loads(v)
                        if isinstance(obj, dict):
                            for subk in ("access_token", "accessToken", "token", "jwt"):
                                sv = obj.get(subk)
                                if isinstance(sv, str) and len(sv.strip()) > 15:
                                    return sv.strip().removeprefix("Bearer ").strip()
                    except Exception:
                        pass
                clean = v.strip().strip('"').removeprefix("Bearer ").strip()
                if len(clean) >= 20 and " " not in clean:
                    return clean

        # 2. Any JWT in any storage key
        for v in storage.values():
            if isinstance(v, str):
                m = JWT_RE.search(v)
                if m:
                    return m.group(0)
        return ""

    def _try_autofill_login(self, username: str, password: str) -> bool:
        """Auto-fill username & password into React/Next.js controlled inputs and submit once."""
        if not username or not password:
            return False
        js = f"""
        (() => {{
            const u = {json.dumps(username)};
            const p = {json.dumps(password)};
            const pwdInput = document.querySelector('input[type="password"]');
            if (!pwdInput) return false;
            const inputs = Array.from(document.querySelectorAll('input')).filter(el => {{
                const t = (el.type || 'text').toLowerCase();
                return el !== pwdInput && !el.disabled && el.offsetParent !== null &&
                       ['text', 'email', 'tel', ''].includes(t);
            }});
            const userInput = inputs[0];
            if (!userInput) return false;
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            const fill = (el, val) => {{
                el.focus();
                setter.call(el, val);
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }};
            fill(userInput, u);
            fill(pwdInput, p);
            const form = pwdInput.closest('form');
            const btn = (form && form.querySelector('button[type="submit"], button')) ||
                        Array.from(document.querySelectorAll('button')).find(b =>
                            /登录|登入|login|sign\s*in/i.test(b.innerText || '')
                        );
            if (btn) {{
                setTimeout(() => btn.click(), 150);
                return true;
            }}
            if (form) {{
                setTimeout(() => form.requestSubmit ? form.requestSubmit() : form.submit(), 150);
                return true;
            }}
            return false;
        }})()
        """
        try:
            res = self.ws.call("Runtime.evaluate", {"expression": js, "returnByValue": True})
            return bool((res.get("result") or {}).get("value"))
        except Exception:
            return False

    def wait_for_login(self, login_url: str, base_url: str, timeout_seconds: float = 180.0,
                       old_token: str = "", username: str = "", password: str = "") -> tuple[str, dict[str, str], str]:
        """Open login_url, auto-fill if credentials given (or wait for manual login), and return (bearer_token, cookies, user_agent)."""
        self.start()
        try:
            self.ws.call("Page.navigate", {"url": login_url})
            deadline = time.time() + timeout_seconds
            autofilled = False

            while time.time() < deadline:
                if self.proc is not None and self.proc.poll() is not None:
                    raise PermissionError("Cửa sổ đăng nhập đã bị đóng trước khi hoàn tất.")

                try:
                    if not autofilled and username and password:
                        autofilled = self._try_autofill_login(username, password)
                    res = self.ws.call(
                        "Runtime.evaluate",
                        {
                            "expression": (
                                "(() => {"
                                "  const ls = {}; for (let i=0;i<localStorage.length;i++){const k=localStorage.key(i); ls[k]=localStorage.getItem(k);}"
                                "  const ss = {}; for (let i=0;i<sessionStorage.length;i++){const k=sessionStorage.key(i); ss[k]=sessionStorage.getItem(k);}"
                                "  return JSON.stringify({"
                                "    href: String(location.href || ''),"
                                "    bearer: String(window.__egrabber_bearer || ''),"
                                "    ls: ls,"
                                "    ss: ss,"
                                "    ua: String(navigator.userAgent || '')"
                                "  });"
                                "})()"
                            ),
                            "returnByValue": True,
                        },
                    )
                    raw_val = ((res.get("result") or {}).get("value")) or ""
                    if raw_val:
                        state = json.loads(raw_val)
                        ua = state.get("ua") or ""
                        token = (state.get("bearer") or "").strip()
                        if not token or token == old_token:
                            t_ls = self._extract_token_from_storage(state.get("ls") or {})
                            t_ss = self._extract_token_from_storage(state.get("ss") or {})
                            token = t_ls or t_ss

                        cookies = {}
                        ck_res = self.ws.call("Network.getCookies", {"urls": [base_url]})
                        for c in ck_res.get("cookies") or []:
                            if c.get("name") and c.get("value"):
                                cookies[c["name"]] = c["value"]
                                if (not token or token == old_token) and JWT_RE.fullmatch(c["value"].strip()):
                                    token = c["value"].strip()

                        if token and token != old_token:
                            return token, cookies, ua
                except (EOFError, ConnectionError, BrokenPipeError):
                    raise PermissionError("Trình duyệt đăng nhập đã đóng trước khi hoàn tất.")
                except Exception:
                    pass

                time.sleep(0.6)

            raise PermissionError("Hết thời gian chờ đăng nhập AliceSW.")
        finally:
            self.close()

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


class AliceSWExtension(BaseExtension):

    MAX_FOLLOW = 5000
    FOLLOW_DELAY = 0.3
    LOGIN_TIMEOUT = 180.0

    def __init__(self):
        # book_no -> internal id cache
        self._id_cache: dict[str, str] = {}
        self._auth_lock = threading.Lock()
        self._username: str = ""
        self._password: str = ""
        self._bearer_token: str = ""
        self._auth_cookies: dict[str, str] = {}
        self._browser_ua: str = ""
        self._auth_loaded: bool = False

    @property
    def name(self) -> str:
        return "AliceSW"

    @property
    def site_url(self) -> str:
        return "https://alicesw.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["alicesw.com", "alicesw.tw", "alicesw.click"]

    @property
    def icon(self) -> str:
        return "🌸"

    # ───────────────────────── Auth persistence & login ─────────────────────────

    @staticmethod
    def _auth_file_path() -> str:
        home_dir = os.path.expanduser("~")
        if home_dir and os.path.isdir(home_dir):
            cfg_dir = os.path.join(home_dir, ".egrabber")
            try:
                os.makedirs(cfg_dir, exist_ok=True)
                return os.path.join(cfg_dir, "alicesw_auth.json")
            except Exception:
                pass
        return os.path.join(tempfile.gettempdir(), "alicesw_auth.json")

    def _load_auth(self) -> None:
        if self._auth_loaded:
            return
        self._auth_loaded = True
        env_u = os.environ.get("ALICESW_USERNAME", "").strip()
        env_p = os.environ.get("ALICESW_PASSWORD", "")
        if env_u:
            self._username = env_u
        if env_p:
            self._password = env_p

        path = self._auth_file_path()
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if not self._username:
                    self._username = str(data.get("username") or "").strip()
                if not self._password:
                    self._password = str(data.get("password") or "")
                self._bearer_token = str(data.get("bearer_token") or "").strip()
                cookies = data.get("cookies")
                if isinstance(cookies, dict):
                    self._auth_cookies = {str(k): str(v) for k, v in cookies.items() if k and v}
                ua = data.get("user_agent")
                if isinstance(ua, str) and ua.strip():
                    self._browser_ua = ua.strip()
        except Exception:
            pass

    def _save_auth(self, token: str, cookies: dict[str, str], ua: str) -> None:
        self._bearer_token = token
        self._auth_cookies = dict(cookies or {})
        if ua:
            self._browser_ua = ua
        self._auth_loaded = True
        path = self._auth_file_path()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "username": self._username,
                        "password": self._password,
                        "bearer_token": self._bearer_token,
                        "cookies": self._auth_cookies,
                        "user_agent": self._browser_ua,
                        "updated_at": int(time.time()),
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception:
            pass

    @staticmethod
    def _extract_token_from_json(obj) -> str:
        if not isinstance(obj, dict):
            return ""
        for key in ("access_token", "accessToken", "token", "jwt"):
            val = obj.get(key)
            if isinstance(val, str) and len(val.strip()) >= 20:
                return val.strip().removeprefix("Bearer ").strip()
        data = obj.get("data")
        if isinstance(data, dict):
            return AliceSWExtension._extract_token_from_json(data)
        return ""

    def _try_api_login(self, base: str, username: str, password: str) -> tuple[str, dict[str, str]]:
        """Attempt fast direct API login before falling back to browser auto-fill."""
        if not username or not password:
            return "", {}
        s = requests.Session()
        s.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": f"{base}/login",
            "Origin": base,
        })
        endpoints = ("/api/v1/auth/login", "/api/v1/login", "/api/v1/users/login")
        payloads = (
            {"email": username, "password": password},
            {"username": username, "password": password},
            {"account": username, "password": password},
        )
        for ep in endpoints:
            for payload in payloads:
                try:
                    resp = s.post(base + ep, json=payload, timeout=10)
                    if resp.status_code == 404:
                        break
                    if resp.status_code == 200:
                        token = self._extract_token_from_json(resp.json())
                        if token:
                            return token, s.cookies.get_dict()
                except Exception:
                    continue
        return "", {}

    def _ensure_logged_in(self, base: str, failed_token: str = "") -> str:
        """Ensure we have a valid Bearer token using saved credentials, API login, or CDP auto-fill."""
        self._load_auth()
        with self._auth_lock:
            # Another thread already refreshed the token while we were waiting
            if self._bearer_token and self._bearer_token != failed_token:
                return self._bearer_token

            if not self._username or not self._password:
                u, p = _prompt_credentials_tk(self._username)
                if u and p:
                    self._username = u
                    self._password = p
                    self._save_auth(self._bearer_token, self._auth_cookies, self._browser_ua)

            # 1. Fast direct API login if credentials are set
            if self._username and self._password:
                token, cookies = self._try_api_login(base, self._username, self._password)
                if token and token != failed_token:
                    self._save_auth(token, cookies, self._browser_ua)
                    return token

            # 2. Browser CDP login (auto-fills form if credentials exist, or lets user complete CAPTCHA/login)
            exe = _find_browser_executable()
            if not exe:
                raise PermissionError(
                    "AliceSW yêu cầu đăng nhập nhưng không tìm thấy Chrome/Edge trên máy để mở cửa sổ đăng nhập."
                )

            login_url = f"{base}/login"
            browser = _CDPLoginBrowser(exe)
            token, cookies, ua = browser.wait_for_login(
                login_url=login_url,
                base_url=base,
                timeout_seconds=self.LOGIN_TIMEOUT,
                old_token=failed_token,
                username=self._username,
                password=self._password,
            )
            self._save_auth(token, cookies, ua)
            return token

    # ───────────────────────── HTTP helpers ─────────────────────────

    def _base_url(self, url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme or 'https'}://{parsed.netloc or 'alicesw.com'}"

    @staticmethod
    def _book_no(url: str) -> str:
        m = re.search(r'/books/(\d+)', url)
        if m:
            return m.group(1)
        raise ValueError(f"Không thể trích xuất mã truyện từ URL: {url}")

    @staticmethod
    def _read_id(href: str):
        m = re.search(r'/read/(\d+)', href or "")
        return m.group(1) if m else None

    def _session(self, session=None) -> requests.Session:
        self._load_auth()
        s = session or requests.Session()
        ua = self._browser_ua or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        )
        s.headers.update({
            "User-Agent": ua,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7",
        })
        if self._bearer_token:
            s.headers["Authorization"] = f"Bearer {self._bearer_token}"
        if self._auth_cookies:
            for k, v in self._auth_cookies.items():
                if not s.cookies.get(k):
                    s.cookies.set(k, v)
        return s

    def _get_html(self, url: str, session=None) -> str:
        s = self._session(session)
        resp = s.get(url, timeout=30, headers={
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return resp.text

    def _api(self, base: str, path: str, session=None, referer: str = None, _retry_auth: bool = True):
        """GET an API path; returns the 'data' payload or None. Refreshes Bearer token on 401/403."""
        s = self._session(session)
        used_token = self._bearer_token
        headers = {"Accept": "application/json, text/plain, */*"}
        if referer:
            headers["Referer"] = referer
        try:
            resp = s.get(base + path, timeout=20, headers=headers)
            if resp.status_code in (401, 403) and _retry_auth:
                self._ensure_logged_in(base, failed_token=used_token)
                return self._api(base, path, session=s, referer=referer, _retry_auth=False)
            if resp.status_code != 200:
                return None
            data = resp.json()
        except PermissionError:
            raise
        except Exception:
            return None

        if isinstance(data, dict) and "data" in data:
            code = data.get("code")
            if code in (401, 403) and _retry_auth:
                self._ensure_logged_in(base, failed_token=used_token)
                return self._api(base, path, session=s, referer=referer, _retry_auth=False)
            if code not in (None, 200, 0):
                return None
            return data["data"]
        return data

    # ───────────────────────── flight data ─────────────────────────

    @staticmethod
    def _flight_text(html: str) -> str:
        """Concatenate Next.js RSC payload chunks: self.__next_f.push([1,"..."])."""
        chunks = []
        for m in re.finditer(r'self\.__next_f\.push\((\[.*?\])\)\s*;?\s*</script>', html, re.S):
            try:
                arr = json.loads(m.group(1))
            except (json.JSONDecodeError, ValueError):
                continue
            if len(arr) > 1 and isinstance(arr[1], str):
                chunks.append(arr[1])
        return "".join(chunks)

    @staticmethod
    def _flat_objects(text: str, required_key: str):
        """Yield flat JSON objects (no nested braces) containing required_key."""
        needle = f'"{required_key}"'
        for m in re.finditer(r'\{[^{}]*\}', text):
            if needle not in m.group():
                continue
            try:
                o = json.loads(m.group())
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(o, dict):
                yield o

    def _resolve_book_id(self, url: str, session=None, html: str = None) -> str:
        """Map public book_no (URL) -> internal book id used by the API."""
        book_no = self._book_no(url)
        if book_no in self._id_cache:
            return self._id_cache[book_no]

        html = html if html is not None else self._get_html(url, session)
        flight = self._flight_text(html) or html
        internal = None
        for o in self._flat_objects(flight, "book_no"):
            if str(o.get("book_no")) == book_no and str(o.get("id", "")).isdigit():
                internal = str(o["id"])
                break
        if not internal:
            m = re.search(r'"id"\s*:\s*(\d+)\s*,[^{}]*?"book_no"\s*:\s*' + book_no + r'\b', flight)
            if m:
                internal = m.group(1)
        if not internal:
            for o in self._flat_objects(flight, "book_id"):
                if str(o.get("book_id", "")).isdigit():
                    internal = str(o["book_id"])
                    break
        internal = internal or book_no  # last resort
        self._id_cache[book_no] = internal
        return internal

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _clean_chapter_text(raw: str) -> str:
        for pat in (r'(?m)^.*?爱丽丝书屋.*$', r'(?m)^.*?alicesw\.\w+.*$', r'(?m)^.*?请收藏本站.*$'):
            raw = re.sub(pat, '', raw, flags=re.IGNORECASE)
        return re.sub(r'\n{3,}', '\n\n', raw).strip()

    @staticmethod
    def _text_to_html(text: str) -> str:
        parts = []
        for line in text.replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if line:
                safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                parts.append(f"<p>{safe}</p>")
        return "\n".join(parts)

    @staticmethod
    def _clean_title(text: str) -> str:
        """'第一章 街头偶遇 2,219 字 2026.11.06 11:15' -> '第一章 街头偶遇'"""
        t = re.sub(r'\s+', ' ', text or '').strip()
        t = re.sub(r'\s*\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}(\s+\d{1,2}:\d{2}(:\d{2})?)?', '', t)
        t = re.sub(r'\s*[\d,.]+\s*万?\s*字', '', t)
        t = re.sub(r'[\s·|]+$', '', t)
        return t.strip()

    @staticmethod
    def _chapter_title(o: dict) -> str:
        for k in ("display_title", "title", "name"):
            v = o.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        base = self._base_url(url)
        s = self._session(session)
        html = self._get_html(url, s)
        book_id = self._resolve_book_id(url, s, html)

        info = self._novel_info_from_html(html, url)
        b = self._api(base, f"/api/v1/books/{book_id}", s, url)
        if isinstance(b, dict) and b.get("title"):
            info.title = b.get("title") or info.title
            author = b.get("author")
            if isinstance(author, dict):
                info.author = author.get("pen_name") or author.get("name") or info.author
            elif isinstance(author, str) and author:
                info.author = author
            cover = b.get("cover_url") or ""
            if cover:
                info.cover_url = cover if cover.startswith("http") else base + cover
            desc = (b.get("synopsis") or b.get("summary") or b.get("description")
                    or b.get("intro") or "")
            if isinstance(desc, str) and desc.strip():
                info.description = self._text_to_html(desc.strip())
            st = str(b.get("status") or "").lower()
            if st in ("completed", "finished", "complete"):
                info.status = "Hoàn thành"
            elif st in ("ongoing", "serializing", "serial", "publishing"):
                info.status = "Đang ra"
            genres = []
            cat = b.get("category")
            if isinstance(cat, dict) and cat.get("name"):
                genres.append(cat["name"])
            for t in b.get("tags") or []:
                name = t.get("name") if isinstance(t, dict) else str(t)
                if name and name not in genres:
                    genres.append(name)
            if genres:
                info.genres = genres
        return info

    def _novel_info_from_html(self, html: str, url: str) -> NovelInfo:
        base = self._base_url(url)
        soup = BeautifulSoup(html, "lxml")

        title = soup.select_one("h1").get_text(strip=True) if soup.select_one("h1") else ""
        author = "Không rõ"
        a = soup.select_one('a[href*="/search?author="]')
        if a and a.get_text(strip=True):
            author = a.get_text(strip=True)

        cover_url = ""
        img = (soup.select_one(f'img[alt="{title}"]') if title else None) or soup.select_one("main img")
        if img:
            src = img.get("src") or img.get("data-src") or ""
            if src:
                cover_url = src if src.startswith("http") else base + src

        description = ""
        for h2 in soup.select("h2"):
            if "简介" in h2.get_text():
                parts = []
                for sib in h2.find_next_siblings():
                    if sib.name in ("h1", "h2", "h3"):
                        break
                    if sib.select_one('a[href*="/search?tag="]'):
                        continue
                    txt = sib.get_text("\n", strip=True)
                    if txt:
                        parts.append(txt)
                description = "\n".join(parts)
                break

        genres = []
        cat = soup.select_one('a[href*="/search?category="]')
        if cat:
            genres.append(cat.get_text(strip=True))
        for t in soup.select('a[href*="/search?tag="]'):
            txt = t.get_text(strip=True)
            if txt and txt not in genres:
                genres.append(txt)

        page_text = soup.get_text(" ")
        status = ""
        if "连载中" in page_text:
            status = "Đang ra"
        elif "已完结" in page_text or "完结" in page_text or "完本" in page_text:
            status = "Hoàn thành"

        return NovelInfo(title=title, author=author, cover_url=cover_url,
                         description=description, genres=genres, status=status, url=url)

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        base = self._base_url(url)
        # Ensure user is logged in before starting download if no saved Bearer token exists
        self._load_auth()
        if not self._bearer_token:
            self._ensure_logged_in(base)

        s = self._session(session)
        html = self._get_html(url, s)
        book_id = self._resolve_book_id(url, s, html)

        # (1) Full list from the API
        toc = []
        data = self._api(base, f"/api/v1/books/{book_id}/chapters", s, url)
        if isinstance(data, dict):
            data = data.get("items") or data.get("list") or data.get("chapters")
        if isinstance(data, list):
            toc = self._toc_from_objects(data)

        # (2) Fallback: initialChapters in flight data + follow next_chapter_no
        if not toc:
            toc = self._toc_from_flight(html)
            total = self._parse_total(BeautifulSoup(html, "lxml"))
            if toc and (total is None or len(toc) < total):
                toc = self._toc_by_following(toc, base, total, s)

        # (3) Fallback: TOC links in the server-rendered HTML
        if not toc:
            toc = self._toc_from_html(BeautifulSoup(html, "lxml"))

        return [ChapterInfo(index=i + 1, title=title, url=f"{base}/read/{cno}")
                for i, (cno, title) in enumerate(toc)]

    def _toc_from_objects(self, objs: list) -> list[tuple]:
        objs = [o for o in objs if isinstance(o, dict)]
        objs = [o for o in objs if o.get("status") in (None, "published")]
        for key in ("sort_order", "chapter_number", "chapter_index", "display_number"):
            if objs and all(isinstance(o.get(key), (int, float)) for o in objs):
                objs = sorted(objs, key=lambda o: o[key])
                break
        result, seen = [], set()
        for o in objs:
            cno = o.get("chapter_no") or o.get("id")
            if cno is None or not str(cno).isdigit() or str(cno) in seen:
                continue
            seen.add(str(cno))
            title = self._chapter_title(o) or f"Chương {len(result) + 1}"
            result.append((str(cno), title))
        return result

    def _toc_from_flight(self, html: str) -> list[tuple]:
        flight = self._flight_text(html)
        objs = list(self._flat_objects(flight, "chapter_no"))
        return self._toc_from_objects(objs)

    @staticmethod
    def _parse_total(soup: BeautifulSoup):
        for h in soup.select("h1, h2, h3, h4"):
            m = re.search(r'[全共]\s*(\d+)\s*章', h.get_text(" ", strip=True))
            if m:
                return int(m.group(1))
        return None

    def _toc_by_following(self, toc, base, total, s) -> list[tuple]:
        """Continue the list after the first contiguous block via next_chapter_no."""
        toc = list(toc)
        # Keep only the leading block (initialChapters = first 10 + last 10)
        first_block, prev_cno = [toc[0]], toc[0][0]
        for cno, title in toc[1:]:
            ch = self._api(base, f"/api/v1/chapters/{prev_cno}", s)
            nxt = str(ch.get("next_chapter_no")) if isinstance(ch, dict) else None
            if nxt != cno:
                break
            first_block.append((cno, title))
            prev_cno = cno
        known_titles = dict(toc)
        result = first_block
        seen = {c for c, _ in result}
        current = result[-1][0]
        for _ in range(self.MAX_FOLLOW):
            if total is not None and len(result) >= total:
                break
            ch = self._api(base, f"/api/v1/chapters/{current}", s)
            if not isinstance(ch, dict) or not ch.get("next_chapter_no"):
                break
            nxt = str(ch["next_chapter_no"])
            if nxt in seen:
                break
            title = known_titles.get(nxt)
            if not title:
                nch = self._api(base, f"/api/v1/chapters/{nxt}", s)
                title = self._chapter_title((nch or {}).get("chapter") or {}) if isinstance(nch, dict) else ""
            seen.add(nxt)
            result.append((nxt, title or f"Chương {len(result) + 1}"))
            current = nxt
            time.sleep(self.FOLLOW_DELAY)
        return result

    def _toc_from_html(self, soup: BeautifulSoup) -> list[tuple]:
        container = None
        for h in soup.select("h2, h3"):
            if "目录" in h.get_text():
                node = h.parent
                while node is not None and not node.select('a[href*="/read/"]'):
                    node = node.parent
                container = node
                break
        result, seen = [], set()
        for a in (container or soup).select('a[href*="/read/"]'):
            cno = self._read_id(a.get("href"))
            if not cno or cno in seen:
                continue
            title = self._title_from_link(a)
            if not title or any(title == n or title.startswith(n) for n in NAV_TEXTS):
                continue
            seen.add(cno)
            result.append((cno, title))
        return result

    def _title_from_link(self, a) -> str:
        for el in a.find_all(True):
            if el.find(True):
                continue
            txt = self._clean_title(el.get_text(" ", strip=True))
            if txt and not re.fullmatch(r'[\d,.\s:·万字/-]*', txt):
                return txt
        return self._clean_title(a.get_text(" ", strip=True))

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        base = self._base_url(chapter_url)
        cno = self._read_id(chapter_url)

        if cno:
            self._load_auth()
            used_token = self._bearer_token
            d = self._api(base, f"/api/v1/chapters/{cno}", session, chapter_url)
            if isinstance(d, dict) and d.get("can_read") is False:
                # Token may be missing or expired; prompt login once and retry
                self._ensure_logged_in(base, failed_token=used_token)
                d = self._api(base, f"/api/v1/chapters/{cno}", session, chapter_url)

            if isinstance(d, dict):
                if d.get("can_read") is False:
                    raise PermissionError("Chương này bị khóa (tài khoản chưa mua hoặc không có quyền đọc).")
                raw = d.get("content")
                if isinstance(raw, str) and raw.strip():
                    raw = self._clean_chapter_text(raw)
                    html = raw if re.search(r'<(p|br|div)\b', raw) else self._text_to_html(raw)
                    title = self._chapter_title(d.get("chapter") or {}) if isinstance(d.get("chapter"), dict) else ""
                    return ChapterContent(title=title, content_html=html)

        return self._content_from_html(chapter_url, session)

    def _content_from_html(self, chapter_url: str, session=None) -> ChapterContent:
        html = self._get_html(chapter_url, session)
        soup = BeautifulSoup(html, "lxml")
        title = ""
        h1 = soup.select_one("h1")
        if h1:
            title = self._clean_title(h1.get_text(" ", strip=True))

        # Flight data usually carries {"content": "..."} for the chapter
        best = ""
        for m in re.finditer(r'"content"\s*:\s*("(?:[^"\\]|\\.)*")', self._flight_text(html)):
            try:
                val = json.loads(m.group(1))
            except (json.JSONDecodeError, ValueError):
                continue
            if len(val) > len(best):
                best = val
        if len(best) > 100:
            return ChapterContent(title=title, content_html=self._text_to_html(self._clean_chapter_text(best)))

        content_html = ""
        for sel in ["article", '[class*="chapter-content"]', '[class*="content"]', "main"]:
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) > 200:
                for junk in el.select("script, style, nav, header, footer, button, h1"):
                    junk.decompose()
                paras = [p for p in el.select("p") if p.get_text(strip=True)]
                content_html = ("\n".join(str(p) for p in paras) if len(paras) >= 2
                                else self._text_to_html(el.get_text("\n")))
                break
        return ChapterContent(title=title, content_html=self._clean_chapter_text(content_html))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        """AliceSW uses random chapter numbers, not sequential ones."""
        return base_url