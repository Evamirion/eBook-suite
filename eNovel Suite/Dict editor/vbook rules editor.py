#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vBook Rules Editor — Trình biên tập quy tắc QuickTranslate cho vBook (.txt / .md)
Hỗ trợ:
- Sử dụng hệ thống token vBook: <ne>, <vp>, <pn>, <hv>, <w>, <n>, <y>, <L> (kèm :min-max / :n)
- Kiểm tra & bôi đỏ quy tắc lỗi: thiếu cụm neo, thiếu {0}/{1}..., hoặc số lượng cụm trả nghĩa != số cụm neo
- Mở / lưu file quy tắc (.txt / .md), giữ comment & dòng trống
- Thêm mới, xóa, gộp quy tắc trùng nhau (chỉ giữ quy tắc mới nhất ở dưới của file)
- Copy sang Rules extract (mở hộp thoại điền sẵn Quy tắc & Nghĩa để chỉnh sửa trước khi ghi vào rule_name_*.txt)
- Dịch nhanh qua Google Translate, Bing Translator, dichngay.com (VietPhrase)
- Nút Trợ giúp hiển thị quy định token từ vbook base rule
- Tăng/giảm cỡ chữ (mặc định 14px) & chuyển đổi chế độ Sáng / Tối
"""

import html
import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

try:
    import requests
except ImportError:
    requests = None

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIntValidator,
    QKeySequence,
    QPalette,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)


VBOOK_TOKEN_SPECS: List[Tuple[str, str, str]] = [
    ("<ne>", "<ne>", "Cụm trong từ điển Name"),
    ("<vp>", "<vp>", "Cụm trong từ điển VietPhrase"),
    ("<pn>", "<pn>", "Cụm trong từ điển Pronoun"),
    ("<hv>", "<hv>", "Một ký tự Hán Việt"),
    ("<w>", "<w>", "Viết tắt của <ne|pn|vp> (thử từ trái sang phải)"),
    ("<n>", "<n>", "Chuỗi số Hán hoặc Ả Rập (kể cả 十百千万萬亿億); sinh số Ả Rập"),
    ("<y>", "<y>", "Số đọc từng chữ số, không nhận 十百千 (năm/mã số)"),
    ("<L>", "<L>", "Nhãn chương 章卷集节節幕回折; sinh nhãn tiếng Việt"),
    ("<ne|vp>", "<ne|vp>", "Cụm trong từ điển Name hoặc VietPhrase"),
    ("<ne|pn>", "<ne|pn>", "Cụm trong từ điển Name hoặc Pronoun"),
]

VBOOK_BASE_RULE_HELP = """# Rule QuickTranslate — ALL IN ONE, NORMALIZED V18 COMPACT NUMBERS
#
# Mục tiêu: loại rule lỗi và giảm cảnh báo neo đông.
# Nhập bằng chế độ THAY THẾ.
# ===========================================================================
# QUY ĐỊNH TOKEN (theo [HƯỚNG DẪN] qt-translate-rules.md)
# ===========================================================================
# <n> : chuỗi số Hán hoặc Ả Rập, kể cả 十百千万萬亿億; sinh số Ả Rập.
# <y> : số đọc từng chữ số, không nhận 十百千; dùng cho năm/mã số.
# <L> : một nhãn chương 章卷集节節幕回折; sinh tên nhãn tiếng Việt.
# <ne> : cụm trong từ điển Name.    <pn> : cụm trong từ điển Pronoun.
# <vp> : cụm trong từ điển VietPhrase. <hv> : một ký tự Hán Việt.
# <w> : viết tắt của <ne|pn|vp>; thử theo thứ tự từ trái sang phải.
# :min-max giới hạn SỐ KÝ TỰ token nuốt; :n là độ dài cố định.
# (a|b) là nhóm ký tự thay thế; (a|b)? cho phép vắng; nhóm không sinh capture.
# {0}, {1}, ... tham chiếu TOKEN theo thứ tự xuất hiện; chữ thường/nhóm không được đánh số.
# Mỗi rule phải có ít nhất một ký tự thường làm neo và phải dùng mọi capture.
# Engine tự chặn <n>/<y> nuốt một phần chuỗi số dài hơn; không tự thêm dấu phân cách số."""

# Token hợp lệ theo vBook base rule (hỗ trợ token đơn hoặc ghép như <hv|ne:1-2>, <ne|pn:1-4>)
_SINGLE_TOK = r"(?:n|y|L|ne|pn|vp|hv|w)(?::\d+(?:-\d+)?)?"
VBOOK_TOKEN_RE = re.compile(rf"<{_SINGLE_TOK}(?:\|{_SINGLE_TOK})*>")
ANY_TAG_RE = re.compile(r"<[^>]+>")
CAPTURE_REF_RE = re.compile(r"\{(\d+)\}")


# Nhận diện token chưa đóng dạng <ne... hoặc <hv|ne... (chỉ bắt các thẻ ASCII token)
_UNCLOSED_TOKEN_RE = re.compile(r"<(?:n|y|L|ne|pn|vp|hv|w)(?::[0-9-]*)?(?:\|(?:n|y|L|ne|pn|vp|hv|w)(?::[0-9-]*)?)*(?![>|:\w-])")


def _check_balanced_delimiters(text: str, check_angle: bool = True) -> Optional[str]:
    """Kiểm tra cân bằng cặp dấu (), {}, <> (không cho phép lồng/thừa <> hoặc {})."""
    paren_depth = 0
    brace_depth = 0
    angle_depth = 0
    for ch in text:
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            if paren_depth == 0:
                return "Thiếu dấu mở ( cho dấu )"
            paren_depth -= 1
        elif ch == "{":
            if brace_depth > 0:
                return "Thừa dấu mở { (không đủ cặp dấu {})"
            brace_depth += 1
        elif ch == "}":
            if brace_depth == 0:
                return "Thiếu dấu mở { cho dấu }"
            brace_depth -= 1
        elif check_angle and ch == "<":
            if angle_depth > 0:
                return "Thừa dấu mở < (không đủ cặp dấu <>)"
            angle_depth += 1
        elif check_angle and ch == ">":
            if angle_depth == 0:
                return "Thiếu dấu mở < cho dấu >"
            angle_depth -= 1

    if paren_depth != 0:
        return "Thiếu dấu đóng )"
    if brace_depth != 0:
        return "Thiếu dấu đóng }"
    if check_angle and angle_depth != 0:
        return "Thiếu dấu đóng > cho cụm neo"
    if check_angle and _UNCLOSED_TOKEN_RE.search(text):
        return "Thiếu dấu đóng > cho cụm neo"
    return None


def _extract_fixed_literal_text(pattern: str) -> str:
    """Trích xuất phần ký tự cố định nằm ngoài cặp () và không thuộc thẻ neo <>."""
    if not pattern:
        return ""
    out = []
    depth = 0
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "(":
            depth += 1
            i += 1
        elif ch == ")":
            if depth > 0:
                depth -= 1
                i += 1
                while i < n and pattern[i] in "?*+":
                    i += 1
            else:
                i += 1
        elif depth == 0:
            out.append(ch)
            i += 1
        else:
            i += 1
    outside = "".join(out)
    outside = VBOOK_TOKEN_RE.sub("", outside)
    outside = re.sub(r"[\s?*+^$|\\(){}<>]", "", outside)
    return outside


def extract_vbook_tokens(pattern: str) -> List[str]:
    """Quét toàn bộ cụm từ trước dấu = để lấy tất cả token neo vBook (đơn hoặc ghép)."""
    return VBOOK_TOKEN_RE.findall(pattern or "")


def format_tokens_display(pattern: str) -> str:
    tokens = extract_vbook_tokens(pattern)
    return ", ".join(tokens)


def validate_vbook_rule(pattern: str, value: str) -> Optional[str]:
    """
    Kiểm tra tính hợp lệ của rule vBook:
    - Cặp dấu (), {}, <> phải cân xứng đầy đủ
    - Có ít nhất 1 cụm neo hợp lệ (<ne>, <vp>, <pn>, <hv>, <w>, <n>, <y>, <L> hoặc ghép <hv|ne:1-2>)
    - Có ít nhất 1 ký tự/từ cố định nằm ngoài cặp ()
    - Mỗi cụm neo {0}..{N-1} phải được dùng ít nhất 1 lần (cho phép lặp lại như {0}{1}-{0}{2})
    """
    pat = (pattern or "").strip()
    val = (value or "").strip()

    delim_err = _check_balanced_delimiters(pat, check_angle=True)
    if delim_err:
        return delim_err

    val_delim_err = _check_balanced_delimiters(val, check_angle=False)
    if val_delim_err:
        return f"Phần nghĩa: {val_delim_err}"

    for m in ANY_TAG_RE.finditer(pat):
        tag_txt = m.group(0)
        if re.fullmatch(r"<[A-Za-z0-9_:|\-]+>", tag_txt) and not VBOOK_TOKEN_RE.fullmatch(tag_txt):
            return f"Cụm neo không hợp lệ: {tag_txt}"

    tokens = extract_vbook_tokens(pat)
    if not tokens:
        return "Thiếu cụm neo (<ne>, <vp>, <pn>, <hv>, <w>, <n>, <y>, <L>)"

    fixed_text = _extract_fixed_literal_text(pat)
    if not fixed_text:
        return "Không có từ/ký tự cố định nào nằm ngoài cặp ()"

    refs = [int(m.group(1)) for m in CAPTURE_REF_RE.finditer(val)]
    if not refs:
        return f"Thiếu cụm trả nghĩa ({{0}}...) cho {len(tokens)} cụm neo"

    expected = set(range(len(tokens)))
    ref_set = set(refs)
    if ref_set != expected:
        missing = sorted(expected - ref_set)
        extra = sorted(ref_set - expected)
        parts = []
        if missing:
            parts.append("thiếu " + ", ".join(f"{{{i}}}" for i in missing))
        if extra:
            parts.append("dư/sai " + ", ".join(f"{{{i}}}" for i in extra))
        return "Cụm trả nghĩa không khớp số cụm neo (" + "; ".join(parts) + ")"

    return None


def check_vbook_warnings(pattern: str, value: str = "") -> List[str]:
    """Cảnh báo các quy tắc vẫn hợp lệ nhưng có thể hoạt động không đúng mục đích."""
    pat = (pattern or "").strip()
    if not pat:
        return []
    warns: List[str] = []
    # 1. Cụm neo không đi kèm khóa giới hạn ký tự (:x hoặc :x-y)
    for tok in extract_vbook_tokens(pat):
        inner = tok[1:-1]
        if not re.search(r":\d+(?:-\d+)?$", inner):
            warns.append(f"Cụm neo {tok} chưa có giới hạn ký tự (:x hoặc :x-y)")
    # 2. Quy tắc chỉ có 1 ký tự cố định ngoài dấu ()
    fixed_text = _extract_fixed_literal_text(pat)
    if len(fixed_text) == 1:
        warns.append(f"Chỉ có 1 ký tự cố định ('{fixed_text}'), có thể bắt nhầm")
    return warns

def replace_or_insert_token(pattern: str, new_token: str) -> str:
    """Thay thế token đầu tiên nếu có 1 token, hoặc thêm vào đầu nếu chưa có."""
    pat = (pattern or "").strip()
    tokens = extract_vbook_tokens(pat)
    if len(tokens) == 1:
        return VBOOK_TOKEN_RE.sub(new_token, pat, count=1).strip()
    return f"{new_token}{pat}"


def apply_token_length_limit(pattern: str, min_str: str, max_str: str) -> str:
    """Thêm hoặc ghi đè giới hạn số từ (:x-y hoặc :x) cho mọi cụm neo trong quy tắc."""
    min_s = (min_str or "").strip()
    max_s = (max_str or "").strip()
    min_v = int(min_s) if min_s.isdigit() and int(min_s) > 0 else None
    max_v = int(max_s) if max_s.isdigit() and int(max_s) > 0 else None

    if min_v is not None and max_v is not None:
        lo, hi = (min_v, max_v) if min_v <= max_v else (max_v, min_v)
        limit_suf = f":{lo}" if lo == hi else f":{lo}-{hi}"
    elif min_v is not None:
        limit_suf = f":{min_v}"
    elif max_v is not None:
        limit_suf = f":{max_v}"
    else:
        limit_suf = ""

    def _repl(m):
        inner = m.group(0)[1:-1]
        parts = [re.sub(r":\d+(?:-\d+)?$", "", p) for p in inner.split("|")]
        return "<" + "|".join(parts) + limit_suf + ">"

    return VBOOK_TOKEN_RE.sub(_repl, pattern or "")


