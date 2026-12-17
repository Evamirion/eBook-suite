#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Rules Extract Editor — Trình biên tập file quy tắc trích xuất (.txt / .md)
Hỗ trợ:
- Mở / lưu file quy tắc (.txt / .md), giữ comment & dòng trống
- Phân loại thẻ nhanh: <ne>, <location>, <skill>, <item>, <sect>, <vp>
- Gộp quy tắc trùng nhau (chỉ giữ quy tắc mới nhất ở dưới của file)
- Copy sang vBook (WordData/rule.txt):
  + <ne> giữ nguyên
  + <location>, <sect> -> <ne>
  + <item>, <skill> -> <vp>
- Dịch nhanh qua Google Translate, Bing Translator, dichngay.com (VietPhrase)
- Tăng/giảm cỡ chữ (mặc định 12px) & chuyển đổi chế độ Sáng / Tối
"""

import html
import json
import os
import re
import sys
import urllib.parse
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
    QKeySequence,
    QPalette,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableView,
    QToolBar,
    QVBoxLayout,
    QWidget,
)


RULE_TAG_SPECS: List[Tuple[str, str, str]] = [
    ("Name", "<ne>", "Tên người / Nhân vật (<ne>)"),
    ("Location", "<location>", "Địa danh (<location>)"),
    ("Skill", "<skill>", "Kỹ năng / Công pháp (<skill>)"),
    ("Item", "<item>", "Vật phẩm / Bảo vật (<item>)"),
    ("Sect", "<sect>", "Môn phái / Thế lực (<sect>)"),
]

VBOOK_TAG_MAP: Dict[str, str] = {
    "<ne>": "<ne>",
    "<location>": "<ne>",
    "<sect>": "<ne>",
    "<item>": "<vp>",
    "<skill>": "<vp>",
}

TAG_RE = re.compile(r"<[a-zA-Z0-9_]+>")


def extract_tags(pattern: str) -> List[str]:
    """Quét toàn bộ cụm từ trước dấu = để lấy tất cả thẻ phân loại."""
    return TAG_RE.findall(pattern or "")


def format_tags_display(pattern: str) -> str:
    tags = extract_tags(pattern)
    return ", ".join(tags)


def replace_or_set_tag_in_pattern(pattern: str, new_tag: str) -> str:
    """Thay thế thẻ phân loại hiện có trong chuỗi (hoặc thêm vào đầu nếu chưa có)."""
    pat = (pattern or "").strip()
    t = (new_tag or "").strip()
    if t and not (t.startswith("<") and t.endswith(">")):
        t = f"<{t}>"
    if TAG_RE.search(pat):
        # Thay thế thẻ đầu tiên bằng thẻ mới, xóa thẻ dư nếu có
        first_done = False
        def _rep(_m):
            nonlocal first_done
            if not first_done:
                first_done = True
                return t
            return ""
        return TAG_RE.sub(_rep, pat).strip()
    return f"{t}{pat}" if t else pat


def parse_rule_line(raw_line: str) -> Optional[Tuple[str, str, str]]:
    """Tách 1 dòng quy tắc thành (tag_summary, pattern_full, value). Trả về None nếu là dòng trống/comment."""
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    left, right = stripped.split("=", 1)
    pattern = left.strip()
    value = right.strip()
    if not pattern:
        return None
    tag_summary = format_tags_display(pattern)
    return tag_summary, pattern, value


def format_rule_line(tag: str, pattern: str, value: str) -> str:
    pat = pattern.strip()
    if not extract_tags(pat) and tag.strip():
        t = tag.strip()
        if not (t.startswith("<") and t.endswith(">")):
            t = f"<{t}>"
        pat = f"{t}{pat}"
    return f"{pat}={value.strip()}"


def map_tag_for_vbook(tag: str) -> str:
    t = tag.strip().lower()
    return VBOOK_TAG_MAP.get(t, tag.strip())


def convert_pattern_for_vbook(pattern: str) -> str:
    return TAG_RE.sub(lambda m: map_tag_for_vbook(m.group(0)), pattern.strip())


def find_worddata_dir(start_path: Optional[str] = None) -> str:
    """Tìm thư mục WordData dùng chung cạnh file đang mở hoặc cùng cấp thư mục ứng dụng."""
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
# 1. TRA CỨU PHIÊN ÂM HÁN VIỆT (TÙY CHỌN TỪ WordData/ChinesePhienAmWords.txt)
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
        params = {
            "client": "gtx",
            "sl": src,
            "tl": dest,
            "dt": "t",
            "q": text,
        }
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
        url = "https://api.bing.microsoft.com/v1/Translator/Translate"
        # Endpoint web công khai không cần key
        page_url = "https://www.bing.com/translator"
        headers = {"User-Agent": self.config.user_agent}
        r0 = self._session.get(page_url, headers=headers, timeout=self.config.timeout)
        html_text = r0.text
        ig_m = re.search(r'IG:"([^"]+)"', html_text)
        token_m = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)"', html_text)
        if not token_m:
            # Fallback endpoint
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
# 3. MODEL DỮ LIỆU QUY TẮC
# ==============================================================================

class RuleTableModel(QAbstractTableModel):
    """Model bảng ảo hóa cho các dòng quy tắc trích xuất."""

    dataModified = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tags: List[str] = []
        self.patterns: List[str] = []
        self.values: List[str] = []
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
            return ["Dòng", "Phân loại", "Quy tắc", "Nghĩa / Quy tắc dịch"][section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self.filtered_indices):
            return None
        real_idx = self.filtered_indices[row]
        col = index.column()

        if role == Qt.DisplayRole:
            if col == 0:
                return str(real_idx + 1)
            if col == 1:
                return self.tags[real_idx] or "(trống)"
            if col == 2:
                return self.patterns[real_idx]
            if col == 3:
                return self.values[real_idx]
        elif role == Qt.ForegroundRole:
            found_tags = extract_tags(self.patterns[real_idx])
            if len(found_tags) > 1:
                return QColor("#ef4444")
            if col == 0:
                return QColor("#7f8c8d")
            if col == 1:
                t = self.tags[real_idx].lower()
                tag_colors = {
                    "<ne>": "#60a5fa",
                    "<location>": "#34d399",
                    "<skill>": "#c084fc",
                    "<item>": "#fbbf24",
                    "<sect>": "#f472b6",
                }
                return QColor(tag_colors.get(t, "#94a3b8"))
            if col == 3 and not self.values[real_idx]:
                return QColor("#e74c3c")
        elif role == Qt.BackgroundRole:
            if len(extract_tags(self.patterns[real_idx])) > 1:
                return QColor(239, 68, 68, 35)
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

    def update_entry(self, real_idx: int, tag: str, pattern: str, value: str):
        if not (0 <= real_idx < len(self.patterns)):
            return
        self.tags[real_idx] = tag.strip()
        self.patterns[real_idx] = pattern.strip()
        self.values[real_idx] = value.strip()

        raw_idx = self.entry_raw_indices[real_idx] if real_idx < len(self.entry_raw_indices) else -1
        if 0 <= raw_idx < len(self.raw_lines):
            self.raw_lines[raw_idx] = format_rule_line(tag, pattern, value)

        self.modified = True
        if real_idx in self.filtered_indices:
            vrow = self.filtered_indices.index(real_idx)
            self.dataChanged.emit(self.index(vrow, 0), self.index(vrow, 3))
        self.dataModified.emit()

    def add_entry(self, tag: str, pattern: str, value: str) -> int:
        self.beginResetModel()
        new_idx = len(self.patterns)
        self.tags.append(tag.strip())
        self.patterns.append(pattern.strip())
        self.values.append(value.strip())
        raw_pos = len(self.raw_lines)
        self.raw_lines.append(format_rule_line(tag, pattern, value))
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
        self.entry_raw_indices = new_entry_raw
        self.filtered_indices = [old_to_new[i] for i in self.filtered_indices if i in old_to_new]
        self.modified = True
        self.endResetModel()
        self.dataModified.emit()

    def deduplicate_keep_latest(self) -> int:
        """
        Gộp các quy tắc trùng nhau theo Từ gốc / Mẫu (pattern):
        Chỉ giữ lại quy tắc mới nhất (xuất hiện sau cùng / ở dưới của file).
        Trả về số quy tắc trùng đã loại bỏ.
        """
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
        tags: List[str],
        patterns: List[str],
        values: List[str],
        raw_lines: List[str],
        keep_raw_lines: bool = True,
    ):
        super().__init__()
        self.file_path = file_path
        self.tags = tags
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
                    for t, p, v in zip(self.tags, self.patterns, self.values):
                        f.write(format_rule_line(t, p, v) + "\n")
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
                t = self.tags[i]
                row_tags = [x.lower() for x in extract_tags(self.patterns[i])]
                if tf != "all":
                    if tf == "__empty__":
                        if row_tags:
                            continue
                    elif tf == "__multi__":
                        if len(row_tags) <= 1:
                            continue
                    elif tf.lower() not in row_tags:
                        continue

                if not q:
                    matched.append(i)
                    continue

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
        self.resize(460, 170)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.pattern_edit = QLineEdit()
        self.pattern_edit.setPlaceholderText("Ví dụ: <ne>先生, 姓<ne>的, 地狱<location>...")
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("Ví dụ: {0} tiên sinh")

        form.addRow("Quy tắc:", self.pattern_edit)
        form.addRow("Nghĩa / Quy tắc dịch:", self.value_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_data(self) -> Tuple[str, str, str]:
        pat = self.pattern_edit.text().strip()
        return format_tags_display(pat), pat, self.value_edit.text().strip()


class SettingsDialog(QDialog):
    def __init__(self, config: TranslatorConfig, keep_raw_lines: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt Rules Extract Editor")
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


class RegexHelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hướng dẫn Regex (Rules Extract Editor)")
        self.resize(620, 420)
        layout = QVBoxLayout(self)

        info = QLabel(
            "<b>Các quy tắc Regex thường dùng khi tìm kiếm trong Rules Extract Editor:</b><br>"
            "<i>Bật ô <b>Regex</b> trên thanh tìm kiếm để sử dụng các biểu thức dưới đây.</i>"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
        tbl = QTableWidget(10, 3, self)
        tbl.setHorizontalHeaderLabels(["Mẫu Regex", "Ý nghĩa", "Ví dụ thực tế"])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)

        rows = [
            ("^<ne>", "Bắt đầu bằng thẻ <ne>", "<ne>先生"),
            ("<ne>$", "Kết thúc bằng thẻ <ne>", "参见<ne>"),
            ("<[^>]+>.*<[^>]+>", "Dòng có từ 2 thẻ phân loại trở lên", "<ne>参见<location>"),
            ("<(location|sect)>", "Tìm thẻ <location> hoặc <sect>", "地狱<location>"),
            ("\{0\}", "Tìm chuỗi nghĩa có chứa {0}", "{0} tiên sinh"),
            ("^[^\{]+$", "Nghĩa không chứa {0}", "tiên sinh"),
            ("参见|拜见", "Tìm một trong các từ (HOẶC)", "参见<ne>, 拜见<ne>"),
            ("\d+", "Chứa chữ số", "第1章"),
            ("^.{1,2}$", "Chuỗi ngắn chỉ có 1–2 ký tự", "宗, 殿"),
            ("\\s+", "Chứa khoảng trắng", "họ {0}"),
        ]
        for r, (pat, desc, ex) in enumerate(rows):
            tbl.setItem(r, 0, QTableWidgetItem(pat))
            tbl.setItem(r, 1, QTableWidgetItem(desc))
            tbl.setItem(r, 2, QTableWidgetItem(ex))
        layout.addWidget(tbl)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)


# ==============================================================================
# 6. CỬA SỔ CHÍNH
# ==============================================================================

class RuleConflictDialog(QDialog):
    """Hộp thoại chọn nghĩa cũ hoặc nghĩa mới khi gộp file quy tắc trùng."""

    def __init__(self, pattern: str, old_val: str, new_val: str, remaining: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Xung đột quy tắc trùng (còn {remaining} từ)")
        self.resize(540, 230)
        self.choice: str = "cancel"

        layout = QVBoxLayout(self)
        lbl = QLabel(f"<b>Quy tắc:</b> {html.escape(pattern)}")
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        form = QFormLayout()
        old_edit = QLineEdit(old_val)
        old_edit.setReadOnly(True)
        new_edit = QLineEdit(new_val)
        new_edit.setReadOnly(True)
        form.addRow("Nghĩa hiện tại (cũ):", old_edit)
        form.addRow("Nghĩa từ file gộp (mới):", new_edit)
        layout.addLayout(form)

        self.apply_all_chk = QCheckBox("Áp dụng lựa chọn này cho tất cả các từ trùng tiếp theo")
        layout.addWidget(self.apply_all_chk)

        btn_row = QHBoxLayout()
        btn_old = QPushButton("Giữ nghĩa cũ")
        btn_new = QPushButton("Dùng nghĩa mới")
        btn_cancel = QPushButton("Dừng gộp")
        btn_old.clicked.connect(lambda: self._pick("old"))
        btn_new.clicked.connect(lambda: self._pick("new"))
        btn_cancel.clicked.connect(lambda: self._pick("cancel"))
        btn_row.addWidget(btn_old)
        btn_row.addWidget(btn_new)
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

    def _pick(self, c: str):
        self.choice = c
        self.accept() if c in ("old", "new") else self.reject()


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
        self.setWindowTitle("Rules Extract Editor")
        self.resize(1340, 840)

        self.current_file: Optional[str] = None
        self.current_real_idx: int = -1
        self._font_size: int = 14  # Mặc định 14px
        self.keep_raw_lines: bool = True

        self._settings_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "rules_extract_editor_settings.json"
        )
        self._theme: str = self._load_saved_theme()

        self.config = TranslatorConfig()
        self.translator = TranslatorService(self.config)
        self.hanviet = HanVietLookup()
        self.model = RuleTableModel(self)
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
        self._apply_font_size(self._font_size)
        self._apply_theme(self._theme, save=False)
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
        self.search_input.setPlaceholderText("Tìm kiếm từ gốc, nghĩa dịch hoặc thẻ phân loại...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda: self._search_timer.start())

        self.btn_clear_search = QPushButton("Xóa")
        self.btn_clear_search.setToolTip("Xóa nhanh từ tìm kiếm")
        self.btn_clear_search.clicked.connect(self._clear_search)

        self.tag_filter_combo = QComboBox()
        self.tag_filter_combo.addItem("Mọi phân loại", "all")
        for label, tag, _tip in RULE_TAG_SPECS:
            self.tag_filter_combo.addItem(f"{label} ({tag})", tag)
        self.tag_filter_combo.addItem("Trên 1 phân loại (>1 thẻ)", "__multi__")
        self.tag_filter_combo.addItem("(Không thẻ)", "__empty__")
        self.tag_filter_combo.currentIndexChanged.connect(self._run_search)

        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Tất cả", "both")
        self.scope_combo.addItem("Quy tắc", "pattern")
        self.scope_combo.addItem("Nghĩa dịch", "value")
        self.scope_combo.addItem("Phân loại", "tag")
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
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(2, 230)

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

        # Nút chuyển nhanh các phân loại
        quick_tag_label = QLabel("Chuyển nhanh phân loại:")
        edit_layout.addWidget(quick_tag_label)

        quick_tag_row = QHBoxLayout()
        quick_tag_row.setSpacing(4)
        for label, tag, tip in RULE_TAG_SPECS:
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, t=tag: self._set_quick_tag(t))
            quick_tag_row.addWidget(btn)
        edit_layout.addLayout(quick_tag_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("Quy tắc:"))
        self.detail_pattern = QLineEdit()
        self.detail_pattern.textChanged.connect(self._update_hanviet_preview)
        key_row.addWidget(self.detail_pattern)
        edit_layout.addLayout(key_row)

        hv_row = QHBoxLayout()
        hv_row.addWidget(QLabel("Phiên âm HV:"))
        self.detail_hanviet = QLineEdit()
        self.detail_hanviet.setReadOnly(True)
        btn_use_hv = QPushButton("Dùng {0} + HV")
        btn_use_hv.setToolTip("Điền '{0} <phiên âm Hán Việt>' vào Nghĩa dịch")
        btn_use_hv.clicked.connect(self._use_hanviet_as_rule)
        hv_row.addWidget(self.detail_hanviet)
        hv_row.addWidget(btn_use_hv)
        edit_layout.addLayout(hv_row)

        val_row = QHBoxLayout()
        val_row.addWidget(QLabel("Nghĩa / Quy tắc:"))
        self.detail_value = QLineEdit()
        self.detail_value.setPlaceholderText("Ví dụ: {0} tiên sinh")
        btn_insert_ph = QPushButton("+ {0}")
        btn_insert_ph.setMaximumWidth(55)
        btn_insert_ph.setToolTip("Chèn {0} vào ô Nghĩa dịch")
        btn_insert_ph.clicked.connect(self._insert_placeholder)
        val_row.addWidget(self.detail_value)
        val_row.addWidget(btn_insert_ph)
        edit_layout.addLayout(val_row)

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
        self.status_label = QLabel("Sẵn sàng. Hãy mở file quy tắc (.txt / .md).")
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
        act_dedup.setToolTip("Gộp các quy tắc trùng Từ gốc/Mẫu, chỉ giữ lại quy tắc mới nhất (ở dưới của file)")
        act_dedup.triggered.connect(self.merge_duplicate_rules_action)

        act_vbook = QAction("Copy sang vbook (rule.txt)", self)
        act_vbook.setToolTip(
            "Xuất sang WordData/rule.txt cho vBook:\n"
            "• <ne> giữ nguyên\n"
            "• <location>, <sect> → <ne>\n"
            "• <item>, <skill> → <vp>"
        )
        act_vbook.triggered.connect(self.copy_to_vbook_action)

        act_settings = QAction("Cài đặt", self)
        act_settings.triggered.connect(self.open_settings)

        act_merge_file = QAction("Gộp file", self)
        act_merge_file.setToolTip("Thêm quy tắc từ file .txt/.md khác vào file đang mở; hỏi chọn nghĩa mới/cũ nếu trùng")
        act_merge_file.triggered.connect(self.merge_file_dialog)

        for act in (act_open, act_merge_file, act_save, act_save_as):
            tb.addAction(act)
        tb.addSeparator()
        for act in (act_add, act_del, act_dedup):
            tb.addAction(act)
        tb.addSeparator()
        tb.addAction(act_vbook)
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

    # ------------------------------------------------------------------
    # CỠ CHỮ & GIAO DIỆN SÁNG / TỐI
    # ------------------------------------------------------------------
    def _change_font_size(self, delta: int):
        self._apply_font_size(self._font_size + delta)

    def _apply_font_size(self, px_size: int):
        self._font_size = max(9, min(26, px_size))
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

    def _load_saved_theme(self) -> str:
        try:
            if os.path.isfile(self._settings_path):
                with open(self._settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("theme") in ("light", "dark"):
                    return data["theme"]
        except Exception:
            pass
        return "dark"

    def _save_theme_pref(self, theme: str):
        try:
            data = {}
            if os.path.isfile(self._settings_path):
                with open(self._settings_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            data["theme"] = theme
            with open(self._settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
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
                QLineEdit, QComboBox { background: #14171c; border: 1px solid #334155; border-radius: 4px; padding: 3px 6px; }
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
                QLineEdit, QComboBox { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 3px 6px; }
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
            self._save_theme_pref(self._theme)

    # ------------------------------------------------------------------
    # MỞ / LƯU FILE
    # ------------------------------------------------------------------
    def _update_window_title(self):
        name = os.path.basename(self.current_file) if self.current_file else "Chưa mở file"
        star = " *" if self.model.modified else ""
        self.setWindowTitle(f"{name}{star} - Rules Extract Editor")
        self.count_label.setText(
            f"Hiển thị {self.model.rowCount():,} / {len(self.model.patterns):,} quy tắc"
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
        start_dir = find_worddata_dir(self.current_file)
        if not os.path.isdir(start_dir):
            start_dir = os.path.dirname(os.path.abspath(__file__))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Mở file quy tắc trích xuất",
            start_dir,
            "Rule Files (*.txt *.md);;All Files (*.*)",
        )
        if path:
            self.load_file(path)

    def merge_file_dialog(self):
        start_dir = find_worddata_dir(self.current_file)
        if not os.path.isdir(start_dir):
            start_dir = os.path.dirname(os.path.abspath(__file__))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file quy tắc để gộp vào file hiện tại",
            start_dir,
            "Rule Files (*.txt *.md);;All Files (*.*)",
        )
        if not path:
            return
        try:
            pat_to_idx: Dict[str, int] = {p: i for i, p in enumerate(self.model.patterns)}
            to_add: List[Tuple[str, str, str]] = []
            conflicts: List[Tuple[int, str, str]] = []

            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                for raw in f:
                    parsed = parse_rule_line(raw)
                    if parsed is None:
                        continue
                    tag, pat, val = parsed
                    if pat in pat_to_idx:
                        idx = pat_to_idx[pat]
                        if self.model.values[idx] != val:
                            conflicts.append((idx, pat, val))
                    else:
                        to_add.append((tag, pat, val))
                        pat_to_idx[pat] = -1

            added = 0
            updated = 0
            kept_old = 0
            auto_choice: Optional[str] = None

            total_conf = len(conflicts)
            for pos, (idx, pat, new_val) in enumerate(conflicts):
                if auto_choice is None:
                    dlg = RuleConflictDialog(
                        pat,
                        self.model.values[idx],
                        new_val,
                        total_conf - pos,
                        self,
                    )
                    if dlg.exec() != QDialog.Accepted:
                        break
                    choice = dlg.choice
                    if dlg.apply_all_chk.isChecked():
                        auto_choice = choice
                else:
                    choice = auto_choice

                if choice == "new":
                    self.model.update_entry(idx, self.model.tags[idx], pat, new_val)
                    updated += 1
                else:
                    kept_old += 1

            for tag, pat, val in to_add:
                self.model.add_entry(tag, pat, val)
                added += 1

            self._update_window_title()
            self._run_search()
            self.status_label.setText(
                f"Đã gộp file: thêm {added:,} mới, cập nhật {updated:,}, giữ cũ {kept_old:,}."
            )
            QMessageBox.information(
                self,
                "Hoàn tất gộp file",
                f"Đã gộp từ file:\n{os.path.basename(path)}\n\n"
                f"• Thêm mới: {added:,} quy tắc\n"
                f"• Dùng nghĩa mới: {updated:,} quy tắc\n"
                f"• Giữ nghĩa cũ: {kept_old:,} quy tắc",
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
        self.current_real_idx = -1
        self.model.load_data(tags, patterns, values, raw_lines, entry_raw_indices)
        self.progress_bar.setVisible(False)
        self._clear_detail_panel()
        self._update_window_title()
        self.status_label.setText(f"Đã nạp {len(patterns):,} quy tắc từ {os.path.basename(path)}.")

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
            "Lưu file quy tắc",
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
            list(self.model.tags),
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
    # CHỈNH SỬA, THÊM, XÓA, GỘP TRÙNG, COPY SANG VBOOK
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

        tag_menu = menu.addMenu("Đổi phân loại nhanh")
        tag_actions: Dict[QAction, str] = {}
        for label, tag, _tip in RULE_TAG_SPECS:
            a = tag_menu.addAction(f"{label} ({tag})")
            tag_actions[a] = tag

        menu.addSeparator()
        act_dedup = menu.addAction("Gộp trùng (giữ mới nhất)")
        act_vbook = menu.addAction("Copy sang vbook (rule.txt)")

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_add:
            self.add_new_rule()
        elif chosen == act_del:
            self.delete_selected_rules()
        elif chosen == act_dedup:
            self.merge_duplicate_rules_action()
        elif chosen == act_vbook:
            self.copy_to_vbook_action()
        elif chosen in tag_actions:
            new_tag = tag_actions[chosen]
            selected = self._get_selected_real_indices()
            for ridx in selected:
                new_pat = replace_or_set_tag_in_pattern(self.model.patterns[ridx], new_tag)
                self.model.update_entry(
                    ridx, format_tags_display(new_pat), new_pat, self.model.values[ridx]
                )
            if self.current_real_idx in selected:
                self.detail_pattern.setText(self.model.patterns[self.current_real_idx])

    def _on_selection_changed(self):
        # Xóa trắng kết quả dịch cũ khi chuyển xem quy tắc khác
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
        self._update_hanviet_preview()

    def _clear_detail_panel(self):
        self.detail_pattern.clear()
        self.detail_hanviet.clear()
        self.detail_value.clear()
        for widget in self.trans_widgets.values():
            widget.clear()

    def _show_regex_help(self):
        dlg = RegexHelpDialog(self)
        dlg.exec()

    def _update_hanviet_preview(self):
        pat = TAG_RE.sub("", self.detail_pattern.text()).strip()
        self.detail_hanviet.setText(self.hanviet.convert(pat) if pat else "")

    def _set_quick_tag(self, tag: str):
        selected = self._get_selected_real_indices()
        if len(selected) > 1:
            for ridx in selected:
                new_pat = replace_or_set_tag_in_pattern(self.model.patterns[ridx], tag)
                self.model.update_entry(
                    ridx, format_tags_display(new_pat), new_pat, self.model.values[ridx]
                )
            self.status_label.setText(f"Đã đổi phân loại {len(selected)} quy tắc sang '{tag}'.")
        elif self.current_real_idx >= 0:
            pat = self.detail_pattern.text().strip()
            val = self.detail_value.text().strip()
            if pat:
                new_pat = replace_or_set_tag_in_pattern(pat, tag)
                self.detail_pattern.setText(new_pat)
                self.model.update_entry(self.current_real_idx, format_tags_display(new_pat), new_pat, val)
                self.status_label.setText(
                    f"Đã đổi phân loại dòng #{self.current_real_idx + 1} sang '{tag}'."
                )

    def _use_hanviet_as_rule(self):
        hv = self.detail_hanviet.text().strip()
        if hv:
            self.detail_value.setText(f"{{0}} {hv}")

    def _insert_placeholder(self):
        cur = self.detail_value.text()
        if "{0}" not in cur:
            self.detail_value.setText(f"{{0}} {cur}".strip())

    def _apply_detail_to_model(self):
        if self.current_real_idx < 0:
            return
        pat = self.detail_pattern.text().strip()
        if not pat:
            QMessageBox.warning(self, "Lỗi", "Quy tắc không được để trống.")
            return
        tag = format_tags_display(pat)
        val = self.detail_value.text().strip()
        self.model.update_entry(self.current_real_idx, tag, pat, val)
        self._update_window_title()
        self.status_label.setText(f"Đã cập nhật quy tắc #{self.current_real_idx + 1}.")

    def add_new_rule(self):
        dlg = AddRuleDialog(self)
        if dlg.exec() == QDialog.Accepted:
            tag, pat, val = dlg.get_data()
            if not pat:
                QMessageBox.warning(self, "Thiếu dữ liệu", "Quy tắc không được để trống.")
                return
            self.model.add_entry(tag, pat, val)
            self._update_window_title()
            last_row = self.model.rowCount() - 1
            if last_row >= 0:
                self.table.selectRow(last_row)
                self.table.scrollToBottom()
            self.status_label.setText(f"Đã thêm quy tắc mới: {format_rule_line(tag, pat, val)}")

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
            "Chức năng này sẽ kiểm tra các quy tắc trùng Từ gốc / Mẫu.\n"
            "Với mỗi từ trùng, hệ thống CHỈ GIỮ LẠI quy tắc mới nhất (nằm ở dưới cùng của file) "
            "và xóa các bản cũ phía trên.\n\nTiếp tục?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        removed = self.model.deduplicate_keep_latest()
        self.current_real_idx = -1
        self._clear_detail_panel()
        self._update_window_title()
        if removed > 0:
            QMessageBox.information(
                self,
                "Hoàn tất gộp trùng",
                f"Đã loại bỏ {removed:,} quy tắc trùng cũ và giữ lại quy tắc mới nhất ở dưới.",
            )
            self.status_label.setText(f"Đã gộp {removed:,} quy tắc trùng (giữ bản mới nhất).")
        else:
            QMessageBox.information(self, "Hoàn tất", "Không phát hiện quy tắc nào bị trùng.")

    def copy_to_vbook_action(self):
        if not self.model.patterns:
            QMessageBox.information(self, "Thông báo", "Chưa có quy tắc nào để copy sang vBook.")
            return

        wd = find_worddata_dir(self.current_file)
        os.makedirs(wd, exist_ok=True)
        target_path = os.path.join(wd, "rule.txt")

        ans = QMessageBox.question(
            self,
            "Copy sang vBook (rule.txt)",
            f"Xuất {len(self.model.patterns):,} quy tắc sang:\n{target_path}\n\n"
            "Quy tắc chuyển đổi thẻ:\n"
            "• <ne> → giữ nguyên <ne>\n"
            "• <location>, <sect> → <ne>\n"
            "• <item>, <skill> → <vp>\n\n"
            "Lưu ý: Thao tác sẽ ghi cập nhật file rule.txt đích. Tiếp tục?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        try:
            out_lines: List[str] = []
            if self.keep_raw_lines and self.model.raw_lines:
                for line in self.model.raw_lines:
                    parsed = parse_rule_line(line)
                    if parsed is None:
                        out_lines.append(line)
                    else:
                        _tag, pat, val = parsed
                        out_lines.append(f"{convert_pattern_for_vbook(pat)}={val}")
            else:
                for pat, val in zip(self.model.patterns, self.model.values):
                    out_lines.append(f"{convert_pattern_for_vbook(pat)}={val}")

            tmp_path = target_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                for line in out_lines:
                    f.write(line + "\n")
            os.replace(tmp_path, target_path)

            self.status_label.setText(f"Đã copy sang vBook: {target_path}")
            QMessageBox.information(
                self,
                "Đã copy sang vBook",
                f"Đã xuất thành công {len(self.model.patterns):,} quy tắc sang:\n{target_path}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Lỗi xuất rule.txt", str(exc))

    # ------------------------------------------------------------------
    # DỊCH THUẬT
    # ------------------------------------------------------------------
    def _translate_current(self, engines: List[str]):
        text = TAG_RE.sub("", self.detail_pattern.text()).strip()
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
            self.status_label.setText("Đã cập nhật cài đặt.")

    def closeEvent(self, event):
        if self._confirm_discard_changes():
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