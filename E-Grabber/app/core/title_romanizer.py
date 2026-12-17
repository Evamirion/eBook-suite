"""
Convert novel TITLES according to their original language (display / file name only,
never written inside the EPUB):

    Chinese  -> Hán Việt reading      庆余年 -> Khánh Dư Niên
    Japanese -> Hepburn romanization  転生したらスライムだった件 -> Tensei Shitara Suraimu Datta Ken
    Others   -> translated to Vietnamese with the selected translator
    Unknown  -> ask the user (see app/gui/title_mode_dialog.py)

Modes: "hanviet" | "hepburn" | "translate" | "keep" | "" (= unknown, ask).
"""
import json
import re
import threading
from pathlib import Path
from urllib.parse import urlparse

MODES = {
    "hanviet": "Hán Việt",
    "hepburn": "Hepburn (Romaji)",
    "translate": "Dịch tiếng Việt",
    "keep": "Giữ nguyên tên gốc",
}

_ASSET = Path(__file__).resolve().parents[2] / "assets" / "hanviet.json"
_hanviet: dict | None = None
_kakasi = None
_lock = threading.Lock()

_KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]")
# Letters that only (or almost only) appear in Vietnamese
_VI = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
                 r"ẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼẾỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴỶỸ]")

# Site language for built-in extensions that don't declare LANGUAGE (by extension name keyword)
_KNOWN_SITE_LANG = {
    "alicesw": "zh", "bgnovel": "zh", "fanqie": "zh", "jgwxs": "zh", "qbtr": "zh",
    "empirenovel": "en", "genesis": "en",
}
_TLD_LANG = {"cn": "zh", "tw": "zh", "hk": "zh", "jp": "ja", "kr": "ko", "vn": "vi"}

_FULLWIDTH = {
    "：": ": ", "，": ", ", "、": ", ", "。": ". ", "！": "! ", "？": "? ", "；": "; ",
    "（": " (", "）": ") ", "【": " [", "】": "] ", "《": " ", "》": " ", "「": " ", "」": " ",
    "『": " ", "』": " ", "·": " ", "・": " ", "～": " ~ ", "—": " - ", "_": " ", "　": " ",
}


# ───────────────────────── language detection ─────────────────────────

def site_language(ext=None, url: str = "") -> str:
    """Best guess of the site's title language ('' if unknown)."""
    if ext is not None:
        lang = getattr(ext, "language", "") or ""
        if lang:
            return lang
        if getattr(ext, "is_manga", False):
            return "vi"
        name = (getattr(ext, "name", "") or "").lower()
        if _HAN.search(name):
            return "zh"
        for key, lang in _KNOWN_SITE_LANG.items():
            if key in name:
                return lang
    host = ""
    try:
        host = urlparse((url or "").replace("{0}", "0")).netloc.lower()
    except Exception:
        pass
    tld = host.rsplit(".", 1)[-1] if "." in host else ""
    return _TLD_LANG.get(tld, "")


def detect_language(title: str, site_lang: str = "") -> str:
    """'zh' | 'ja' | 'ko' | 'vi' | 'other' | 'unknown'."""
    t = title or ""
    if _KANA.search(t):
        return "ja"
    if _HANGUL.search(t):
        return "ko"
    if _HAN.search(t):
        if site_lang in ("zh", "ja"):
            return site_lang
        return "unknown"          # Han only: Chinese or Japanese kanji? -> ask
    if _VI.search(t) or site_lang == "vi":
        return "vi"
    if _LATIN.search(t):
        return "other"
    return "unknown"


def auto_mode(title: str, ext=None, url: str = "") -> str:
    """Default conversion mode for a title; '' means unknown (ask the user)."""
    lang = detect_language(title, site_language(ext, url))
    return {"zh": "hanviet", "ja": "hepburn", "ko": "translate",
            "other": "translate", "vi": "keep"}.get(lang, "")


# ───────────────────────── converters ─────────────────────────

def _load_hanviet() -> dict:
    global _hanviet
    with _lock:
        if _hanviet is None:
            try:
                _hanviet = json.loads(_ASSET.read_text(encoding="utf-8"))
            except Exception:
                _hanviet = {}
    return _hanviet


def _tidy(text: str) -> str:
    for k, v in _FULLWIDTH.items():
        text = text.replace(k, v)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.:;!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text.strip(" -")


def _cap(word: str) -> str:
    """Upper-case the first letter (skipping leading punctuation)."""
    m = re.search(r"[^\W\d_]", word or "")
    if not m:
        return word
    i = m.start()
    return word[:i] + word[i].upper() + word[i + 1:]


def to_hanviet(title: str) -> str:
    """Chinese title -> Hán Việt (Title Case). Unknown characters are kept as-is."""
    table = _load_hanviet()
    parts = []
    for ch in title or "":
        if _HAN.match(ch):
            parts.append(" " + _cap(table.get(ch, ch)) + " ")
        else:
            parts.append(ch)
    return _tidy("".join(parts))


_PARTICLES = {"no", "wa", "ga", "wo", "o", "ni", "de", "to", "e", "mo", "ya", "ka", "ha"}


def to_hepburn(title: str) -> str:
    """Japanese title -> Hepburn romaji (Title Case, particles in lower case)."""
    global _kakasi
    try:
        if _kakasi is None:
            import pykakasi
            _kakasi = pykakasi.kakasi()
        items = _kakasi.convert(title or "")
    except Exception:
        return title
    words = []
    for it in items:
        orig, rom = it.get("orig", ""), (it.get("hepburn") or "").strip()
        if not rom or not re.search(r"[A-Za-z]", rom):
            words.append(orig)
            continue
        for w in rom.split():
            words.append(w)
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        if lw == "ha" and i > 0:          # topic particle は is read "wa"
            lw = w = "wa"
        out.append(lw if (i > 0 and lw in _PARTICLES) else _cap(w))
    return _tidy(" ".join(out))


def convert_title(title: str, mode: str, translator=None, blocking: bool = False):
    """
    Converted title, or None if not available yet (translation not cached and
    blocking=False) / mode unknown.
    """
    if not title:
        return title
    if mode == "hanviet":
        return to_hanviet(title)
    if mode == "hepburn":
        return to_hepburn(title)
    if mode == "keep":
        return title
    if mode == "translate" and translator is not None:
        hit = translator.cached(title)
        if hit:
            return hit
        if blocking:
            return translator.translate(title)
        return None
    return None