def extract_token_length_limit(pattern: str) -> Tuple[str, str]:
    """Trích xuất (min, max) từ cụm neo đầu tiên trong quy tắc."""
    m = VBOOK_TOKEN_RE.search(pattern or "")
    if not m:
        return "", ""
    inner = m.group(0)[1:-1]
    lm = re.search(r":(\d+)(?:-(\d+))?$", inner)
    if not lm:
        return "", ""
    return lm.group(1), (lm.group(2) or "")


def rule_skeleton(pattern: str) -> str:
    """Chuẩn hóa quy tắc bằng cách thay mọi cụm neo bằng <*> để phát hiện các quy tắc chỉ khác cụm neo."""
    pat = (pattern or "").strip()
    if not pat or not VBOOK_TOKEN_RE.search(pat):
        return ""
    skel = VBOOK_TOKEN_RE.sub("<*>", pat)
    # Bỏ qua nếu toàn bộ chỉ là cụm neo không có chữ thường làm ngữ cảnh
    if not skel.replace("<*>", "").strip():
        return ""
    return skel


def parse_rule_line(raw_line: str) -> Optional[Tuple[str, str, str]]:
    """Tách 1 dòng quy tắc thành (tokens_summary, pattern_full, value)."""
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    left, right = stripped.split("=", 1)
    pattern = left.strip()
    value = right.strip()
    if not pattern:
        return None
    return format_tokens_display(pattern), pattern, value


def find_worddata_dir(start_path: Optional[str] = None) -> str:
    candidates: List[str] = []
    if start_path:
        cur = os.path.dirname(os.path.abspath(start_path))
        for _ in range(4):
            candidates.append(os.path.join(cur, "WordData"))
            if os.path.basename(cur).lower() == "worddata":
                return cur
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent

    app_dir = os.path.dirname(os.path.abspath(__file__))
    candidates.extend([
        os.path.join(app_dir, "WordData"),
        os.path.join(os.path.dirname(app_dir), "WordData"),
        os.path.join(os.getcwd(), "WordData"),
    ])
    for c in candidates:
        if os.path.isdir(c):
            return c
    return os.path.join(os.path.dirname(app_dir), "WordData")


def hide_console_window():
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)
        except Exception:
            pass


# ==============================================================================
# 1. TRA CỨU PHIÊN ÂM HÁN VIỆT
# ==============================================================================

class HanVietLookup:
    def __init__(self):
        self.mapping: Dict[str, str] = {}
        self.loaded_path: Optional[str] = None
        self.auto_load()

    def auto_load(self):
        wd = find_worddata_dir()
        for name in ("ChinesePhienAmWords.txt", "ChinesePhienAmWords.md"):
            p = os.path.join(wd, name)
            if os.path.isfile(p):
                self.load_file(p)
                return

    def load_file(self, path: str):
        mapping: Dict[str, str] = {}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    if k:
                        mapping[k] = v
            self.mapping = mapping
            self.loaded_path = path
        except Exception:
            pass

    def convert(self, text: str) -> str:
        if not self.mapping or not text:
            return ""
        out: List[str] = []
        i = 0
        n = len(text)
        max_len = 6
        while i < n:
            if text[i] == "<":
                m_tok = VBOOK_TOKEN_RE.match(text, i)
                if m_tok:
                    out.append(m_tok.group(0))
                    i = m_tok.end()
                    continue
            matched = False
            for l in range(min(max_len, n - i), 0, -1):
                sub = text[i : i + l]
                if sub in self.mapping:
                    out.append(self.mapping[sub])
                    i += l
                    matched = True
                    break
            if not matched:
                out.append(text[i])
                i += 1
        return " ".join(x for x in out if x.strip()).strip()


# ==============================================================================
# 2. DỊCH THUẬT: GOOGLE TRANSLATE, BING TRANSLATOR, DICHNGAY.COM
# ==============================================================================

@dataclass
class TranslatorConfig:
    timeout: int = 12
    dichngay_cookie: str = ""
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )


class TranslatorService:
    """Quản lý gọi API dịch từ Google, Bing và dichngay.com."""

    def __init__(self, config: TranslatorConfig):
        self.config = config
        self._session = requests.Session() if requests else None

    def _ensure_requests(self):
        if requests is None or self._session is None:
            raise RuntimeError("Thiếu thư viện 'requests'. Hãy cài đặt bằng: pip install requests")

    def translate_google(self, text: str, src: str = "auto", dest: str = "vi") -> str:
        self._ensure_requests()
        if not text.strip():
            return ""
        url = "https://translate.googleapis.com/translate_a/single"
        params = {"client": "gtx", "sl": src, "tl": dest, "dt": "t", "q": text}
        headers = {"User-Agent": self.config.user_agent}
        resp = self._session.get(url, params=params, headers=headers, timeout=self.config.timeout)
        resp.raise_for_status()
        data = resp.json()
        parts = []
        if isinstance(data, list) and data and isinstance(data[0], list):
            for seg in data[0]:
                if isinstance(seg, list) and seg and seg[0]:
                    parts.append(str(seg[0]))
        result = "".join(parts).strip()
        if not result:
            raise RuntimeError("Google Translate không trả về kết quả.")
        return result

    def translate_bing(self, text: str, src: str = "auto-detect", dest: str = "vi") -> str:
        self._ensure_requests()
        if not text.strip():
            return ""
        page_url = "https://www.bing.com/translator"
        headers = {"User-Agent": self.config.user_agent}
        r0 = self._session.get(page_url, headers=headers, timeout=self.config.timeout)
        html_text = r0.text
        ig_m = re.search(r'IG:"([^"]+)"', html_text)
        token_m = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)"', html_text)
        if not token_m:
            api_url = "https://www.bing.com/ttranslatev3"
            payload = {"fromLang": src, "text": text, "to": dest}
            r = self._session.post(api_url, data=payload, headers=headers, timeout=self.config.timeout)
            r.raise_for_status()
            data = r.json()
        else:
            key, token = token_m.group(1), token_m.group(2)
            ig = ig_m.group(1) if ig_m else ""
            api_url = f"https://www.bing.com/ttranslatev3?isVertical=1&&IG={ig}&IID=translator.5023.1"
            payload = {"fromLang": src, "text": text, "to": dest, "token": token, "key": key}
            r = self._session.post(api_url, data=payload, headers=headers, timeout=self.config.timeout)
            r.raise_for_status()
            data = r.json()

        if isinstance(data, list) and data:
            trans = data[0].get("translations", [])
            if trans and isinstance(trans[0], dict):
                res = str(trans[0].get("text", "")).strip()
                if res:
                    return res
        raise RuntimeError("Không thể dịch qua Bing Translator.")

    def translate_dichngay(self, text: str, tl: str = "vi") -> str:
        """Gọi API dichngay.com (/translate/text) với payload {content, tl}."""
        self._ensure_requests()
        if not text.strip():
            return ""

        headers = {
            "User-Agent": self.config.user_agent,
            "Origin": "https://dichngay.com",
            "Referer": "https://dichngay.com/",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.config.dichngay_cookie.strip():
            headers["Cookie"] = self.config.dichngay_cookie.strip()

        url = "https://dichngay.com/translate/text"
        payload = {"content": text, "tl": tl}

        resp = self._session.post(
            url, json=payload, headers=headers, timeout=self.config.timeout
        )
        if resp.status_code == 403:
            raise RuntimeError(
                "dichngay.com chặn truy cập (Cloudflare 403). "
                "Hãy mở dichngay.com trên trình duyệt, copy Cookie và dán vào Cài đặt."
            )
        resp.raise_for_status()

        content_type = resp.headers.get("Content-Type", "")
        if "application/json" in content_type or resp.text.lstrip().startswith("{"):
            data = resp.json()
            if isinstance(data, dict):
                inner = data.get("data")
                if isinstance(inner, dict):
                    content = inner.get("content")
                    if isinstance(content, str):
                        return content.strip()
                for key in ("content", "vietphrase", "translatedText", "result", "text"):
                    val = data.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        else:
            raw_html = resp.text
            cleaned = re.sub(r"<[^>]+>", " ", raw_html)
            cleaned = html.unescape(cleaned).strip()
            if cleaned and "cloudflare" not in cleaned.lower():
                return cleaned

        raise RuntimeError("Không đọc được kết quả dịch từ API dichngay.com.")


# ==============================================================================
# 3. MODEL DỮ LIỆU QUY TẮC VBOOK
# ==============================================================================

class VbookRuleTableModel(QAbstractTableModel):
    """Model bảng ảo hóa cho các quy tắc QuickTranslate vBook."""

    dataModified = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tags: List[str] = []
        self.patterns: List[str] = []
        self.values: List[str] = []
        self.errors: List[Optional[str]] = []
        self.warnings: List[List[str]] = []
        self.raw_lines: List[str] = []
        self.entry_raw_indices: List[int] = []
        self.filtered_indices: List[int] = []
        self.modified: bool = False
        self._sort_col: int = -1
        self._sort_order: Qt.SortOrder = Qt.AscendingOrder

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.filtered_indices)

    def columnCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return 4

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ["Dòng", "Cụm neo", "Quy tắc", "Nghĩa / Quy tắc dịch"][section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self.filtered_indices):
            return None
        real_idx = self.filtered_indices[row]
        col = index.column()
        err_msg = self.errors[real_idx] if real_idx < len(self.errors) else None
        warn_list = self.warnings[real_idx] if real_idx < len(self.warnings) else []

        if role == Qt.DisplayRole:
            if col == 0:
                return str(real_idx + 1)
            if col == 1:
                return self.tags[real_idx] or "(thiếu neo)"
            if col == 2:
                return self.patterns[real_idx]
            if col == 3:
                return self.values[real_idx]
        elif role == Qt.ToolTipRole:
            parts = []
            if err_msg:
                parts.append(f"LỖI: {err_msg}")
            if warn_list:
                parts.append("CẢNH BÁO:\n- " + "\n- ".join(warn_list))
            if parts:
                return "\n".join(parts)
        elif role == Qt.ForegroundRole:
            if err_msg:
                return QColor("#ef4444")
            if warn_list:
                return QColor("#f59e0b")
            if col == 0:
                return QColor("#7f8c8d")
            if col == 1:
                t = self.tags[real_idx].lower()
                if "<ne>" in t:
                    return QColor("#60a5fa")
                if "<vp>" in t:
                    return QColor("#34d399")
                if "<pn>" in t:
                    return QColor("#f472b6")
                if "<hv>" in t:
                    return QColor("#fbbf24")
                return QColor("#a78bfa")
        elif role == Qt.BackgroundRole:
            if err_msg:
                return QColor(239, 68, 68, 35)
            if warn_list:
                return QColor(245, 158, 11, 28)
        elif role == Qt.TextAlignmentRole:
            if col in (0, 1):
                return int(Qt.AlignCenter)
        return None

    def load_data(
        self,
        tags: List[str],
        patterns: List[str],
        values: List[str],
        raw_lines: List[str],
        entry_raw_indices: List[int],
    ):
        self.beginResetModel()
        self.tags = tags
        self.patterns = patterns
        self.values = values
        self.errors = [validate_vbook_rule(p, v) for p, v in zip(patterns, values)]
        self.warnings = [check_vbook_warnings(p, v) for p, v in zip(patterns, values)]
        self.raw_lines = raw_lines
        self.entry_raw_indices = entry_raw_indices
        self.filtered_indices = list(range(len(patterns)))
        self.modified = False
        self._sort_col = -1
        self.endResetModel()
        self.dataModified.emit()

    def set_filtered_indices(self, indices: List[int]):
        self.beginResetModel()
        self.filtered_indices = indices
        self._apply_current_sort()
        self.endResetModel()

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder):
        self.beginResetModel()
        self._sort_col = column
        self._sort_order = order
        self._apply_current_sort()
        self.endResetModel()

    def _apply_current_sort(self):
        if self._sort_col < 0 or not self.filtered_indices:
            return
        reverse = self._sort_order == Qt.DescendingOrder
        col = self._sort_col
        if col == 0:
            self.filtered_indices.sort(reverse=reverse)
        elif col == 1:
            self.filtered_indices.sort(key=lambda idx: self.tags[idx].lower(), reverse=reverse)
        elif col == 2:
            self.filtered_indices.sort(key=lambda idx: self.patterns[idx].lower(), reverse=reverse)
        elif col == 3:
            self.filtered_indices.sort(key=lambda idx: self.values[idx].lower(), reverse=reverse)

    def get_real_index(self, view_row: int) -> int:
        if 0 <= view_row < len(self.filtered_indices):
            return self.filtered_indices[view_row]
        return -1

    def update_entry(self, real_idx: int, pattern: str, value: str):
        if not (0 <= real_idx < len(self.patterns)):
            return
        pat = pattern.strip()
        val = value.strip()
        self.tags[real_idx] = format_tokens_display(pat)
        self.patterns[real_idx] = pat
        self.values[real_idx] = val
        self.errors[real_idx] = validate_vbook_rule(pat, val)
        self.warnings[real_idx] = check_vbook_warnings(pat, val)

        raw_idx = self.entry_raw_indices[real_idx] if real_idx < len(self.entry_raw_indices) else -1
        if 0 <= raw_idx < len(self.raw_lines):
            self.raw_lines[raw_idx] = f"{pat}={val}"

        self.modified = True
        if real_idx in self.filtered_indices:
            vrow = self.filtered_indices.index(real_idx)
            self.dataChanged.emit(self.index(vrow, 0), self.index(vrow, 3))
        self.dataModified.emit()

    def add_entry(self, pattern: str, value: str) -> int:
        self.beginResetModel()
        pat = pattern.strip()
        val = value.strip()
        new_idx = len(self.patterns)
        self.tags.append(format_tokens_display(pat))
        self.patterns.append(pat)
        self.values.append(val)
        self.errors.append(validate_vbook_rule(pat, val))
        self.warnings.append(check_vbook_warnings(pat, val))
        raw_pos = len(self.raw_lines)
        self.raw_lines.append(f"{pat}={val}")
        self.entry_raw_indices.append(raw_pos)
        self.filtered_indices.append(new_idx)
        self.modified = True
        self.endResetModel()
        self.dataModified.emit()
        return new_idx

    def delete_entries(self, real_indices: List[int]):
        if not real_indices:
            return
        to_del = set(real_indices)
        self.beginResetModel()

        new_tags: List[str] = []
        new_patterns: List[str] = []
        new_values: List[str] = []
        new_errors: List[Optional[str]] = []
        new_warnings: List[List[str]] = []
        new_entry_raw: List[int] = []
        raw_to_drop = {
            self.entry_raw_indices[i]
            for i in to_del
            if 0 <= i < len(self.entry_raw_indices) and self.entry_raw_indices[i] >= 0
        }

        old_to_new: Dict[int, int] = {}
        for i in range(len(self.patterns)):
            if i not in to_del:
                old_to_new[i] = len(new_patterns)
                new_tags.append(self.tags[i])
                new_patterns.append(self.patterns[i])
                new_values.append(self.values[i])
                new_errors.append(self.errors[i])
                new_warnings.append(self.warnings[i])
                new_entry_raw.append(self.entry_raw_indices[i])

        if raw_to_drop and self.raw_lines:
            new_raw_lines: List[str] = []
            raw_remap: Dict[int, int] = {}
            for r_idx, line in enumerate(self.raw_lines):
                if r_idx not in raw_to_drop:
                    raw_remap[r_idx] = len(new_raw_lines)
                    new_raw_lines.append(line)
            self.raw_lines = new_raw_lines
            new_entry_raw = [raw_remap.get(r, -1) for r in new_entry_raw]

        self.tags = new_tags
        self.patterns = new_patterns
        self.values = new_values
        self.errors = new_errors
        self.warnings = new_warnings
        self.entry_raw_indices = new_entry_raw
        self.filtered_indices = [old_to_new[i] for i in self.filtered_indices if i in old_to_new]
        self.modified = True
        self.endResetModel()
        self.dataModified.emit()

    def deduplicate_keep_latest(self) -> int:
        total = len(self.patterns)
        if total <= 1:
            return 0
        last_pos: Dict[str, int] = {}
        for i, pat in enumerate(self.patterns):
            last_pos[pat] = i
        drop_indices = [i for i, pat in enumerate(self.patterns) if last_pos[pat] != i]
        if not drop_indices:
            return 0
        self.delete_entries(drop_indices)
        return len(drop_indices)

    def error_count(self) -> int:
        return sum(1 for e in self.errors if e is not None)

    def warning_count(self) -> int:
        return sum(1 for e, w in zip(self.errors, self.warnings) if e is None and w)


