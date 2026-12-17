"""
Display-only translation of novel metadata (title, author, genres, summary)
supporting Google Translate, MS Bing, DeepL, and Yandex.
Translations are stored per-novel inside each novel's novel_info.json
(with an in-memory session cache) and are NEVER written into EPUB files.
"""
import json
import re
import threading
import time
from pathlib import Path

import requests

ENDPOINT = "https://translate.googleapis.com/translate_a/single"
MAX_CHUNK = 4000

LANGUAGES = {
    "Tiếng Việt": "vi",
    "English": "en",
    "中文 (简体)": "zh-CN",
    "日本語": "ja",
    "한국어": "ko",
}

PROVIDERS = {
    "Google Translate": "google",
    "MS Bing": "bing",
    "DeepL": "deepl",
    "Yandex": "yandex",
}


def html_to_text(html: str) -> str:
    text = re.sub(r'<\s*(br|/p|/div|/li)\s*/?>', '\n', html or "", flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&")
            .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    return re.sub(r'\n\s*\n+', '\n', text).strip()


class Translator:
    def __init__(self, settings, data_dir: str = None):
        self.settings = settings
        self._lock = threading.Lock()
        self._cache: dict[str, str] = {}
        self._bing_token: str = ""
        self._bing_token_ts: float = 0.0

    # ───────────────────────── settings ─────────────────────────

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("translate_enabled", False))

    @property
    def target(self) -> str:
        return self.settings.get("translate_target", "vi") or "vi"

    @property
    def provider(self) -> str:
        return self.settings.get("translate_provider", "google") or "google"

    def _key(self, text: str) -> str:
        if self.provider == "google":
            return f"{self.target}|{text}"
        return f"{self.provider}|{self.target}|{text}"

    # ───────────────────────── cache ─────────────────────────

    def cached(self, text: str):
        """Translation from cache, or None if not translated yet."""
        if not text or not text.strip():
            return text
        return self._cache.get(self._key(text))

    def display(self, text: str) -> str:
        """Translated text if the feature is on and cached, else the original."""
        if not self.enabled:
            return text
        t = self.cached(text)
        return t if t else text

    def clear_cache(self):
        with self._lock:
            self._cache = {}

    def _save(self):
        """In-memory cache only; per-novel translations live in novel_info.json."""
        pass

    # ───────────────────────── network ─────────────────────────

    def _request_google(self, text: str) -> str:
        resp = requests.get(ENDPOINT, timeout=15, params={
            "client": "gtx", "sl": "auto", "tl": self.target, "dt": "t", "q": text,
        }, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        data = resp.json()
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])

    def _request_bing(self, text: str) -> str:
        now = time.time()
        if not self._bing_token or now - self._bing_token_ts > 480:
            auth = requests.get("https://edge.microsoft.com/translate/auth",
                                timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            auth.raise_for_status()
            self._bing_token = auth.text.strip()
            self._bing_token_ts = now
        lang = "zh-Hans" if self.target.lower().startswith("zh") else self.target
        resp = requests.post(
            "https://api-edge.cognitive.microsofttranslator.com/translate",
            params={"from": "", "to": lang, "api-version": "3.0", "includeSentenceLength": "true"},
            headers={
                "Authorization": f"Bearer {self._bing_token}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0",
            },
            json=[{"Text": text}],
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return data[0]["translations"][0]["text"]

    def _request_deepl(self, text: str) -> str:
        api_key = (self.settings.get("deepl_api_key", "") or "").strip()
        if not api_key:
            raise RuntimeError("Missing DeepL API key")
        base = "https://api-free.deepl.com/v2/translate" if api_key.endswith(":fx") \
            else "https://api.deepl.com/v2/translate"
        lang = "ZH" if self.target.lower().startswith("zh") else self.target.upper()
        resp = requests.post(
            base,
            headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
            data={"text": text, "target_lang": lang},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["translations"][0]["text"]

    def _request_yandex(self, text: str) -> str:
        lang = "zh" if self.target.lower().startswith("zh") else self.target
        resp = requests.post(
            "https://translate.yandex.net/api/v1/tr.json/translate",
            params={"srv": "android", "lang": lang},
            data={"text": text},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return "\n".join(data.get("text") or [])

    def _request(self, text: str) -> str:
        prov = self.provider
        if prov == "bing":
            try:
                return self._request_bing(text)
            except Exception:
                return self._request_google(text)
        if prov == "deepl":
            try:
                return self._request_deepl(text)
            except Exception:
                return self._request_google(text)
        if prov == "yandex":
            try:
                return self._request_yandex(text)
            except Exception:
                return self._request_google(text)
        return self._request_google(text)

    def translate(self, text: str) -> str:
        """Blocking translate with cache. Returns original text on failure."""
        if not text or not text.strip():
            return text
        hit = self.cached(text)
        if hit is not None:
            return hit
        try:
            parts, buf = [], ""
            for line in text.split("\n"):
                if len(buf) + len(line) + 1 > MAX_CHUNK and buf:
                    parts.append(buf)
                    buf = ""
                buf += (line + "\n")
            if buf:
                parts.append(buf)
            result = "\n".join(self._request(p.rstrip("\n")) for p in parts).strip()
        except Exception:
            return text
        if result:
            with self._lock:
                self._cache[self._key(text)] = result
                self._save()
        return result or text

    def translate_async(self, texts, callback, tk_widget=None):
        """Translate texts in a background thread, then call callback(dict original->translated).
        If tk_widget is given, the callback runs on the Tk main thread."""
        texts = [t for t in dict.fromkeys(texts) if t and t.strip()]

        def work():
            result = {t: self.translate(t) for t in texts}
            if tk_widget is not None:
                try:
                    tk_widget.after(0, lambda: callback(result))
                except Exception:
                    pass
            else:
                callback(result)

        threading.Thread(target=work, daemon=True).start()