# ==============================================================================
# 4. WORKERS BẤT ĐỒNG BỘ
# ==============================================================================

class WorkerSignals(QObject):
    progress = Signal(int)
    finished = Signal(object)
    error = Signal(str)


class FileLoadWorker(QRunnable):
    def __init__(self, file_path: str):
        super().__init__()
        self.file_path = file_path
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            tags: List[str] = []
            patterns: List[str] = []
            values: List[str] = []
            raw_lines: List[str] = []
            entry_raw_indices: List[int] = []

            file_size = max(1, os.path.getsize(self.file_path))
            read_bytes = 0

            with open(self.file_path, "r", encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    read_bytes += len(line.encode("utf-8", errors="ignore"))
                    clean_raw = line.rstrip("\r\n")
                    raw_idx = len(raw_lines)
                    raw_lines.append(clean_raw)

                    parsed = parse_rule_line(clean_raw)
                    if parsed is not None:
                        tag, pat, val = parsed
                        tags.append(tag)
                        patterns.append(pat)
                        values.append(val)
                        entry_raw_indices.append(raw_idx)

                    if len(raw_lines) % 5000 == 0:
                        self.signals.progress.emit(min(99, int(read_bytes * 100 / file_size)))

            self.signals.progress.emit(100)
            self.signals.finished.emit((tags, patterns, values, raw_lines, entry_raw_indices))
        except Exception as exc:
            self.signals.error.emit(str(exc))


class FileSaveWorker(QRunnable):
    def __init__(
        self,
        file_path: str,
        patterns: List[str],
        values: List[str],
        raw_lines: List[str],
        keep_raw_lines: bool = True,
    ):
        super().__init__()
        self.file_path = file_path
        self.patterns = patterns
        self.values = values
        self.raw_lines = raw_lines
        self.keep_raw_lines = keep_raw_lines
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            tmp_path = self.file_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                if self.keep_raw_lines and self.raw_lines:
                    for line in self.raw_lines:
                        f.write(line + "\n")
                else:
                    for p, v in zip(self.patterns, self.values):
                        f.write(f"{p}={v}\n")
            os.replace(tmp_path, self.file_path)
            self.signals.finished.emit(self.file_path)
        except Exception as exc:
            self.signals.error.emit(str(exc))


class SearchWorker(QRunnable):
    def __init__(
        self,
        tags: List[str],
        patterns: List[str],
        values: List[str],
        errors: List[Optional[str]],
        warnings: List[List[str]],
        query: str,
        scope: str,
        tag_filter: str,
        case_sensitive: bool,
        use_regex: bool,
    ):
        super().__init__()
        self.tags = tags
        self.patterns = patterns
        self.values = values
        self.errors = errors
        self.warnings = warnings
        self.query = query
        self.scope = scope
        self.tag_filter = tag_filter
        self.case_sensitive = case_sensitive
        self.use_regex = use_regex
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            q = self.query.strip()
            tf = self.tag_filter
            total = len(self.patterns)

            if not q and tf == "all":
                self.signals.finished.emit(list(range(total)))
                return

            flags = 0 if self.case_sensitive else re.IGNORECASE
            regex = re.compile(q, flags) if (q and self.use_regex) else None
            q_cmp = q if self.case_sensitive else q.lower()

            matched: List[int] = []
            for i in range(total):
                if tf != "all":
                    if tf == "__error__":
                        if self.errors[i] is None:
                            continue
                    elif tf == "__warning__":
                        if self.errors[i] is not None or not self.warnings[i]:
                            continue
                    else:
                        row_tokens = [x.split(":")[0].lstrip("<").rstrip(">") for x in extract_vbook_tokens(self.patterns[i])]
                        target_tok = tf.lstrip("<").rstrip(">")
                        if target_tok not in row_tokens:
                            continue

                if not q:
                    matched.append(i)
                    continue

                t = self.tags[i]
                p = self.patterns[i]
                v = self.values[i]
                if self.scope == "pattern":
                    hay = p
                elif self.scope == "value":
                    hay = v
                elif self.scope == "tag":
                    hay = t
                else:
                    hay = f"{t} {p} {v}"

                if regex is not None:
                    if regex.search(hay):
                        matched.append(i)
                else:
                    hay_cmp = hay if self.case_sensitive else hay.lower()
                    if q_cmp in hay_cmp:
                        matched.append(i)

            self.signals.finished.emit(matched)
        except Exception as exc:
            self.signals.error.emit(str(exc))


class TranslateSingleWorker(QRunnable):
    def __init__(self, translator: TranslatorService, engines: List[str], text: str):
        super().__init__()
        self.translator = translator
        self.engines = engines
        self.text = text
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        results: Dict[str, Tuple[bool, str]] = {}
        for eng in self.engines:
            try:
                if eng == "google":
                    results[eng] = (True, self.translator.translate_google(self.text))
                elif eng == "bing":
                    results[eng] = (True, self.translator.translate_bing(self.text))
                elif eng == "dichngay_vp":
                    results[eng] = (True, self.translator.translate_dichngay(self.text, tl="vi"))
            except Exception as exc:
                results[eng] = (False, str(exc))
        self.signals.finished.emit(results)


# ==============================================================================
# 5. HỘP THOẠI PHỤ
# ==============================================================================

class AddRuleDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm quy tắc mới")
        self.resize(480, 175)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.pattern_edit = QLineEdit()
        self.pattern_edit.setPlaceholderText("Ví dụ: <ne>先生, 姓<ne>的, <n>章...")
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("Ví dụ: {0} tiên sinh")

        form.addRow("Quy tắc:", self.pattern_edit)
        form.addRow("Nghĩa / Quy tắc dịch:", self.value_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_data(self) -> Tuple[str, str]:
        return self.pattern_edit.text().strip(), self.value_edit.text().strip()


class CopyToRulesExtractDialog(QDialog):
    """Hộp thoại chỉnh sửa quy tắc trước khi copy sang Rules extract."""

    def __init__(self, init_pattern: str, init_value: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Copy sang Rules extract")
        self.resize(520, 210)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.pattern_edit = QLineEdit(init_pattern)
        self.pattern_edit.setPlaceholderText("Ví dụ: <ne>先生, 姓<ne>的, 地狱<location>...")
        self.value_edit = QLineEdit(init_value)
        self.value_edit.setPlaceholderText("Ví dụ: {0} tiên sinh")

        form.addRow("Quy tắc:", self.pattern_edit)
        form.addRow("Nghĩa / Quy tắc dịch:", self.value_edit)
        layout.addLayout(form)

        # Nút chuyển nhanh phân loại cho Rules extract
        quick_row = QHBoxLayout()
        quick_row.addWidget(QLabel("Đổi thẻ nhanh:"))
        for label, tag in (
            ("Name", "<ne>"),
            ("Location", "<location>"),
            ("Skill", "<skill>"),
            ("Item", "<item>"),
            ("Sect", "<sect>"),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _c=False, t=tag: self._replace_tag(t))
            quick_row.addWidget(btn)
        layout.addLayout(quick_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _replace_tag(self, new_tag: str):
        pat = self.pattern_edit.text().strip()
        if ANY_TAG_RE.search(pat):
            pat = ANY_TAG_RE.sub(new_tag, pat, count=1)
        else:
            pat = f"{new_tag}{pat}"
        self.pattern_edit.setText(pat)

    def get_data(self) -> Tuple[str, str]:
        return self.pattern_edit.text().strip(), self.value_edit.text().strip()


class RegexHelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected_pattern: str = ""
        self.setWindowTitle("Hướng dẫn Regex (vBook Rules Editor)")
        self.resize(650, 420)
        layout = QVBoxLayout(self)

        info = QLabel(
            "<b>Các quy tắc Regex thường dùng khi tìm kiếm trong vBook Rules Editor:</b><br>"
            "<i>Nhấp đúp vào dòng bất kỳ hoặc chọn dòng rồi bấm <b>Sử dụng</b> để áp dụng nhanh vào ô tìm kiếm (tự bật <b>Regex</b>).</i>"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self.tbl = QTableWidget(9, 3, self)
        self.tbl.setHorizontalHeaderLabels(["Mẫu Regex", "Ý nghĩa", "Ví dụ"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)

        rows = [
            ("^<ne>", "Bắt đầu bằng <ne>", "<ne>先生"),
            ("<vp>$", "Kết thúc bằng <vp>", "的<vp>"),
            ("<(n|y|L)>", "Tìm rule chứa token số hoặc nhãn chương", "<n>章"),
            ("<[^>]+:[^>]+>", "Tìm token có giới hạn ký tự :min-max / :n", "<ne:1-4>"),
            (r"\{1\}", "Tìm rule có từ 2 cụm trả nghĩa trở lên", "{0} của {1}"),
            (r"^[^\{]+$", "Nghĩa không chứa {0}", "tiên sinh"),
            (r"\(a\|b\)", "Tìm nhóm tùy chọn (a|b)", "第<n>(章|回)"),
            (r"\d+", "Chứa chữ số", "{0}, {1}"),
            (r"\s+", "Chứa khoảng trắng", "họ {0}"),
        ]
        for r, (pat, desc, ex) in enumerate(rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(pat))
            self.tbl.setItem(r, 1, QTableWidgetItem(desc))
            self.tbl.setItem(r, 2, QTableWidgetItem(ex))
        self.tbl.selectRow(0)
        self.tbl.cellDoubleClicked.connect(lambda row, _col: self._use_row(row))
        layout.addWidget(self.tbl)

        btns = QDialogButtonBox()
        self.btn_use = btns.addButton("Sử dụng", QDialogButtonBox.AcceptRole)
        self.btn_close = btns.addButton(QDialogButtonBox.Close)
        self.btn_use.clicked.connect(lambda: self._use_row(self.tbl.currentRow()))
        self.btn_close.clicked.connect(self.reject)
        layout.addWidget(btns)

    def _use_row(self, row: int):
        if row < 0:
            row = self.tbl.currentRow()
        if row >= 0:
            item = self.tbl.item(row, 0)
            if item and item.text():
                self.selected_pattern = item.text()
                self.accept()

class VbookHelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Trợ giúp — Quy định vBook Base Rule")
        self.resize(700, 440)
        layout = QVBoxLayout(self)

        title = QLabel("<b>Quy định Token & Cú pháp Rule QuickTranslate (vBook Base Rule)</b>")
        layout.addWidget(title)

        text_box = QPlainTextEdit()
        text_box.setReadOnly(True)
        text_box.setPlainText(VBOOK_BASE_RULE_HELP)
        layout.addWidget(text_box)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)


class SettingsDialog(QDialog):
    def __init__(self, config: TranslatorConfig, keep_raw_lines: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt vBook Rules Editor")
        self.resize(520, 220)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.cookie_edit = QLineEdit(config.dichngay_cookie)
        self.cookie_edit.setPlaceholderText(
            "Dán Cookie trình duyệt (cf_clearance=...) nếu dichngay.com bị Cloudflare chặn"
        )
        self.keep_raw_chk = QCheckBox("Giữ nguyên dòng comment (# ...) và dòng trống khi lưu file")
        self.keep_raw_chk.setChecked(keep_raw_lines)

        form.addRow("Cookie dichngay.com:", self.cookie_edit)
        form.addRow("", self.keep_raw_chk)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def apply_to(self, config: TranslatorConfig) -> bool:
        config.dichngay_cookie = self.cookie_edit.text().strip()
        return self.keep_raw_chk.isChecked()


class AnchorConflictDialog(QDialog):
    """Hộp thoại cho phép chọn quy tắc giữ lại khi nhiều quy tắc chỉ khác cụm neo."""

    def __init__(self, skeleton: str, candidates: List[Tuple[str, str, str]], parent=None):
        """
        candidates: list of (source_label, pattern, value)
        """
        super().__init__(parent)
        self.setWindowTitle("Chọn quy tắc giữ lại (chỉ khác cụm neo)")
        self.resize(620, 320)
        self.action = "cancel"  # 'pick' | 'keep_all' | 'cancel'
        self.picked_index = len(candidates) - 1  # mặc định chọn bản mới nhất

        layout = QVBoxLayout(self)
        lbl = QLabel(
            f"Phát hiện các quy tắc có phần chữ giống nhau (<code>{html.escape(skeleton)}</code>), "
            "chỉ khác cụm neo.<br>Hãy chọn quy tắc muốn giữ lại:"
        )
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        self.btn_group = QButtonGroup(self)
        for idx, (src_lbl, pat, val) in enumerate(candidates):
            rb = QRadioButton(f"[{src_lbl}]  {pat} = {val}")
            if idx == self.picked_index:
                rb.setChecked(True)
            self.btn_group.addButton(rb, idx)
            layout.addWidget(rb)

        self.chk_apply_all = QCheckBox("Áp dụng tự động cách chọn này cho các cụm khác nhau tiếp theo")
        layout.addWidget(self.chk_apply_all)

        btn_row = QHBoxLayout()
        btn_keep_picked = QPushButton("Giữ quy tắc đã chọn")
        btn_keep_picked.setStyleSheet("font-weight: bold;")
        btn_keep_picked.clicked.connect(self._on_pick)

        btn_keep_all = QPushButton("Giữ tất cả")
        btn_keep_all.clicked.connect(self._on_keep_all)

        btn_cancel = QPushButton("Dừng gộp")
        btn_cancel.clicked.connect(self.reject)

        btn_row.addStretch()
        btn_row.addWidget(btn_keep_picked)
        btn_row.addWidget(btn_keep_all)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

    def _on_pick(self):
        self.picked_index = self.btn_group.checkedId()
        self.action = "pick"
        self.accept()

    def _on_keep_all(self):
        self.action = "keep_all"
        self.accept()


# ==============================================================================
# 6. CỬA SỔ CHÍNH
# ==============================================================================

class SearchLineEdit(QLineEdit):
    """Ô tìm kiếm tự động bôi đen (select all) khi click sau khi tìm kiếm hoàn tất."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._select_on_next_click: bool = False
        self._focused_by_mouse: bool = False

    def mark_search_completed(self):
        if self.text():
            self._select_on_next_click = True

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if event.reason() == Qt.MouseFocusReason and self.text():
            self._focused_by_mouse = True

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if (self._focused_by_mouse or self._select_on_next_click) and not self.hasSelectedText():
            if self.text():
                QTimer.singleShot(0, self.selectAll)
        self._focused_by_mouse = False
        self._select_on_next_click = False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("vBook Rules Editor")
        self.resize(1360, 850)

        self.current_file: Optional[str] = None
        self.current_real_idx: int = -1
        self._font_size: int = 14
        self.keep_raw_lines: bool = True
        self.last_dir: str = ""
        self.rules_extract_target: str = ""

        self._settings_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "vbook_rules_editor_settings.json"
        )
        self.config = TranslatorConfig()
        self._theme: str = "dark"
        self._load_settings()

        self.translator = TranslatorService(self.config)
        self.hanviet = HanVietLookup()
        self.model = VbookRuleTableModel(self)
        self.model.dataModified.connect(self._update_window_title)

        self._load_worker: Optional[FileLoadWorker] = None
        self._save_worker: Optional[FileSaveWorker] = None
        self._search_worker: Optional[SearchWorker] = None
        self._trans_worker: Optional[TranslateSingleWorker] = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self._run_search)

        self._build_ui()
        self._build_menu_and_toolbar()
        self._setup_shortcuts()
        self._apply_font_size(self._font_size, save=False)
        self._apply_theme(self._theme, save=False)
        self._save_settings()
        self._update_window_title()

    # ------------------------------------------------------------------
    # XÂY DỰNG GIAO DIỆN
    # ------------------------------------------------------------------
    def _build_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(8, 6, 8, 6)
        root_layout.setSpacing(6)

        # Thanh tìm kiếm & lọc
        search_bar = QHBoxLayout()
        self.search_input = SearchLineEdit()
        self.search_input.setPlaceholderText("Tìm kiếm quy tắc, nghĩa dịch hoặc cụm neo vBook...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda: self._search_timer.start())

        self.btn_clear_search = QPushButton("Xóa")
        self.btn_clear_search.setToolTip("Xóa nhanh từ tìm kiếm")
        self.btn_clear_search.clicked.connect(self._clear_search)

        self.tag_filter_combo = QComboBox()
        self.tag_filter_combo.addItem("Mọi cụm neo", "all")
        self.tag_filter_combo.addItem("Quy tắc bị lỗi", "__error__")
        self.tag_filter_combo.addItem("Quy tắc có cảnh báo", "__warning__")
        for label, tok, tip in VBOOK_TOKEN_SPECS:
            self.tag_filter_combo.addItem(f"{label} — {tip[:24]}", tok)
        self.tag_filter_combo.currentIndexChanged.connect(self._run_search)

        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Tất cả", "both")
        self.scope_combo.addItem("Quy tắc", "pattern")
        self.scope_combo.addItem("Nghĩa dịch", "value")
        self.scope_combo.addItem("Cụm neo", "tag")
        self.scope_combo.currentIndexChanged.connect(self._run_search)

        self.case_chk = QCheckBox("Phân biệt hoa/thường")
        self.case_chk.stateChanged.connect(self._run_search)

        self.regex_chk = QCheckBox("Regex")
        self.regex_chk.stateChanged.connect(self._run_search)

        self.btn_regex_help = QPushButton("? Regex")
        self.btn_regex_help.setToolTip("Xem bảng hướng dẫn cú pháp Regex")
        self.btn_regex_help.clicked.connect(self._show_regex_help)

        search_bar.addWidget(QLabel("Tìm:"))
        search_bar.addWidget(self.search_input, 3)
        search_bar.addWidget(self.btn_clear_search)
        search_bar.addWidget(self.tag_filter_combo, 1)
        search_bar.addWidget(self.scope_combo, 1)
        search_bar.addWidget(self.case_chk)
        search_bar.addWidget(self.regex_chk)
        search_bar.addWidget(self.btn_regex_help)
        root_layout.addLayout(search_bar)

        # Splitter chính: Trái (Bảng) | Phải (Chi tiết + Dịch)
        splitter = QSplitter(Qt.Horizontal)

        # --- Bảng quy tắc ---
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(2, 260)
        self.table.setColumnHidden(1, True)

        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        splitter.addWidget(self.table)

        # --- Panel phải ---
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(8)

        # 1. Nhóm Chỉnh sửa Rule
        edit_group = QGroupBox("Chỉnh sửa quy tắc đang chọn")
        edit_layout = QVBoxLayout(edit_group)

        self._syncing_limit = False

        edit_layout.addWidget(QLabel("Chuyển / chèn nhanh cụm neo vBook:"))
        tok_grid = QGridLayout()
        tok_grid.setSpacing(4)
        for idx_tok, (label, tok, tip) in enumerate(VBOOK_TOKEN_SPECS):
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, t=tok: self._set_quick_token(t))
            tok_grid.addWidget(btn, idx_tok // 5, idx_tok % 5)
        edit_layout.addLayout(tok_grid)

        limit_row = QHBoxLayout()
        limit_row.setSpacing(4)
        limit_row.addWidget(QLabel("Giới hạn số từ:"))
        self.limit_min_edit = QLineEdit()
        self.limit_min_edit.setPlaceholderText("Nhỏ nhất")
        self.limit_min_edit.setMaximumWidth(68)
        self.limit_min_edit.setValidator(QIntValidator(1, 99, self))
        self.limit_min_edit.textEdited.connect(self._on_limit_edited)
        limit_row.addWidget(self.limit_min_edit)
        limit_row.addWidget(QLabel("-"))
        self.limit_max_edit = QLineEdit()
        self.limit_max_edit.setPlaceholderText("Lớn nhất")
        self.limit_max_edit.setMaximumWidth(68)
        self.limit_max_edit.setValidator(QIntValidator(1, 99, self))
        self.limit_max_edit.textEdited.connect(self._on_limit_edited)
        limit_row.addWidget(self.limit_max_edit)
        btn_apply_limit = QPushButton("Áp dụng")
        btn_apply_limit.setToolTip("Gắn giới hạn số từ (:x-y hoặc :x) vào mọi cụm neo của quy tắc đang chọn")
        btn_apply_limit.clicked.connect(self._apply_limit_to_selected)
        limit_row.addWidget(btn_apply_limit)
        btn_clear_limit = QPushButton("Xóa giới hạn")
        btn_clear_limit.setToolTip("Xóa giới hạn số từ khỏi mọi cụm neo")
        btn_clear_limit.clicked.connect(self._clear_limit_from_selected)
        limit_row.addWidget(btn_clear_limit)
        limit_row.addStretch()
        edit_layout.addLayout(limit_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("Quy tắc:"))
        self.detail_pattern = QLineEdit()
        self.detail_pattern.textChanged.connect(self._on_detail_text_changed)
        key_row.addWidget(self.detail_pattern)
        edit_layout.addLayout(key_row)

        hv_row = QHBoxLayout()
        hv_row.addWidget(QLabel("Phiên âm HV:"))
        self.detail_hanviet = QLineEdit()
        self.detail_hanviet.setReadOnly(True)
        btn_use_hv = QPushButton("{0}+ (HV)")
        btn_use_hv.setToolTip("Điền '{0} <phiên âm Hán Việt>' vào Nghĩa / Quy tắc (VD: {0} đạo sĩ)")
        btn_use_hv.clicked.connect(self._use_hanviet_as_rule)
        btn_hv_end = QPushButton("HV+ {0}")
        btn_hv_end.setToolTip("Điền '<phiên âm Hán Việt> {0}' vào Nghĩa / Quy tắc (VD: đan {0})")
        btn_hv_end.clicked.connect(self._use_hanviet_suffix_rule)
        hv_row.addWidget(self.detail_hanviet)
        hv_row.addWidget(btn_use_hv)
        hv_row.addWidget(btn_hv_end)
        edit_layout.addLayout(hv_row)

        val_row = QHBoxLayout()
        val_row.addWidget(QLabel("Nghĩa / Quy tắc:"))
        self.detail_value = QLineEdit()
        self.detail_value.setPlaceholderText("Ví dụ: {0} tiên sinh")
        self.detail_value.textChanged.connect(self._validate_detail_live)
        btn_ph_start = QPushButton("{0}+")
        btn_ph_start.setMaximumWidth(52)
        btn_ph_start.setToolTip("Đặt {0} ở đầu cụm nghĩa (VD: {0} đạo sĩ)")
        btn_ph_start.clicked.connect(lambda: self._insert_placeholder_pos(at_start=True))
        btn_ph_end = QPushButton("+{0}")
        btn_ph_end.setMaximumWidth(52)
        btn_ph_end.setToolTip("Đặt {0} ở cuối cụm nghĩa (VD: đan {0})")
        btn_ph_end.clicked.connect(lambda: self._insert_placeholder_pos(at_start=False))
        val_row.addWidget(self.detail_value)
        val_row.addWidget(btn_ph_start)
        val_row.addWidget(btn_ph_end)
        edit_layout.addLayout(val_row)

        self.detail_error_label = QLabel("")
        self.detail_error_label.setWordWrap(True)
        self.detail_error_label.setStyleSheet("color: #ef4444; font-weight: bold;")
        self.detail_error_label.setVisible(False)
        edit_layout.addWidget(self.detail_error_label)

        self.btn_apply_row = QPushButton("Cập nhật dòng này (Ctrl+Enter)")
        self.btn_apply_row.setStyleSheet("font-weight: bold; padding: 6px;")
        self.btn_apply_row.clicked.connect(self._apply_detail_to_model)
        edit_layout.addWidget(self.btn_apply_row)

        right_layout.addWidget(edit_group)

        # 2. Nhóm Dịch thuật
        trans_group = QGroupBox("Tra cứu & Dịch từ gốc")
        trans_layout = QVBoxLayout(trans_group)

        trans_top = QHBoxLayout()
        self.btn_translate_all = QPushButton("Dịch tất cả nguồn")
        self.btn_translate_all.clicked.connect(
            lambda: self._translate_current(["google", "bing", "dichngay_vp"])
        )
        trans_top.addWidget(self.btn_translate_all)
        trans_layout.addLayout(trans_top)

        self.trans_widgets: Dict[str, QLineEdit] = {}
        engines_meta = [
            ("google", "Google Translate"),
            ("bing", "Bing Translator"),
            ("dichngay_vp", "dichngay.com (VietPhrase)"),
        ]
        for eng_key, label in engines_meta:
            box = QVBoxLayout()
            box.setSpacing(2)
            top_line = QHBoxLayout()
            lbl = QLabel(f"<b>{label}</b>")
            btn_fetch = QPushButton("Dịch")
            btn_fetch.setMaximumWidth(55)
            btn_fetch.clicked.connect(lambda _, e=eng_key: self._translate_current([e]))

            btn_append = QPushButton("+ {0} + nghĩa")
            btn_append.setToolTip("Đặt quy tắc thành '{0} <kết quả dịch>'")
            btn_append.clicked.connect(
                lambda _, e=eng_key: self._apply_translation(e, with_placeholder=True)
            )

            btn_replace = QPushButton("Thay thế")
            btn_replace.setMaximumWidth(75)
            btn_replace.clicked.connect(
                lambda _, e=eng_key: self._apply_translation(e, with_placeholder=False)
            )

            top_line.addWidget(lbl)
            top_line.addStretch()
            top_line.addWidget(btn_fetch)
            top_line.addWidget(btn_append)
            top_line.addWidget(btn_replace)

            out_edit = QLineEdit()
            out_edit.setReadOnly(True)
            out_edit.setPlaceholderText("Chưa có kết quả...")

            box.addLayout(top_line)
            box.addWidget(out_edit)
            trans_layout.addLayout(box)
            self.trans_widgets[eng_key] = out_edit

        right_layout.addWidget(trans_group)
        right_layout.addStretch()

        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root_layout.addWidget(splitter, 1)

        # Status bar
        self.status_label = QLabel("Sẵn sàng. Hãy mở file rule vBook (.txt / .md).")
        self.count_label = QLabel("Hiển thị: 0 / 0")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(180)
        self.progress_bar.setVisible(False)

        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.statusBar().addPermanentWidget(self.count_label)

    def _build_menu_and_toolbar(self):
        tb = QToolBar("Công cụ chính", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        act_open = QAction("Mở file (.txt/.md)", self)
        act_open.setShortcut(QKeySequence.Open)
        act_open.triggered.connect(self.open_file_dialog)

        act_save = QAction("Lưu", self)
        act_save.setShortcut(QKeySequence.Save)
        act_save.triggered.connect(self.save_file)

        act_save_as = QAction("Lưu thành", self)
        act_save_as.setShortcut(QKeySequence.SaveAs)
        act_save_as.triggered.connect(self.save_file_as)

        act_add = QAction("+ Thêm rule", self)
        act_add.setShortcut(QKeySequence("Ctrl+N"))
        act_add.triggered.connect(self.add_new_rule)

        act_del = QAction("Xóa rule chọn", self)
        act_del.setShortcut(QKeySequence.Delete)
        act_del.triggered.connect(self.delete_selected_rules)

        act_dedup = QAction("Gộp trùng (giữ mới nhất)", self)
        act_dedup.setToolTip("Gộp các quy tắc trùng nhau, chỉ giữ lại quy tắc mới nhất ở dưới của file")
        act_dedup.triggered.connect(self.merge_duplicate_rules_action)

        act_copy_extract = QAction("Copy sang Rules extract", self)
        act_copy_extract.setToolTip("Mở khung chỉnh sửa Quy tắc & Nghĩa trước khi copy sang file Rules extract")
        act_copy_extract.triggered.connect(self.copy_to_rules_extract_action)

        act_help = QAction("? Trợ giúp", self)
        act_help.setToolTip("Xem quy định token trong file vBook base rule")
        act_help.triggered.connect(self._show_vbook_help)

        act_settings = QAction("Cài đặt", self)
        act_settings.triggered.connect(self.open_settings)

        act_merge_file = QAction("Gộp file", self)
        act_merge_file.setToolTip("Thêm quy tắc từ file .txt/.md khác vào file đang mở và tự động gộp nghĩa các quy tắc trùng")
        act_merge_file.triggered.connect(self.merge_file_dialog)

        for act in (act_open, act_merge_file, act_save, act_save_as):
            tb.addAction(act)
        tb.addSeparator()
        for act in (act_add, act_del, act_dedup):
            tb.addAction(act)
        tb.addSeparator()
        tb.addAction(act_copy_extract)
        tb.addAction(act_help)
        tb.addSeparator()
        tb.addAction(act_settings)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        act_font_dec = QAction("A-", self)
        act_font_dec.setToolTip("Giảm cỡ chữ (Ctrl+-)")
        act_font_dec.setShortcut(QKeySequence("Ctrl+-"))
        act_font_dec.triggered.connect(lambda: self._change_font_size(-1))

        self.font_size_label = QLabel(f" {self._font_size}px ")

        act_font_inc = QAction("A+", self)
        act_font_inc.setToolTip("Tăng cỡ chữ (Ctrl++)")
        act_font_inc.setShortcut(QKeySequence("Ctrl++"))
        act_font_inc.triggered.connect(lambda: self._change_font_size(1))

        tb.addAction(act_font_dec)
        tb.addWidget(self.font_size_label)
        tb.addAction(act_font_inc)
        tb.addSeparator()

        self.act_toggle_theme = QAction("☀️ Sáng", self)
        self.act_toggle_theme.setToolTip("Chuyển đổi chế độ Sáng / Tối")
        self.act_toggle_theme.triggered.connect(self._toggle_theme)
        tb.addAction(self.act_toggle_theme)

    def _setup_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search_input.setFocus)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._apply_detail_to_model)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._apply_detail_to_model)
        QShortcut(
            QKeySequence(Qt.Key_Home),
            self.table,
            activated=self._jump_to_first_row,
            context=Qt.WidgetWithChildrenShortcut,
        )
        QShortcut(
            QKeySequence(Qt.Key_End),
            self.table,
            activated=self._jump_to_last_row,
            context=Qt.WidgetWithChildrenShortcut,
        )

    def _jump_to_first_row(self):
        if self.model.rowCount() > 0:
            self.table.selectRow(0)
            self.table.scrollToTop()

    def _jump_to_last_row(self):
        cnt = self.model.rowCount()
        if cnt > 0:
            self.table.selectRow(cnt - 1)
            self.table.scrollToBottom()

    # ------------------------------------------------------------------
    # CỠ CHỮ & GIAO DIỆN SÁNG / TỐI & LƯU SETTINGS
    # ------------------------------------------------------------------
    def _change_font_size(self, delta: int):
        self._apply_font_size(self._font_size + delta, save=True)

    def _apply_font_size(self, px_size: int, save: bool = True):
        self._font_size = max(10, min(28, int(px_size)))
        f = QFont("Segoe UI")
        f.setPixelSize(self._font_size)
        app_inst = QApplication.instance()
        if app_inst:
            app_inst.setFont(f)
        self.table.setFont(f)
        self.table.verticalHeader().setDefaultSectionSize(max(24, self._font_size * 2 + 4))
        for w in (
            self.search_input,
            self.detail_pattern,
            self.detail_hanviet,
            self.detail_value,
            *self.trans_widgets.values(),
        ):
            w.setFont(f)
        self.font_size_label.setText(f" {self._font_size}px ")
        if save:
            self._save_settings()

    def _load_settings(self):
        try:
            if os.path.isfile(self._settings_path):
                with open(self._settings_path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                if content:
                    data = json.loads(content)
                    if isinstance(data, dict):
                        if data.get("theme") in ("light", "dark"):
                            self._theme = data["theme"]
                        if isinstance(data.get("font_size"), int):
                            self._font_size = max(10, min(28, data["font_size"]))
                        if isinstance(data.get("keep_raw_lines"), bool):
                            self.keep_raw_lines = data["keep_raw_lines"]
                        if isinstance(data.get("dichngay_cookie"), str):
                            self.config.dichngay_cookie = data["dichngay_cookie"]
                        if isinstance(data.get("last_dir"), str):
                            self.last_dir = data["last_dir"]
                        if isinstance(data.get("rules_extract_target"), str):
                            self.rules_extract_target = data["rules_extract_target"]
                        w = data.get("window_width")
                        h = data.get("window_height")
                        if isinstance(w, int) and isinstance(h, int) and w >= 600 and h >= 400:
                            self.resize(w, h)
        except Exception:
            pass

    def _save_settings(self):
        try:
            data = {
                "theme": self._theme,
                "font_size": self._font_size,
                "keep_raw_lines": self.keep_raw_lines,
                "dichngay_cookie": self.config.dichngay_cookie,
                "last_dir": self.last_dir,
                "rules_extract_target": self.rules_extract_target,
                "window_width": self.width(),
                "window_height": self.height(),
            }
            tmp_path = self._settings_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self._settings_path)
        except Exception:
            pass

    def _toggle_theme(self):
        next_theme = "light" if self._theme == "dark" else "dark"
        self._apply_theme(next_theme, save=True)

    def _apply_theme(self, theme: str, save: bool = True):
        self._theme = theme if theme in ("light", "dark") else "dark"
        app_inst = QApplication.instance()
        palette = QPalette()

        if self._theme == "dark":
            palette.setColor(QPalette.Window, QColor("#1e2127"))
            palette.setColor(QPalette.WindowText, QColor("#e2e8f0"))
            palette.setColor(QPalette.Base, QColor("#14171c"))
            palette.setColor(QPalette.AlternateBase, QColor("#1b1f26"))
            palette.setColor(QPalette.ToolTipBase, QColor("#262b33"))
            palette.setColor(QPalette.ToolTipText, QColor("#e2e8f0"))
            palette.setColor(QPalette.Text, QColor("#e2e8f0"))
            palette.setColor(QPalette.Button, QColor("#2a2f3a"))
            palette.setColor(QPalette.ButtonText, QColor("#e2e8f0"))
            palette.setColor(QPalette.BrightText, QColor("#ffffff"))
            palette.setColor(QPalette.Link, QColor("#60a5fa"))
            palette.setColor(QPalette.Highlight, QColor("#2563eb"))
            palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
            palette.setColor(QPalette.PlaceholderText, QColor("#64748b"))

            qss = """
                QToolBar { background: #181b20; border-bottom: 1px solid #2d333f; spacing: 4px; padding: 2px; }
                QGroupBox { border: 1px solid #2d333f; border-radius: 5px; margin-top: 8px; padding-top: 6px; font-weight: bold; }
                QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #cbd5e1; }
                QLineEdit, QComboBox, QPlainTextEdit { background: #14171c; border: 1px solid #334155; border-radius: 4px; padding: 3px 6px; }
                QLineEdit:focus, QComboBox:focus { border: 1px solid #3b82f6; }
                QPushButton { background: #2a2f3a; border: 1px solid #3b4252; border-radius: 4px; padding: 4px 8px; }
                QPushButton:hover { background: #353c4a; }
                QPushButton:pressed { background: #1f242d; }
                QTableView { gridline-color: #262b36; selection-background-color: #2563eb; selection-color: #ffffff; }
                QHeaderView::section { background: #232832; color: #e2e8f0; border: 1px solid #2d333f; padding: 4px; font-weight: bold; }
                QMenu { background: #1e2127; border: 1px solid #334155; }
                QMenu::item:selected { background: #2563eb; color: #ffffff; }
            """
            self.detail_hanviet.setStyleSheet("color: #60a5fa;")
            self.font_size_label.setStyleSheet("color: #94a3b8;")
            if hasattr(self, "act_toggle_theme"):
                self.act_toggle_theme.setText("☀️ Sáng")
                self.act_toggle_theme.setToolTip("Đang ở chế độ Tối — bấm để chuyển sang chế độ Sáng")
        else:
            palette.setColor(QPalette.Window, QColor("#f3f4f6"))
            palette.setColor(QPalette.WindowText, QColor("#1e293b"))
            palette.setColor(QPalette.Base, QColor("#ffffff"))
            palette.setColor(QPalette.AlternateBase, QColor("#f8fafc"))
            palette.setColor(QPalette.ToolTipBase, QColor("#ffffff"))
            palette.setColor(QPalette.ToolTipText, QColor("#1e293b"))
            palette.setColor(QPalette.Text, QColor("#1e293b"))
            palette.setColor(QPalette.Button, QColor("#e2e8f0"))
            palette.setColor(QPalette.ButtonText, QColor("#1e293b"))
            palette.setColor(QPalette.BrightText, QColor("#0f172a"))
            palette.setColor(QPalette.Link, QColor("#2563eb"))
            palette.setColor(QPalette.Highlight, QColor("#2563eb"))
            palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
            palette.setColor(QPalette.PlaceholderText, QColor("#94a3b8"))

            qss = """
                QToolBar { background: #e5e7eb; border-bottom: 1px solid #cbd5e1; spacing: 4px; padding: 2px; }
                QGroupBox { border: 1px solid #cbd5e1; border-radius: 5px; margin-top: 8px; padding-top: 6px; font-weight: bold; }
                QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #334155; }
                QLineEdit, QComboBox, QPlainTextEdit { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 3px 6px; }
                QLineEdit:focus, QComboBox:focus { border: 1px solid #2563eb; }
                QPushButton { background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; padding: 4px 8px; }
                QPushButton:hover { background: #cbd5e1; }
                QPushButton:pressed { background: #94a3b8; }
                QTableView { gridline-color: #e2e8f0; selection-background-color: #2563eb; selection-color: #ffffff; }
                QHeaderView::section { background: #e2e8f0; color: #1e293b; border: 1px solid #cbd5e1; padding: 4px; font-weight: bold; }
                QMenu { background: #ffffff; border: 1px solid #cbd5e1; }
                QMenu::item:selected { background: #2563eb; color: #ffffff; }
            """
            self.detail_hanviet.setStyleSheet("color: #1d4ed8;")
            self.font_size_label.setStyleSheet("color: #475569;")
            if hasattr(self, "act_toggle_theme"):
                self.act_toggle_theme.setText("🌙 Tối")
                self.act_toggle_theme.setToolTip("Đang ở chế độ Sáng — bấm để chuyển sang chế độ Tối")

        if app_inst:
            app_inst.setPalette(palette)
            app_inst.setStyleSheet(qss)
        if save:
            self._save_settings()

    # ------------------------------------------------------------------
    # MỞ / LƯU FILE
    # ------------------------------------------------------------------
    def _update_window_title(self):
        name = os.path.basename(self.current_file) if self.current_file else "Chưa mở file"
        star = " *" if self.model.modified else ""
        self.setWindowTitle(f"{name}{star} - vBook Rules Editor")
        err_cnt = self.model.error_count()
        err_txt = f" | Lỗi: {err_cnt:,}" if err_cnt else ""
        self.count_label.setText(
            f"Hiển thị {self.model.rowCount():,} / {len(self.model.patterns):,} quy tắc{err_txt}"
        )

    def _confirm_discard_changes(self) -> bool:
        if not self.model.modified:
            return True
        ans = QMessageBox.question(
            self,
            "Chưa lưu thay đổi",
            "Bạn có thay đổi chưa lưu. Lưu trước khi tiếp tục?",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
        )
        if ans == QMessageBox.Yes:
            self.save_file()
            return not self.model.modified
        return ans == QMessageBox.No

    def open_file_dialog(self):
        if not self._confirm_discard_changes():
            return
        start_dir = (
            self.last_dir
            if (self.last_dir and os.path.isdir(self.last_dir))
            else find_worddata_dir(self.current_file)
        )
        if not os.path.isdir(start_dir):
            start_dir = os.path.dirname(os.path.abspath(__file__))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Mở file rule vBook",
            start_dir,
            "Rule Files (*.txt *.md);;All Files (*.*)",
        )
        if path:
            self.load_file(path)

    def merge_file_dialog(self):
        start_dir = (
            self.last_dir
            if (self.last_dir and os.path.isdir(self.last_dir))
            else find_worddata_dir(self.current_file)
        )
        if not os.path.isdir(start_dir):
            start_dir = os.path.dirname(os.path.abspath(__file__))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file rule vBook để gộp vào file hiện tại",
            start_dir,
            "Rule Files (*.txt *.md);;All Files (*.*)",
        )
        if not path:
            return
        try:
            pat_to_idx: Dict[str, int] = {p: i for i, p in enumerate(self.model.patterns)}
            skel_to_indices: Dict[str, List[int]] = {}
            for i, p in enumerate(self.model.patterns):
                sk = rule_skeleton(p)
                if sk:
                    skel_to_indices.setdefault(sk, []).append(i)

            added = 0
            merged = 0
            replaced_anchor = 0
            skipped_anchor = 0
            batch_policy = None  # None | 'keep_old' | 'keep_new' | 'keep_all'
            stop_merge = False
            drop_indices_after: List[int] = []

            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                for line_no, raw in enumerate(f, 1):
                    if stop_merge:
                        break
                    parsed = parse_rule_line(raw)
                    if parsed is None:
                        continue
                    _tag, pat, val = parsed
                    if pat in pat_to_idx:
                        idx = pat_to_idx[pat]
                        old_val = self.model.values[idx]
                        old_parts = [x.strip() for x in re.split(r"[¦/|]", old_val) if x.strip()]
                        new_parts = [x.strip() for x in re.split(r"[¦/|]", val) if x.strip()]
                        combined = list(old_parts)
                        seen = set(old_parts)
                        changed = False
                        for p in new_parts:
                            if p not in seen:
                                seen.add(p)
                                combined.append(p)
                                changed = True
                        if changed:
                            self.model.update_entry(idx, pat, "¦".join(combined))
                            merged += 1
                        continue

                    sk = rule_skeleton(pat)
                    conflict_indices = [
                        i for i in skel_to_indices.get(sk, [])
                        if i not in drop_indices_after and self.model.patterns[i] != pat
                    ] if sk else []

                    if conflict_indices:
                        candidates: List[Tuple[str, str, str]] = [
                            (f"Đang mở - dòng #{i + 1}", self.model.patterns[i], self.model.values[i])
                            for i in conflict_indices
                        ]
                        candidates.append((f"File gộp - dòng #{line_no}", pat, val))

                        if batch_policy == "keep_old":
                            action, picked_idx = "pick", 0
                        elif batch_policy == "keep_new":
                            action, picked_idx = "pick", len(candidates) - 1
                        elif batch_policy == "keep_all":
                            action, picked_idx = "keep_all", -1
                        else:
                            dlg = AnchorConflictDialog(sk, candidates, self)
                            if dlg.exec() != QDialog.Accepted or dlg.action == "cancel":
                                stop_merge = True
                                break
                            action = dlg.action
                            picked_idx = dlg.picked_index
                            if dlg.chk_apply_all.isChecked():
                                if action == "keep_all":
                                    batch_policy = "keep_all"
                                elif picked_idx == len(candidates) - 1:
                                    batch_policy = "keep_new"
                                else:
                                    batch_policy = "keep_old"

                        if action == "keep_all":
                            new_idx = self.model.add_entry(pat, val)
                            pat_to_idx[pat] = new_idx
                            skel_to_indices.setdefault(sk, []).append(new_idx)
                            added += 1
                        elif picked_idx == len(candidates) - 1:
                            # Chọn quy tắc từ file gộp -> ghi đè lên bản đầu tiên, bỏ các bản khác
                            keep_i = conflict_indices[0]
                            old_pat = self.model.patterns[keep_i]
                            pat_to_idx.pop(old_pat, None)
                            self.model.update_entry(keep_i, pat, val)
                            pat_to_idx[pat] = keep_i
                            for extra_i in conflict_indices[1:]:
                                pat_to_idx.pop(self.model.patterns[extra_i], None)
                                drop_indices_after.append(extra_i)
                            replaced_anchor += 1
                        else:
                            # Giữ 1 quy tắc đang mở
                            keep_i = conflict_indices[picked_idx]
                            for extra_i in conflict_indices:
                                if extra_i != keep_i:
                                    pat_to_idx.pop(self.model.patterns[extra_i], None)
                                    drop_indices_after.append(extra_i)
                            skipped_anchor += 1
                    else:
                        new_idx = self.model.add_entry(pat, val)
                        pat_to_idx[pat] = new_idx
                        if sk:
                            skel_to_indices.setdefault(sk, []).append(new_idx)
                        added += 1

            if drop_indices_after:
                self.model.delete_entries(drop_indices_after)

            self._update_window_title()
            self._run_search()
            self.status_label.setText(
                f"Đã gộp file: +{added:,} mới, gộp nghĩa {merged:,}, thay cụm neo {replaced_anchor:,}."
            )
            QMessageBox.information(
                self,
                "Hoàn tất gộp file",
                f"Đã gộp từ file:\n{os.path.basename(path)}\n\n"
                f"• Thêm mới: {added:,} quy tắc\n"
                f"• Gộp nghĩa quy tắc trùng: {merged:,} quy tắc\n"
                f"• Chọn dùng quy tắc neo mới: {replaced_anchor:,} cụm\n"
                f"• Giữ quy tắc neo cũ: {skipped_anchor:,} cụm",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Lỗi gộp file", str(exc))

    def load_file(self, path: str):
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Đang nạp {os.path.basename(path)}...")

        worker = FileLoadWorker(path)
        worker.signals.progress.connect(self.progress_bar.setValue)
        worker.signals.finished.connect(lambda res, p=path: self._on_file_loaded(p, res))
        worker.signals.error.connect(self._on_file_error)
        self._load_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_file_loaded(self, path: str, res):
        tags, patterns, values, raw_lines, entry_raw_indices = res
        self.current_file = path
        self.last_dir = os.path.dirname(os.path.abspath(path))
        self._save_settings()
        self.current_real_idx = -1
        self.model.load_data(tags, patterns, values, raw_lines, entry_raw_indices)
        self.progress_bar.setVisible(False)
        self._clear_detail_panel()
        self._update_window_title()
        err_cnt = self.model.error_count()
        warn_cnt = self.model.warning_count()
        notes = []
        if err_cnt:
            notes.append(f"{err_cnt:,} dòng lỗi")
        if warn_cnt:
            notes.append(f"{warn_cnt:,} cảnh báo")
        self.status_label.setText(
            f"Đã nạp {len(patterns):,} quy tắc từ {os.path.basename(path)}"
            + (f" (phát hiện {', '.join(notes)})." if notes else ".")
        )

    def _on_file_error(self, err: str):
        self.progress_bar.setVisible(False)
        QMessageBox.critical(self, "Lỗi đọc/ghi file", err)
        self.status_label.setText("Lỗi thao tác file.")

    def save_file(self):
        if not self.current_file:
            self.save_file_as()
            return
        self._start_save(self.current_file)

    def save_file_as(self):
        start_dir = (
            os.path.dirname(self.current_file)
            if self.current_file
            else find_worddata_dir()
        )
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu file rule vBook",
            start_dir,
            "Text Files (*.txt);;Markdown Files (*.md);;All Files (*.*)",
        )
        if path:
            self.current_file = path
            self._start_save(path)

    def _start_save(self, path: str):
        self.status_label.setText(f"Đang lưu {os.path.basename(path)}...")
        worker = FileSaveWorker(
            path,
            list(self.model.patterns),
            list(self.model.values),
            list(self.model.raw_lines),
            self.keep_raw_lines,
        )
        worker.signals.finished.connect(self._on_file_saved)
        worker.signals.error.connect(self._on_file_error)
        self._save_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_file_saved(self, path: str):
        self.model.modified = False
        self._update_window_title()
        self.status_label.setText(f"Đã lưu thành công: {path}")

    # ------------------------------------------------------------------
    # TÌM KIẾM & LỌC
    # ------------------------------------------------------------------
    def _clear_search(self):
        self.search_input.clear()
        self._run_search()

    def _run_search(self):
        if not self.model.patterns:
            return
        worker = SearchWorker(
            self.model.tags,
            self.model.patterns,
            self.model.values,
            self.model.errors,
            self.model.warnings,
            self.search_input.text(),
            self.scope_combo.currentData(),
            self.tag_filter_combo.currentData(),
            self.case_chk.isChecked(),
            self.regex_chk.isChecked(),
        )
        worker.signals.finished.connect(self._on_search_finished)
        worker.signals.error.connect(
            lambda err: self.status_label.setText(f"Lỗi Regex: {err}")
        )
        self._search_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_search_finished(self, indices: List[int]):
        self.search_input.mark_search_completed()
        self.model.set_filtered_indices(indices)
        self._update_window_title()
        self.status_label.setText(f"Tìm thấy {len(indices):,} quy tắc.")

    # ------------------------------------------------------------------
    # CHỈNH SỬA, THÊM, XÓA, GỘP TRÙNG, COPY SANG RULES EXTRACT
    # ------------------------------------------------------------------
    def _get_selected_real_indices(self) -> List[int]:
        rows = self.table.selectionModel().selectedRows()
        return [
            self.model.get_real_index(idx.row())
            for idx in rows
            if self.model.get_real_index(idx.row()) >= 0
        ]

    def _show_table_context_menu(self, pos):
        menu = QMenu(self)
        act_add = menu.addAction("+ Thêm rule")
        act_del = menu.addAction("Xóa rule chọn")
        menu.addSeparator()

        tok_menu = menu.addMenu("Đổi cụm neo nhanh")
        tok_actions: Dict[QAction, str] = {}
        for label, tok, _tip in VBOOK_TOKEN_SPECS:
            a = tok_menu.addAction(label)
            tok_actions[a] = tok

        menu.addSeparator()
        act_dedup = menu.addAction("Gộp trùng (giữ mới nhất)")
        act_copy_extract = menu.addAction("Copy sang Rules extract")

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_add:
            self.add_new_rule()
        elif chosen == act_del:
            self.delete_selected_rules()
        elif chosen == act_dedup:
            self.merge_duplicate_rules_action()
        elif chosen == act_copy_extract:
            self.copy_to_rules_extract_action()
        elif chosen in tok_actions:
            new_tok = tok_actions[chosen]
            selected = self._get_selected_real_indices()
            for ridx in selected:
                new_pat = replace_or_insert_token(self.model.patterns[ridx], new_tok)
                self.model.update_entry(ridx, new_pat, self.model.values[ridx])
            if self.current_real_idx in selected:
                self.detail_pattern.setText(self.model.patterns[self.current_real_idx])
                self._validate_detail_live()

    def _on_selection_changed(self):
        for widget in self.trans_widgets.values():
            widget.clear()

        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        real_idx = self.model.get_real_index(rows[0].row())
        if real_idx < 0:
            return
        self.current_real_idx = real_idx
        self.detail_pattern.setText(self.model.patterns[real_idx])
        self.detail_value.setText(self.model.values[real_idx])
        self._sync_limit_inputs_from_pattern(self.model.patterns[real_idx])
        self._update_hanviet_preview()
        self._validate_detail_live()

    def _clear_detail_panel(self):
        self.detail_pattern.clear()
        self.detail_hanviet.clear()
        self.detail_value.clear()
        self._syncing_limit = True
        self.limit_min_edit.clear()
        self.limit_max_edit.clear()
        self._syncing_limit = False
        self.detail_error_label.setVisible(False)
        for widget in self.trans_widgets.values():
            widget.clear()

    def _sync_limit_inputs_from_pattern(self, pat: str):
        if self._syncing_limit:
            return
        self._syncing_limit = True
        mn, mx = extract_token_length_limit(pat)
        self.limit_min_edit.setText(mn)
        self.limit_max_edit.setText(mx)
        self._syncing_limit = False

    def _on_limit_edited(self):
        if self._syncing_limit:
            return
        pat = self.detail_pattern.text().strip()
        if not pat:
            return
        new_pat = apply_token_length_limit(pat, self.limit_min_edit.text(), self.limit_max_edit.text())
        if new_pat != pat:
            self._syncing_limit = True
            self.detail_pattern.setText(new_pat)
            self._syncing_limit = False

    def _apply_limit_to_selected(self):
        min_s = self.limit_min_edit.text().strip()
        max_s = self.limit_max_edit.text().strip()
        selected = self._get_selected_real_indices()
        if len(selected) > 1:
            for ridx in selected:
                new_pat = apply_token_length_limit(self.model.patterns[ridx], min_s, max_s)
                self.model.update_entry(ridx, new_pat, self.model.values[ridx])
            if self.current_real_idx in selected:
                self._syncing_limit = True
                self.detail_pattern.setText(self.model.patterns[self.current_real_idx])
                self._syncing_limit = False
                self._validate_detail_live()
            self.status_label.setText(f"Đã cập nhật giới hạn số từ cho {len(selected)} quy tắc.")
        elif self.current_real_idx >= 0:
            pat = self.detail_pattern.text().strip()
            val = self.detail_value.text().strip()
            if pat:
                new_pat = apply_token_length_limit(pat, min_s, max_s)
                self._syncing_limit = True
                self.detail_pattern.setText(new_pat)
                self._syncing_limit = False
                self.model.update_entry(self.current_real_idx, new_pat, val)
                self._validate_detail_live()
                self.status_label.setText(f"Đã cập nhật giới hạn số từ dòng #{self.current_real_idx + 1}.")

    def _clear_limit_from_selected(self):
        self._syncing_limit = True
        self.limit_min_edit.clear()
        self.limit_max_edit.clear()
        self._syncing_limit = False
        self._apply_limit_to_selected()

    def _on_detail_text_changed(self):
        self._sync_limit_inputs_from_pattern(self.detail_pattern.text().strip())
        self._update_hanviet_preview()
        self._validate_detail_live()

    def _validate_detail_live(self):
        pat = self.detail_pattern.text().strip()
        val = self.detail_value.text().strip()
        if not pat and not val:
            self.detail_error_label.setVisible(False)
            return
        err = validate_vbook_rule(pat, val)
        warns = check_vbook_warnings(pat, val)
        if err:
            msg = f"⚠ Lỗi quy tắc: {err}"
            if warns:
                msg += "\n⚡ Cảnh báo: " + "; ".join(warns)
            self.detail_error_label.setStyleSheet("color: #ef4444; font-weight: bold;")
            self.detail_error_label.setText(msg)
            self.detail_error_label.setVisible(True)
        elif warns:
            self.detail_error_label.setStyleSheet("color: #f59e0b; font-weight: bold;")
            self.detail_error_label.setText("⚡ Cảnh báo: " + "; ".join(warns))
            self.detail_error_label.setVisible(True)
        else:
            self.detail_error_label.setVisible(False)

    def _show_regex_help(self):
        dlg = RegexHelpDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.selected_pattern:
            self.regex_chk.setChecked(True)
            self.search_input.setText(dlg.selected_pattern)
            self.search_input.setFocus()
            self._run_search()

    def _show_vbook_help(self):
        VbookHelpDialog(self).exec()

    def _update_hanviet_preview(self):
        pat = self.detail_pattern.text().strip()
        self.detail_hanviet.setText(self.hanviet.convert(pat) if pat else "")

    def _set_quick_token(self, tok: str):
        selected = self._get_selected_real_indices()
        if len(selected) > 1:
            for ridx in selected:
                new_pat = replace_or_insert_token(self.model.patterns[ridx], tok)
                self.model.update_entry(ridx, new_pat, self.model.values[ridx])
            self.status_label.setText(f"Đã đổi cụm neo {len(selected)} quy tắc sang '{tok}'.")
        elif self.current_real_idx >= 0:
            pat = self.detail_pattern.text().strip()
            val = self.detail_value.text().strip()
            if pat:
                new_pat = replace_or_insert_token(pat, tok)
                self.detail_pattern.setText(new_pat)
                self.model.update_entry(self.current_real_idx, new_pat, val)
                self._validate_detail_live()
                self.status_label.setText(
                    f"Đã cập nhật cụm neo dòng #{self.current_real_idx + 1} sang '{tok}'."
                )

    def _use_hanviet_as_rule(self):
        hv = self.detail_hanviet.text().strip()
        if not hv:
            return
        tags = ANY_TAG_RE.findall(hv)
        if len(tags) >= 2:
            idx = 0
            def _sub_tok(_m):
                nonlocal idx
                res = f"{{{idx}}}"
                idx += 1
                return res
            self.detail_value.setText(re.sub(r"\s+", " ", ANY_TAG_RE.sub(_sub_tok, hv)).strip())
        else:
            clean_hv = re.sub(r"\s+", " ", ANY_TAG_RE.sub("", hv)).strip()
            self.detail_value.setText(f"{{0}} {clean_hv}".strip())

    def _use_hanviet_suffix_rule(self):
        hv = self.detail_hanviet.text().strip()
        if not hv:
            return
        clean_hv = re.sub(r"\s+", " ", ANY_TAG_RE.sub("", hv)).strip()
        self.detail_value.setText(f"{clean_hv} {{0}}".strip())

    def _insert_placeholder_pos(self, at_start: bool = True):
        cur = self.detail_value.text().strip()
        if not cur:
            hv = self.detail_hanviet.text().strip()
            cur = re.sub(r"\s+", " ", ANY_TAG_RE.sub("", hv)).strip()
        else:
            cur = re.sub(r"\s+", " ", CAPTURE_REF_RE.sub("", cur)).strip()
        if not cur:
            self.detail_value.setText("{0}")
        elif at_start:
            self.detail_value.setText(f"{{0}} {cur}")
        else:
            self.detail_value.setText(f"{cur} {{0}}")

    def _insert_placeholder(self):
        self._insert_placeholder_pos(at_start=True)

    def _apply_detail_to_model(self):
        if self.current_real_idx < 0:
            return
        pat = self.detail_pattern.text().strip()
        if not pat:
            QMessageBox.warning(self, "Lỗi", "Quy tắc không được để trống.")
            return
        val = self.detail_value.text().strip()
        err = validate_vbook_rule(pat, val)
        if err:
            ans = QMessageBox.warning(
                self,
                "Quy tắc không hợp lệ",
                f"Phát hiện lỗi: {err}\n\nBạn vẫn muốn cập nhật dòng này chứ?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self.model.update_entry(self.current_real_idx, pat, val)
        self._update_window_title()
        self.status_label.setText(f"Đã cập nhật quy tắc #{self.current_real_idx + 1}.")

    def add_new_rule(self):
        dlg = AddRuleDialog(self)
        if dlg.exec() == QDialog.Accepted:
            pat, val = dlg.get_data()
            if not pat:
                QMessageBox.warning(self, "Thiếu dữ liệu", "Quy tắc không được để trống.")
                return
            err = validate_vbook_rule(pat, val)
            if err:
                ans = QMessageBox.warning(
                    self,
                    "Quy tắc có lỗi",
                    f"Phát hiện lỗi: {err}\n\nBạn vẫn muốn thêm quy tắc này chứ?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if ans != QMessageBox.Yes:
                    return
            self.model.add_entry(pat, val)
            self._update_window_title()
            last_row = self.model.rowCount() - 1
            if last_row >= 0:
                self.table.selectRow(last_row)
                self.table.scrollToBottom()
            self.status_label.setText(f"Đã thêm quy tắc mới: {pat}={val}")

    def delete_selected_rules(self):
        selected = self._get_selected_real_indices()
        if not selected:
            return
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa",
            f"Bạn chắc chắn muốn xóa {len(selected)} quy tắc đang chọn?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self.model.delete_entries(selected)
            self.current_real_idx = -1
            self._clear_detail_panel()
            self._update_window_title()
            self.status_label.setText(f"Đã xóa {len(selected)} quy tắc.")

    def merge_duplicate_rules_action(self):
        if not self.model.patterns:
            QMessageBox.information(self, "Thông báo", "Chưa có dữ liệu quy tắc để gộp.")
            return
        ans = QMessageBox.question(
            self,
            "Gộp quy tắc trùng nhau",
            "Chức năng này sẽ kiểm tra các quy tắc trùng nhau.\n"
            "Với mỗi quy tắc trùng, hệ thống CHỈ GIỮ LẠI quy tắc mới nhất (ở dưới cùng của file) "
            "và xóa các bản cũ phía trên.\n\nTiếp tục?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        removed = self.model.deduplicate_keep_latest()

        # Kiểm tra các nhóm quy tắc chỉ khác cụm neo (cùng skeleton)
        skel_groups: Dict[str, List[int]] = {}
        for i, pat in enumerate(self.model.patterns):
            sk = rule_skeleton(pat)
            if sk:
                skel_groups.setdefault(sk, []).append(i)

        conflict_groups = [
            (sk, idxs) for sk, idxs in skel_groups.items()
            if len({self.model.patterns[i] for i in idxs}) >= 2
        ]

        anchor_removed = 0
        if conflict_groups:
            drop_indices: List[int] = []
            batch_policy = None  # None | 'keep_old' | 'keep_new' | 'keep_all'
            for sk, idxs in conflict_groups:
                candidates = [
                    (f"Dòng #{i + 1}", self.model.patterns[i], self.model.values[i])
                    for i in idxs
                ]
                if batch_policy == "keep_old":
                    action, picked_idx = "pick", 0
                elif batch_policy == "keep_new":
                    action, picked_idx = "pick", len(candidates) - 1
                elif batch_policy == "keep_all":
                    action, picked_idx = "keep_all", -1
                else:
                    dlg = AnchorConflictDialog(sk, candidates, self)
                    if dlg.exec() != QDialog.Accepted or dlg.action == "cancel":
                        break
                    action = dlg.action
                    picked_idx = dlg.picked_index
                    if dlg.chk_apply_all.isChecked():
                        if action == "keep_all":
                            batch_policy = "keep_all"
                        elif picked_idx == len(candidates) - 1:
                            batch_policy = "keep_new"
                        else:
                            batch_policy = "keep_old"

                if action == "pick" and 0 <= picked_idx < len(idxs):
                    keep_i = idxs[picked_idx]
                    for i in idxs:
                        if i != keep_i:
                            drop_indices.append(i)

            if drop_indices:
                self.model.delete_entries(drop_indices)
                anchor_removed = len(drop_indices)

        total_removed = removed + anchor_removed
        self.current_real_idx = -1
        self._clear_detail_panel()
        self._update_window_title()
        if total_removed > 0:
            QMessageBox.information(
                self,
                "Hoàn tất gộp trùng",
                f"Đã loại bỏ {removed:,} quy tắc trùng hoàn toàn và {anchor_removed:,} quy tắc khác cụm neo theo lựa chọn của bạn.",
            )
            self.status_label.setText(f"Đã gộp {total_removed:,} quy tắc trùng / khác cụm neo.")
        else:
            QMessageBox.information(self, "Hoàn tất", "Không phát hiện quy tắc nào bị trùng.")

    def copy_to_rules_extract_action(self):
        """Mở ô edit quy tắc cho Rules extract (điền sẵn quy tắc & nghĩa đang chọn) rồi ghi sang file đích."""
        init_pat = self.detail_pattern.text().strip()
        init_val = self.detail_value.text().strip()
        if not init_pat and self.current_real_idx >= 0:
            init_pat = self.model.patterns[self.current_real_idx]
            init_val = self.model.values[self.current_real_idx]

        dlg = CopyToRulesExtractDialog(init_pat, init_val, self)
        if dlg.exec() != QDialog.Accepted:
            return
        pat, val = dlg.get_data()
        if not pat:
            QMessageBox.warning(self, "Thiếu dữ liệu", "Quy tắc không được để trống.")
            return

        wd = find_worddata_dir(self.current_file)
        default_target = self.rules_extract_target
        if not default_target or not os.path.isfile(default_target):
            for fname in ("rule_name_zh.txt", "rule_name_ja.txt", "rule_name_ko.txt"):
                cand = os.path.join(wd, fname)
                if os.path.isfile(cand):
                    default_target = cand
                    break
            else:
                default_target = os.path.join(wd, "rule_name_zh.txt")

        target_path, _ = QFileDialog.getSaveFileName(
            self,
            "Chọn file Rules extract đích để thêm quy tắc",
            default_target,
            "Rule Files (*.txt *.md);;All Files (*.*)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not target_path:
            return

        try:
            os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
            new_line = f"{pat}={val}"
            existing_lines: List[str] = []
            if os.path.isfile(target_path):
                with open(target_path, "r", encoding="utf-8-sig", errors="replace") as f:
                    existing_lines = [ln.rstrip("\r\n") for ln in f]
            existing_lines.append(new_line)
            tmp_path = target_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                for ln in existing_lines:
                    f.write(ln + "\n")
            os.replace(tmp_path, target_path)

            self.rules_extract_target = target_path
            self._save_settings()
            self.status_label.setText(f"Đã copy sang Rules extract: {new_line}")
            QMessageBox.information(
                self,
                "Đã copy sang Rules extract",
                f"Đã thêm quy tắc:\n{new_line}\n\nvào file:\n{target_path}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Lỗi ghi file Rules extract", str(exc))

    # ------------------------------------------------------------------
    # DỊCH THUẬT
    # ------------------------------------------------------------------
    def _translate_current(self, engines: List[str]):
        text = ANY_TAG_RE.sub("", self.detail_pattern.text()).strip()
        if not text:
            QMessageBox.information(
                self, "Chưa có từ gốc", "Hãy chọn một dòng hoặc nhập Quy tắc trước khi dịch."
            )
            return
        for eng in engines:
            if eng in self.trans_widgets:
                self.trans_widgets[eng].setStyleSheet("")
                self.trans_widgets[eng].setText("Đang dịch...")

        worker = TranslateSingleWorker(self.translator, engines, text)
        worker.signals.finished.connect(self._on_translate_finished)
        self._trans_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_translate_finished(self, results: Dict[str, Tuple[bool, str]]):
        for eng, (ok, msg) in results.items():
            widget = self.trans_widgets.get(eng)
            if not widget:
                continue
            if ok:
                widget.setStyleSheet("")
                widget.setText(msg)
            else:
                widget.setStyleSheet("color: #ef4444;")
                widget.setText(f"[Lỗi] {msg}")

    def _apply_translation(self, eng: str, with_placeholder: bool):
        widget = self.trans_widgets.get(eng)
        if not widget:
            return
        text = widget.text().strip()
        if not text or text == "Đang dịch..." or text.startswith("[Lỗi]"):
            return
        self.detail_value.setText(f"{{0}} {text}" if with_placeholder else text)

    # ------------------------------------------------------------------
    # CÀI ĐẶT & ĐÓNG APP
    # ------------------------------------------------------------------
    def open_settings(self):
        dlg = SettingsDialog(self.config, self.keep_raw_lines, self)
        if dlg.exec() == QDialog.Accepted:
            self.keep_raw_lines = dlg.apply_to(self.config)
            self.translator = TranslatorService(self.config)
            self._save_settings()
            self.status_label.setText("Đã cập nhật cài đặt.")

    def closeEvent(self, event):
        if self._confirm_discard_changes():
            self._save_settings()
            event.accept()
        else:
            event.ignore()


def main():
    hide_console_window()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    f = QFont("Segoe UI")
    f.setPixelSize(14)
    app.setFont(f)

    win = MainWindow()
    win.show()

    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        win.load_file(sys.argv[1])

    sys.exit(app.exec())


if __name__ == "__main__":
    main()