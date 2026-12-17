#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dictionary & VietPhrase Editor (PySide6)
Hỗ trợ mở, chỉnh sửa, dịch và lưu file .txt / .md dung lượng lớn (>20MB, >1 triệu dòng).
Định dạng: <từ gốc>=<nghĩa 1>/<nghĩa 2>|<nghĩa 3>
"""

import ctypes
import html
import os
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

try:
    import requests
except ImportError:
    requests = None

try:
    from PySide6.QtCore import (
        QAbstractTableModel,
        QModelIndex,
        Qt,
        QThread,
        QTimer,
        QUrl,
        Signal,
    )
    from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QKeySequence, QPalette, QShortcut
    from PySide6.QtWidgets import (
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
        QInputDialog,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMenu,
        QMessageBox,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QSizePolicy,
        QSplitter,
        QStatusBar,
        QTableView,
        QTableWidget,
        QTableWidgetItem,
        QTextEdit,
        QToolBar,
        QVBoxLayout,
        QWidget,
    )
except Exception:
    import traceback as _tb
    _err = _tb.format_exc()
    try:
        import tkinter as _tk
        from tkinter import messagebox as _mb
        _r = _tk.Tk()
        _r.withdraw()
        _mb.showerror("Dict Editor - Lỗi nạp module", _err)
    except Exception:
        pass
    sys.exit(1)


# ==============================================================================
# CẤU HÌNH & TIỆN ÍCH PHÂN TÁCH NGHĨA / PHIÊN ÂM HÁN VIỆT
# ==============================================================================

def hide_console_window():
    """Ẩn cửa sổ CLI/Console trên Windows khi chạy app GUI."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE = 0
    except Exception:
        pass


def get_app_dir() -> str:
    """Trả về thư mục chứa file chạy (.exe hoặc .py)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_word_data_dir() -> str:
    """Trả về thư mục WordData dùng chung (song song thư mục app), fallback về app_dir."""
    app_dir = get_app_dir()
    shared = os.path.join(os.path.dirname(app_dir), "WordData")
    return shared if os.path.isdir(shared) else app_dir


MEANING_SEPARATORS = ("¦", "/", "|")


def split_meanings(value: str) -> Tuple[List[str], str]:
    """
    Tách chuỗi nghĩa bên phải dấu '=' theo '¦', '/' hoặc '|'.
    Trả về (danh_sách_nghĩa, ký_tự_phân_cách_chính). Mặc định là '¦'.
    """
    if not value:
        return [], "¦"
    if "¦" in value:
        sep = "¦"
    elif "|" in value and "/" not in value:
        sep = "|"
    elif "/" in value:
        sep = "/"
    else:
        sep = "¦"
    parts = [p.strip() for p in re.split(r"[/|¦]", value) if p.strip()]
    return parts, sep


def format_meaning_case(text: str, cap_words: Optional[int]) -> str:
    """Chuyển đổi viết hoa/viết thường cho một nghĩa:
    - cap_words == 0: viết thường tất cả các từ (nn)
    - cap_words is None: viết hoa chữ cái đầu tất cả các từ (N^)
    - cap_words > 0: viết hoa chữ cái đầu của cap_words từ đầu tiên, các từ còn lại viết thường (N1..N4)
    """
    tokens = re.split(r"(\s+)", text.strip())
    word_idx = 0
    out = []
    for tok in tokens:
        if not tok or tok.isspace():
            out.append(tok)
            continue
        if cap_words == 0:
            out.append(tok.lower())
        elif cap_words is None or word_idx < cap_words:
            # Viết hoa chữ cái đầu tiên (bỏ qua dấu mở ngoặc/ký tự đặc biệt nếu có)
            pos = -1
            for i, ch in enumerate(tok):
                if ch.isalpha():
                    pos = i
                    break
            if pos >= 0:
                out.append(tok[:pos] + tok[pos].upper() + tok[pos + 1:].lower())
            else:
                out.append(tok)
        else:
            out.append(tok.lower())
        word_idx += 1
    return "".join(out)


def join_meanings(parts: List[str], sep: str = "¦") -> str:
    """Ghép danh sách nghĩa thành chuỗi với ký tự phân cách '¦', '/' hoặc '|'."""
    cleaned = [p.strip() for p in parts if p.strip()]
    return sep.join(cleaned)


def detect_encoding(file_path: str) -> str:
    """Nhận diện encoding phổ biến cho file txt/md."""
    with open(file_path, "rb") as f:
        raw = f.read(65536)
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    for enc in ("utf-8", "gb18030", "big5", "cp1252"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "utf-8"


class HanVietLookup:
    """Đọc file ChinesePhienAmWords.txt cùng thư mục app để tra phiên âm Hán Việt."""

    FILENAME = "ChinesePhienAmWords.txt"

    def __init__(self):
        self.char_map: Dict[str, str] = {}
        self.loaded_path: Optional[str] = None
        self.reload()

    def reload(self) -> bool:
        path = ""
        for d in (get_word_data_dir(), get_app_dir()):
            for fn in (self.FILENAME, "ChinesePhienAmWords.md"):
                cand = os.path.join(d, fn)
                if os.path.isfile(cand):
                    path = cand
                    break
            if path:
                break
        if not path:
            self.char_map = {}
            self.loaded_path = None
            return False

        enc = detect_encoding(path)
        mapping: Dict[str, str] = {}
        with open(path, "r", encoding=enc, errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if "=" not in line:
                    continue
                ch, hv = line.split("=", 1)
                ch = ch.strip()
                hv = hv.strip()
                if ch and hv:
                    if "/" in hv or "|" in hv or "¦" in hv:
                        hv = re.split(r"[/|¦]", hv, maxsplit=1)[0].strip()
                    if ch not in mapping:
                        mapping[ch] = hv

        self.char_map = mapping
        self.loaded_path = path
        return True

    def convert(self, text: str) -> str:
        """Chuyển chuỗi Hán tự sang phiên âm Hán Việt từng chữ."""
        if not text or not self.char_map:
            return ""
        tokens: List[str] = []
        ascii_buf: List[str] = []

        for ch in text:
            hv = self.char_map.get(ch)
            if hv:
                if ascii_buf:
                    buf_str = "".join(ascii_buf).strip()
                    if buf_str:
                        tokens.append(buf_str)
                    ascii_buf.clear()
                tokens.append(hv)
            else:
                if ch.isspace():
                    if ascii_buf:
                        buf_str = "".join(ascii_buf).strip()
                        if buf_str:
                            tokens.append(buf_str)
                        ascii_buf.clear()
                else:
                    ascii_buf.append(ch)

        if ascii_buf:
            buf_str = "".join(ascii_buf).strip()
            if buf_str:
                tokens.append(buf_str)

        return " ".join(tokens)


# ==============================================================================
# DỊCH THUẬT: GOOGLE TRANSLATE, BING TRANSLATOR, DICHNGAY.COM
# ==============================================================================

@dataclass
class TranslatorConfig:
    source_lang: str = "zh-CN"
    target_lang: str = "vi"
    dichngay_cookie: str = ""
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
    timeout: int = 12


class TranslatorService:
    """Quản lý gọi API dịch từ Google, Bing và dichngay.com."""

    def __init__(self, config: Optional[TranslatorConfig] = None):
        self.config = config or TranslatorConfig()
        self._bing_auth: Optional[dict] = None
        self._bing_auth_time: float = 0.0
        self._session = requests.Session() if requests else None

    def _ensure_requests(self):
        if requests is None or self._session is None:
            raise RuntimeError(
                "Chưa cài thư viện 'requests'. Hãy chạy: pip install requests"
            )

    def translate_google(self, text: str) -> str:
        self._ensure_requests()
        if not text.strip():
            return ""
        url = "https://translate.googleapis.com/translate_a/single"
        params = {
            "client": "gtx",
            "sl": self.config.source_lang or "auto",
            "tl": self.config.target_lang or "vi",
            "dt": "t",
            "q": text,
        }
        headers = {"User-Agent": self.config.user_agent}
        resp = self._session.get(
            url, params=params, headers=headers, timeout=self.config.timeout
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and data and isinstance(data[0], list):
            return "".join(chunk[0] for chunk in data[0] if chunk and chunk[0]).strip()
        raise RuntimeError("Phản hồi Google Translate không hợp lệ.")

    def _refresh_bing_token(self) -> dict:
        self._ensure_requests()
        headers = {"User-Agent": self.config.user_agent}
        resp = self._session.get(
            "https://www.bing.com/translator",
            headers=headers,
            timeout=self.config.timeout,
        )
        resp.raise_for_status()
        body = resp.text

        ig_match = re.search(r'IG:"([^"]+)"', body)
        iid_match = re.search(r'data-iid="([^"]+)"', body)
        params_match = re.search(
            r"params_AbusePreventionHelper\s*=\s*\[(\d+),\"([^\"]+)\",(\d+)\]",
            body,
        )
        if not params_match:
            raise RuntimeError("Không lấy được token xác thực từ Bing Translator.")

        self._bing_auth = {
            "ig": ig_match.group(1) if ig_match else "",
            "iid": iid_match.group(1) if iid_match else "translator.5024",
            "key": params_match.group(1),
            "token": params_match.group(2),
        }
        self._bing_auth_time = time.time()
        return self._bing_auth

    def translate_bing(self, text: str) -> str:
        self._ensure_requests()
        if not text.strip():
            return ""
        if not self._bing_auth or (time.time() - self._bing_auth_time > 480):
            self._refresh_bing_token()

        src_lang = self.config.source_lang
        if src_lang.lower() in ("zh-cn", "zh"):
            src_lang = "zh-Hans"
        elif src_lang.lower() == "zh-tw":
            src_lang = "zh-Hant"
        elif src_lang.lower() == "auto":
            src_lang = "auto-detect"

        for attempt in range(2):
            auth = self._bing_auth
            url = (
                f"https://www.bing.com/ttranslatev3?isVertical=1"
                f"&IG={urllib.parse.quote(auth['ig'])}"
                f"&IID={urllib.parse.quote(auth['iid'])}"
            )
            payload = {
                "fromLang": src_lang,
                "to": self.config.target_lang or "vi",
                "text": text,
                "token": auth["token"],
                "key": auth["key"],
            }
            headers = {
                "User-Agent": self.config.user_agent,
                "Origin": "https://www.bing.com",
                "Referer": "https://www.bing.com/translator",
            }
            resp = self._session.post(
                url, data=payload, headers=headers, timeout=self.config.timeout
            )
            if resp.status_code in (401, 403) and attempt == 0:
                self._refresh_bing_token()
                continue
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list) and data and "translations" in data[0]:
                return data[0]["translations"][0]["text"].strip()
            if isinstance(data, dict) and data.get("statusCode") == 400 and attempt == 0:
                self._refresh_bing_token()
                continue
            raise RuntimeError(f"Bing trả về dữ liệu lạ: {data}")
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
# MODEL DỮ LIỆU ẢO HÓA CHO 1 TRIỆU+ DÒNG
# ==============================================================================

class DictionaryTableModel(QAbstractTableModel):
    """
    Model bảng ảo hóa (virtualized):
    - Hỗ trợ 1.000.000+ dòng với tốc độ cuộn 60 FPS.
    - Hỗ trợ filter bằng mảng chỉ số `filtered_indices` cực nhanh.
    """

    dataModified = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys: List[str] = []
        self.values: List[str] = []
        self.structure: List[Tuple[str, object]] = []
        self.filtered_indices: Optional[List[int]] = None
        self.sort_col: int = 0
        self.sort_order: Qt.SortOrder = Qt.AscendingOrder
        self.modified: bool = False

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        if self.filtered_indices is not None:
            return len(self.filtered_indices)
        return len(self.keys)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return 4  # STT | Từ gốc | Nghĩa dịch | Số nghĩa

    def real_index(self, visible_row: int) -> int:
        if self.filtered_indices is not None:
            return self.filtered_indices[visible_row]
        return visible_row

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        r_idx = self.real_index(row)

        if role in (Qt.DisplayRole, Qt.EditRole):
            if col == 0:
                return str(r_idx + 1)
            elif col == 1:
                return self.keys[r_idx]
            elif col == 2:
                return self.values[r_idx]
            elif col == 3:
                val = self.values[r_idx]
                if not val:
                    return "0"
                return str(val.count("/") + val.count("|") + val.count("¦") + 1)

        elif role == Qt.TextAlignmentRole:
            if col in (0, 3):
                return int(Qt.AlignCenter)
            return int(Qt.AlignVCenter | Qt.AlignLeft)

        elif role == Qt.ForegroundRole:
            if col == 0 or col == 3:
                return QColor("#7f8c8d")
            if col == 2 and not self.values[r_idx]:
                return QColor("#e74c3c")

        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return ("Dòng", "Từ gốc", "Nghĩa dịch (phân tách ¦, / hoặc |)", "Số nghĩa")[section]
        return str(section + 1)

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.NoItemFlags
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() in (1, 2):
            return base | Qt.ItemIsEditable
        return base

    def setData(self, index: QModelIndex, value, role: int = Qt.EditRole) -> bool:
        if not index.isValid() or role != Qt.EditRole:
            return False
        col = index.column()
        if col not in (1, 2):
            return False
        r_idx = self.real_index(index.row())
        new_text = str(value).replace("\r", "").replace("\n", "").strip()

        if col == 1:
            if not new_text or self.keys[r_idx] == new_text:
                return False
            self.keys[r_idx] = new_text
        elif col == 2:
            if self.values[r_idx] == new_text:
                return False
            self.values[r_idx] = new_text

        self.modified = True
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        if col == 2:
            count_idx = self.index(index.row(), 3)
            self.dataChanged.emit(count_idx, count_idx, [Qt.DisplayRole])
        self.dataModified.emit()
        return True

    def load_data(
        self,
        keys: List[str],
        values: List[str],
        structure: List[Tuple[str, object]],
    ):
        self.beginResetModel()
        self.keys = keys
        self.values = values
        self.structure = structure
        self.filtered_indices = None
        self.sort_col = 0
        self.sort_order = Qt.AscendingOrder
        self.modified = False
        self.endResetModel()

    def apply_filter(self, filtered: Optional[List[int]]):
        self.beginResetModel()
        self.filtered_indices = filtered
        if self.sort_col != 0 or self.sort_order != Qt.AscendingOrder:
            self._sort_current_indices()
        self.endResetModel()

    def _sort_current_indices(self):
        if not self.keys:
            return
        if self.sort_col == 0 and self.sort_order == Qt.AscendingOrder:
            if self.filtered_indices is not None:
                self.filtered_indices.sort()
            return

        indices = list(range(len(self.keys))) if self.filtered_indices is None else list(self.filtered_indices)
        rev = (self.sort_order == Qt.DescendingOrder)

        if self.sort_col == 0:
            indices.sort(reverse=rev)
        elif self.sort_col == 1:
            keys_ref = self.keys
            indices.sort(key=lambda idx: (keys_ref[idx].lower(), keys_ref[idx]), reverse=rev)
        elif self.sort_col == 2:
            vals_ref = self.values
            indices.sort(key=lambda idx: (vals_ref[idx].lower(), vals_ref[idx]), reverse=rev)
        elif self.sort_col == 3:
            vals_ref = self.values
            indices.sort(
                key=lambda idx: (0 if not vals_ref[idx] else vals_ref[idx].count("/") + vals_ref[idx].count("|") + vals_ref[idx].count("¦") + 1, idx),
                reverse=rev,
            )
        self.filtered_indices = indices

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder):
        self.sort_col = column
        self.sort_order = order
        self.beginResetModel()
        if column == 0 and order == Qt.AscendingOrder and self.filtered_indices is not None:
            self.filtered_indices.sort()
        else:
            self._sort_current_indices()
        self.endResetModel()

    def merge_duplicate_keys(self) -> Tuple[int, int]:
        """Gộp các dòng trùng Từ gốc (giữ dòng đầu, gộp các nghĩa không trùng). Trả về (số_nhóm_trùng, số_dòng_đã_gộp_xóa)."""
        if not self.keys:
            return 0, 0

        first_idx_by_key: Dict[str, int] = {}
        merged_parts_by_idx: Dict[int, Tuple[List[str], str]] = {}
        dup_groups = set()
        drop_indices = set()

        for idx, (k, v) in enumerate(zip(self.keys, self.values)):
            if k not in first_idx_by_key:
                first_idx_by_key[k] = idx
            else:
                dup_groups.add(k)
                drop_indices.add(idx)
                first_idx = first_idx_by_key[k]
                if first_idx not in merged_parts_by_idx:
                    parts0, sep0 = split_meanings(self.values[first_idx])
                    merged_parts_by_idx[first_idx] = (parts0, sep0)
                parts, sep = merged_parts_by_idx[first_idx]
                new_parts, new_sep = split_meanings(v)
                if not parts and new_sep:
                    sep = new_sep
                for p in new_parts:
                    if p not in parts:
                        parts.append(p)
                merged_parts_by_idx[first_idx] = (parts, sep)

        if not drop_indices:
            return 0, 0

        self.beginResetModel()
        new_keys: List[str] = []
        new_values: List[str] = []
        old_to_new: Dict[int, int] = {}

        for idx, (k, v) in enumerate(zip(self.keys, self.values)):
            if idx in drop_indices:
                continue
            if idx in merged_parts_by_idx:
                parts, sep = merged_parts_by_idx[idx]
                v = join_meanings(parts, sep)
            old_to_new[idx] = len(new_keys)
            new_keys.append(k)
            new_values.append(v)

        new_structure: List[Tuple[str, object]] = []
        for kind, payload in self.structure:
            if kind == "raw":
                new_structure.append(("raw", payload))
            elif payload in old_to_new:
                new_structure.append(("entry", old_to_new[payload]))

        self.keys = new_keys
        self.values = new_values
        self.structure = new_structure
        self.filtered_indices = None
        self.modified = True
        self.endResetModel()
        self.dataModified.emit()
        return len(dup_groups), len(drop_indices)

    def add_entry(self, key: str, value: str) -> int:
        key = key.strip()
        value = value.strip()
        r_idx = len(self.keys)

        if self.filtered_indices is None:
            self.beginInsertRows(QModelIndex(), r_idx, r_idx)
            self.keys.append(key)
            self.values.append(value)
            self.structure.append(("entry", r_idx))
            self.endInsertRows()
        else:
            self.keys.append(key)
            self.values.append(value)
            self.structure.append(("entry", r_idx))
            v_idx = len(self.filtered_indices)
            self.beginInsertRows(QModelIndex(), v_idx, v_idx)
            self.filtered_indices.append(r_idx)
            self.endInsertRows()

        self.modified = True
        self.dataModified.emit()
        return r_idx

    def update_entry(self, real_idx: int, key: str, value: str):
        if not (0 <= real_idx < len(self.keys)):
            return
        self.keys[real_idx] = key.strip()
        self.values[real_idx] = value.strip()
        self.modified = True

        if self.filtered_indices is None:
            v_row = real_idx
        else:
            try:
                v_row = self.filtered_indices.index(real_idx)
            except ValueError:
                v_row = -1

        if v_row >= 0:
            self.dataChanged.emit(
                self.index(v_row, 1),
                self.index(v_row, 3),
                [Qt.DisplayRole, Qt.EditRole],
            )
        self.dataModified.emit()

    def delete_entries(self, visible_rows: List[int]):
        if not visible_rows:
            return
        real_to_delete = sorted({self.real_index(r) for r in visible_rows}, reverse=True)
        delete_set = set(real_to_delete)

        self.beginResetModel()
        new_keys: List[str] = []
        new_values: List[str] = []
        old_to_new = {}
        for idx, (k, v) in enumerate(zip(self.keys, self.values)):
            if idx not in delete_set:
                old_to_new[idx] = len(new_keys)
                new_keys.append(k)
                new_values.append(v)

        new_structure: List[Tuple[str, object]] = []
        for kind, payload in self.structure:
            if kind == "raw":
                new_structure.append(("raw", payload))
            elif payload in old_to_new:
                new_structure.append(("entry", old_to_new[payload]))

        if self.filtered_indices is not None:
            self.filtered_indices = [
                old_to_new[idx] for idx in self.filtered_indices if idx in old_to_new
            ]

        self.keys = new_keys
        self.values = new_values
        self.structure = new_structure
        self.modified = True
        self.endResetModel()
        self.dataModified.emit()


# ==============================================================================
# WORKER THREADS: ĐỌC / GHI FILE LỚN, TÌM KIẾM, DỊCH THUẬT
# ==============================================================================

class FileLoadWorker(QThread):
    progress = Signal(int)
    finished_ok = Signal(list, list, list, str, float)
    failed = Signal(str)

    def __init__(self, file_path: str):
        super().__init__()
        self.file_path = file_path

    def run(self):
        t0 = time.perf_counter()
        try:
            total_size = max(os.path.getsize(self.file_path), 1)
            encoding = detect_encoding(self.file_path)

            keys: List[str] = []
            values: List[str] = []
            structure: List[Tuple[str, object]] = []

            bytes_read = 0
            last_pct = -1

            with open(self.file_path, "r", encoding=encoding, errors="replace") as f:
                for line_no, raw_line in enumerate(f):
                    if self.isInterruptionRequested():
                        return
                    bytes_read += len(raw_line.encode(encoding, errors="replace"))
                    line = raw_line.rstrip("\r\n")

                    if "=" in line and not line.lstrip().startswith("#"):
                        left, right = line.split("=", 1)
                        left_clean = left.strip()
                        if left_clean:
                            idx = len(keys)
                            keys.append(left_clean)
                            values.append(right.strip())
                            structure.append(("entry", idx))
                        else:
                            structure.append(("raw", line))
                    else:
                        structure.append(("raw", line))

                    if line_no % 25000 == 0:
                        pct = min(99, int(bytes_read * 100 / total_size))
                        if pct != last_pct:
                            last_pct = pct
                            self.progress.emit(pct)

            self.progress.emit(100)
            elapsed = time.perf_counter() - t0
            self.finished_ok.emit(keys, values, structure, encoding, elapsed)
        except Exception as exc:
            self.failed.emit(str(exc))


class FileSaveWorker(QThread):
    progress = Signal(int)
    finished_ok = Signal(str, float)
    failed = Signal(str)

    def __init__(
        self,
        file_path: str,
        keys: List[str],
        values: List[str],
        structure: List[Tuple[str, object]],
        keep_raw_lines: bool = True,
    ):
        super().__init__()
        self.file_path = file_path
        self.keys = keys
        self.values = values
        self.structure = structure
        self.keep_raw_lines = keep_raw_lines

    def run(self):
        t0 = time.perf_counter()
        try:
            tmp_path = self.file_path + ".tmp_saving"
            total = max(len(self.structure) if self.keep_raw_lines else len(self.keys), 1)
            last_pct = -1

            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                if self.keep_raw_lines and self.structure:
                    for i, (kind, payload) in enumerate(self.structure):
                        if kind == "entry":
                            idx = payload
                            f.write(f"{self.keys[idx]}={self.values[idx]}\n")
                        else:
                            f.write(f"{payload}\n")
                        if i % 30000 == 0:
                            pct = min(99, int(i * 100 / total))
                            if pct != last_pct:
                                last_pct = pct
                                self.progress.emit(pct)
                else:
                    for i, (k, v) in enumerate(zip(self.keys, self.values)):
                        f.write(f"{k}={v}\n")
                        if i % 30000 == 0:
                            pct = min(99, int(i * 100 / total))
                            if pct != last_pct:
                                last_pct = pct
                                self.progress.emit(pct)

            os.replace(tmp_path, self.file_path)
            self.progress.emit(100)
            elapsed = time.perf_counter() - t0
            self.finished_ok.emit(self.file_path, elapsed)
        except Exception as exc:
            self.failed.emit(str(exc))


class SearchWorker(QThread):
    finished_ok = Signal(object, float)

    def __init__(
        self,
        keys: List[str],
        values: List[str],
        query: str,
        scope: str,
        case_sensitive: bool,
        use_regex: bool,
    ):
        super().__init__()
        self.keys = keys
        self.values = values
        self.query = query
        self.scope = scope
        self.case_sensitive = case_sensitive
        self.use_regex = use_regex

    def run(self):
        t0 = time.perf_counter()
        q = self.query.strip()

        if self.scope == "empty":
            res = [i for i, v in enumerate(self.values) if not v]
            self.finished_ok.emit(res, time.perf_counter() - t0)
            return

        if self.scope == "duplicates":
            counts = {}
            for k in self.keys:
                counts[k] = counts.get(k, 0) + 1
            res = [i for i, k in enumerate(self.keys) if counts[k] > 1]
            self.finished_ok.emit(res, time.perf_counter() - t0)
            return

        if not q:
            self.finished_ok.emit(None, 0.0)
            return

        if self.use_regex:
            flags = 0 if self.case_sensitive else re.IGNORECASE
            try:
                pattern = re.compile(q, flags)
            except re.error:
                self.finished_ok.emit([], 0.0)
                return

            if self.scope == "key":
                res = [i for i, k in enumerate(self.keys) if pattern.search(k)]
            elif self.scope == "value":
                res = [i for i, v in enumerate(self.values) if pattern.search(v)]
            else:
                res = [
                    i
                    for i, (k, v) in enumerate(zip(self.keys, self.values))
                    if pattern.search(k) or pattern.search(v)
                ]
        else:
            if not self.case_sensitive:
                q_low = q.lower()
                if self.scope == "key":
                    res = [i for i, k in enumerate(self.keys) if q_low in k.lower()]
                elif self.scope == "value":
                    res = [i for i, v in enumerate(self.values) if q_low in v.lower()]
                else:
                    res = [
                        i
                        for i, (k, v) in enumerate(zip(self.keys, self.values))
                        if q_low in k.lower() or q_low in v.lower()
                    ]
            else:
                if self.scope == "key":
                    res = [i for i, k in enumerate(self.keys) if q in k]
                elif self.scope == "value":
                    res = [i for i, v in enumerate(self.values) if q in v]
                else:
                    res = [
                        i
                        for i, (k, v) in enumerate(zip(self.keys, self.values))
                        if q in k or q in v
                    ]

        self.finished_ok.emit(res, time.perf_counter() - t0)


class TranslateSingleWorker(QThread):
    result_ready = Signal(str, str, bool)  # engine_key, text_or_err, is_ok

    def __init__(self, translator: TranslatorService, text: str, engines: List[str]):
        super().__init__()
        self.translator = translator
        self.text = text
        self.engines = engines

    def _run_one(self, engine: str) -> Tuple[str, str, bool]:
        try:
            if engine == "google":
                return engine, self.translator.translate_google(self.text), True
            if engine == "bing":
                return engine, self.translator.translate_bing(self.text), True
            if engine == "dichngay_vp":
                return engine, self.translator.translate_dichngay(self.text), True
            return engine, "Engine không hỗ trợ.", False
        except Exception as exc:
            return engine, str(exc), False

    def run(self):
        with ThreadPoolExecutor(max_workers=len(self.engines) or 1) as pool:
            futures = [pool.submit(self._run_one, eng) for eng in self.engines]
            for fut in futures:
                if self.isInterruptionRequested():
                    return
                eng, msg, ok = fut.result()
                self.result_ready.emit(eng, msg, ok)


# ==============================================================================
# CÁC DIALOG HỖ TRỢ
# ==============================================================================

class AddEntryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm dòng mới")
        self.resize(480, 260)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("Ví dụ: 重樱")
        form.addRow("Từ gốc:", self.key_edit)

        self.val_edit = QTextEdit()
        self.val_edit.setPlaceholderText(
            "Nhập nghĩa dịch (có thể nhập nhiều nghĩa cách nhau bởi ¦, / hoặc | hoặc xuống dòng)"
        )
        self.val_edit.setMaximumHeight(90)
        form.addRow("Nghĩa dịch:", self.val_edit)

        self.sep_combo = QComboBox()
        self.sep_combo.addItems(list(MEANING_SEPARATORS))
        form.addRow("Dấu phân cách (khi xuống dòng):", self.sep_combo)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self):
        if not self.key_edit.text().strip():
            QMessageBox.warning(self, "Thiếu dữ liệu", "Vui lòng nhập Từ gốc.")
            return
        self.accept()

    def get_data(self) -> Tuple[str, str]:
        key = self.key_edit.text().strip()
        raw_val = self.val_edit.toPlainText().strip()
        sep = self.sep_combo.currentText()
        if "\n" in raw_val:
            lines = [ln.strip() for ln in raw_val.splitlines() if ln.strip()]
            val = sep.join(lines)
        else:
            val = raw_val
        return key, val


class SettingsDialog(QDialog):
    def __init__(self, config: TranslatorConfig, keep_raw_lines: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt Dịch thuật & Lưu file")
        self.resize(560, 280)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.src_edit = QLineEdit(config.source_lang)
        self.src_edit.setPlaceholderText("zh-CN, zh-TW, ja, en, auto...")
        form.addRow("Ngôn ngữ nguồn (Google/Bing):", self.src_edit)

        self.tgt_edit = QLineEdit(config.target_lang)
        self.tgt_edit.setPlaceholderText("vi, en...")
        form.addRow("Ngôn ngữ đích:", self.tgt_edit)

        self.cookie_edit = QLineEdit(config.dichngay_cookie)
        self.cookie_edit.setPlaceholderText(
            "Dán Cookie trình duyệt (cf_clearance=...) nếu dichngay.com bị Cloudflare chặn"
        )
        form.addRow("Cookie dichngay.com:", self.cookie_edit)

        self.ua_edit = QLineEdit(config.user_agent)
        form.addRow("User-Agent:", self.ua_edit)

        self.keep_raw_cb = QCheckBox(
            "Giữ nguyên dòng trống / tiêu đề Markdown (#) khi lưu file"
        )
        self.keep_raw_cb.setChecked(keep_raw_lines)
        form.addRow("Lưu file:", self.keep_raw_cb)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def apply_to(self, config: TranslatorConfig) -> bool:
        config.source_lang = self.src_edit.text().strip() or "auto"
        config.target_lang = self.tgt_edit.text().strip() or "vi"
        config.dichngay_cookie = self.cookie_edit.text().strip()
        config.user_agent = self.ua_edit.text().strip() or config.user_agent
        return self.keep_raw_cb.isChecked()


# ==============================================================================
# CỬA SỔ CHÍNH
# ==============================================================================

class RegexHelpDialog(QDialog):
    """Bảng hướng dẫn các quy tắc Regex áp dụng trong Dict Editor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hướng dẫn Regex — Dict Editor")
        self.resize(760, 480)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "Khi bật tùy chọn <b>Regex</b> trên thanh tìm kiếm, ứng dụng sử dụng bộ lọc Python Regular Expression. "
            "Bật thêm <b>Phân biệt hoa/thường</b> nếu muốn khớp chính xác chữ hoa/thường."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        rules = [
            ("^abc", "Khớp chuỗi bắt đầu bằng 'abc'", "^Thiên -> Thiên Đạo, Thiên Địa"),
            ("abc$", "Khớp chuỗi kết thúc bằng 'abc'", "tông$ -> Thanh Vân tông, Kiếm tông"),
            (".", "Khớp 1 ký tự bất kỳ (trừ xuống dòng)", "Thiên.Đạo -> Thiên Chi Đạo"),
            (".*", "Khớp 0 hoặc nhiều ký tự bất kỳ", "^Lâm.*kiếm -> Lâm Phong kiếm pháp"),
            (".+", "Khớp 1 hoặc nhiều ký tự bất kỳ", "đại.+sư -> đại tông sư"),
            ("a|b", "Khớp 'a' HOẶC 'b'", "kiếm|đao -> khớp từ chứa kiếm hoặc đao"),
            ("[abc]", "Khớp 1 ký tự nằm trong ngoặc", "[123] -> chứa số 1, 2 hoặc 3"),
            ("[^abc]", "Khớp 1 ký tự KHÔNG nằm trong ngoặc", "^[^\x00-\x7F]+$ -> chỉ chứa ký tự ngoài ASCII"),
            ("\d / \w / \s", "Số (0-9) / Chữ-số / Khoảng trắng", "\d+ -> dòng có chứa số"),
            ("{m,n}", "Lặp lại từ m đến n lần", "^.{2}$ -> từ có đúng 2 ký tự"),
            ("\\ / \| \¦ \.", "Thoát ký tự đặc biệt khi tìm đúng ký tự đó", "\¦ -> tìm dòng có chứa dấu ¦"),
            ("(?=...)", "Lookahead: có cụm theo sau nhưng không ăn vào match", "^(?=.*Thiên)(?=.*Đạo).* -> chứa cả Thiên và Đạo"),
        ]

        tbl = QTableWidget(len(rules), 3)
        tbl.setHorizontalHeaderLabels(["Cú pháp", "Ý nghĩa", "Ví dụ áp dụng"])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectRows)
        tbl.setAlternatingRowColors(True)
        for r_i, (pat, desc, ex) in enumerate(rules):
            tbl.setItem(r_i, 0, QTableWidgetItem(pat))
            tbl.setItem(r_i, 1, QTableWidgetItem(desc))
            tbl.setItem(r_i, 2, QTableWidgetItem(ex))

        hdr = tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        layout.addWidget(tbl)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)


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
        self.setWindowTitle("Từ Điển & VietPhrase Editor (1M+ dòng)")
        self.resize(1320, 820)

        self.current_file: Optional[str] = None
        self.current_real_idx: int = -1
        self._font_size: int = 15  # Mặc định 15px (tăng +2px so với 10pt ~13px)
        self.keep_raw_lines: bool = True
        self.last_dir: str = ""
        self._settings_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "dict_editor_settings.json"
        )
        self.config = TranslatorConfig()
        self._theme: str = "dark"
        self._load_settings()
        self.translator = TranslatorService(self.config)
        self.hanviet = HanVietLookup()
        self.model = DictionaryTableModel(self)
        self.model.dataModified.connect(self._update_window_title)

        self._load_worker: Optional[FileLoadWorker] = None
        self._save_worker: Optional[FileSaveWorker] = None
        self._search_worker: Optional[SearchWorker] = None
        self._trans_worker: Optional[TranslateSingleWorker] = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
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
        self.search_input.setPlaceholderText(
            "Tìm kiếm từ gốc hoặc nghĩa dịch (hỗ trợ 1 triệu+ dòng)..."
        )
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda: self._search_timer.start())

        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Tất cả (Trái & Phải)", "both")
        self.scope_combo.addItem("Chỉ Từ gốc (Trái)", "key")
        self.scope_combo.addItem("Chỉ Nghĩa dịch (Phải)", "value")
        self.scope_combo.addItem("Lọc dòng chưa có nghĩa", "empty")
        self.scope_combo.currentIndexChanged.connect(self._run_search)

        self.case_cb = QCheckBox("Phân biệt hoa/thường")
        self.case_cb.toggled.connect(self._run_search)

        self.regex_cb = QCheckBox("Regex")
        self.regex_cb.toggled.connect(self._run_search)

        self.btn_clear_search = QPushButton("Xóa")
        self.btn_clear_search.setToolTip("Xóa nhanh từ tìm kiếm")
        self.btn_clear_search.setMaximumWidth(55)
        self.btn_clear_search.clicked.connect(self._clear_search)

        self.btn_regex_help = QPushButton("? Regex")
        self.btn_regex_help.setToolTip("Xem bảng quy tắc Regex áp dụng trong ứng dụng")
        self.btn_regex_help.setMaximumWidth(75)
        self.btn_regex_help.clicked.connect(self._show_regex_help)

        search_bar.addWidget(QLabel("Tìm:"))
        search_bar.addWidget(self.search_input, stretch=3)
        search_bar.addWidget(self.btn_clear_search)
        search_bar.addWidget(self.scope_combo, stretch=1)
        search_bar.addWidget(self.case_cb)
        search_bar.addWidget(self.regex_cb)
        search_bar.addWidget(self.btn_regex_help)
        root_layout.addLayout(search_bar)

        # Splitter chính: Bảng bên trái | Panel chi tiết & dịch thuật bên phải
        splitter = QSplitter(Qt.Horizontal)

        # Bảng dữ liệu ảo hóa
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setWordWrap(False)
        self.table.setSortingEnabled(True)

        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.AscendingOrder)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 75)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.resizeSection(1, 240)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 75)

        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        splitter.addWidget(self.table)

        # Panel bên phải
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(8)

        # 1. Nhóm Chỉnh sửa dòng đang chọn
        edit_group = QGroupBox("Chỉnh sửa dòng đang chọn")
        edit_layout = QVBoxLayout(edit_group)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("Từ gốc:"))
        self.detail_key = QLineEdit()
        self.detail_key.textChanged.connect(self._update_hanviet_preview)
        key_row.addWidget(self.detail_key)
        edit_layout.addLayout(key_row)

        # Dòng Phiên âm Hán Việt bên dưới dòng Từ gốc
        hv_row = QHBoxLayout()
        hv_row.addWidget(QLabel("Phiên âm HV:"))
        self.detail_hanviet = QLineEdit()
        self.detail_hanviet.setReadOnly(True)
        self.detail_hanviet.setStyleSheet("color: #2980b9;")
        if not self.hanviet.loaded_path:
            self.detail_hanviet.setPlaceholderText(
                f"Chưa có file {HanVietLookup.FILENAME} cùng thư mục app"
            )
        else:
            self.detail_hanviet.setPlaceholderText("Phiên âm Hán Việt tự động...")
        btn_hv_append = QPushButton("+ Thêm")
        btn_hv_append.setMaximumWidth(65)
        btn_hv_append.clicked.connect(lambda: self._apply_hanviet(replace=False))
        btn_hv_replace = QPushButton("Thay thế")
        btn_hv_replace.setMaximumWidth(75)
        btn_hv_replace.clicked.connect(lambda: self._apply_hanviet(replace=True))
        hv_row.addWidget(self.detail_hanviet, stretch=1)
        hv_row.addWidget(btn_hv_append)
        hv_row.addWidget(btn_hv_replace)
        edit_layout.addLayout(hv_row)

        raw_row = QHBoxLayout()
        raw_row.addWidget(QLabel("Chuỗi nghĩa:"))
        self.detail_raw_val = QLineEdit()
        self.detail_raw_val.setPlaceholderText("Nghĩa 1¦Nghĩa 2¦Nghĩa 3")
        self.detail_raw_val.textEdited.connect(self._sync_list_from_raw)
        raw_row.addWidget(self.detail_raw_val)
        edit_layout.addLayout(raw_row)

        sep_row = QHBoxLayout()
        sep_row.addWidget(QLabel("Danh sách nghĩa tách rời:"))
        sep_row.addStretch()
        sep_row.addWidget(QLabel("Phân cách:"))
        self.detail_sep_combo = QComboBox()
        self.detail_sep_combo.addItems(list(MEANING_SEPARATORS))
        self.detail_sep_combo.setCurrentText("¦")
        self.detail_sep_combo.setMinimumWidth(60)
        self.detail_sep_combo.currentTextChanged.connect(self._on_detail_sep_changed)
        sep_row.addWidget(self.detail_sep_combo)
        edit_layout.addLayout(sep_row)

        self.meaning_list = QListWidget()
        self.meaning_list.setMaximumHeight(150)
        self.meaning_list.itemDoubleClicked.connect(self._edit_meaning_item)
        edit_layout.addWidget(self.meaning_list)

        m_btn_row = QHBoxLayout()
        btn_m_add = QPushButton("+ Thêm nghĩa")
        btn_m_edit = QPushButton("Sửa")
        btn_m_del = QPushButton("Xóa")
        btn_m_up = QPushButton("↑")
        btn_m_down = QPushButton("↓")
        btn_m_up.setMaximumWidth(34)
        btn_m_down.setMaximumWidth(34)

        btn_m_add.clicked.connect(self._add_meaning_item)
        btn_m_edit.clicked.connect(self._edit_meaning_item)
        btn_m_del.clicked.connect(self._delete_meaning_item)
        btn_m_up.clicked.connect(lambda: self._move_meaning_item(-1))
        btn_m_down.clicked.connect(lambda: self._move_meaning_item(1))

        m_btn_row.addWidget(btn_m_add)
        m_btn_row.addWidget(btn_m_edit)
        m_btn_row.addWidget(btn_m_del)
        m_btn_row.addWidget(btn_m_up)
        m_btn_row.addWidget(btn_m_down)
        edit_layout.addLayout(m_btn_row)

        case_btn_row = QHBoxLayout()
        case_specs = [
            ("N1", 1, "Viết hoa chữ cái đầu của từ đầu tiên"),
            ("N2", 2, "Viết hoa chữ cái đầu của 2 từ đầu tiên"),
            ("N3", 3, "Viết hoa chữ cái đầu của 3 từ đầu tiên"),
            ("N4", 4, "Viết hoa chữ cái đầu của 4 từ đầu tiên"),
            ("N^", None, "Viết hoa chữ cái đầu của tất cả các từ"),
            ("nn", 0, "Viết thường tất cả các từ"),
        ]
        for label, cap_n, tip in case_specs:
            btn = QPushButton(label)
            btn.setToolTip(f"{tip} (mặc định áp dụng cho nghĩa đầu tiên nếu chưa chọn)")
            btn.setMinimumWidth(36)
            btn.clicked.connect(lambda _checked=False, n=cap_n: self._apply_meaning_case(n))
            case_btn_row.addWidget(btn)
        edit_layout.addLayout(case_btn_row)

        self.btn_apply_row = QPushButton("Cập nhật dòng này (Ctrl+Enter)")
        self.btn_apply_row.setStyleSheet("font-weight: bold; padding: 5px;")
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

        self.trans_widgets = {}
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

            btn_append = QPushButton("+ Thêm nghĩa")
            btn_append.setMaximumWidth(95)
            btn_append.clicked.connect(
                lambda _, e=eng_key: self._apply_translation(e, replace=False)
            )

            btn_replace = QPushButton("Thay thế")
            btn_replace.setMaximumWidth(75)
            btn_replace.clicked.connect(
                lambda _, e=eng_key: self._apply_translation(e, replace=True)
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
        root_layout.addWidget(splitter, stretch=1)

        # Thanh trạng thái & Progress bar
        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel("Sẵn sàng. Mở file .txt hoặc .md để bắt đầu.")
        self.count_label = QLabel("0 dòng")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(220)
        self.progress_bar.setVisible(False)

        status.addWidget(self.status_label, stretch=1)
        status.addPermanentWidget(self.progress_bar)
        status.addPermanentWidget(self.count_label)

    def _build_menu_and_toolbar(self):
        tb = QToolBar("Thanh công cụ")
        tb.setMovable(False)
        self.addToolBar(tb)

        act_open = QAction("Mở file (.txt/.md)", self)
        act_open.setShortcut(QKeySequence.Open)
        act_open.triggered.connect(self.open_file_dialog)

        act_save = QAction("Lưu", self)
        act_save.setShortcut(QKeySequence.Save)
        act_save.triggered.connect(self.save_file)

        act_save_as = QAction("Lưu thành...", self)
        act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        act_save_as.triggered.connect(self.save_file_as)

        act_add = QAction("+ Thêm dòng", self)
        act_add.setShortcut(QKeySequence("Ctrl+N"))
        act_add.triggered.connect(self.add_row_dialog)

        act_del = QAction("Xóa dòng chọn", self)
        act_del.setShortcut(QKeySequence.Delete)
        act_del.triggered.connect(self.delete_selected_rows)

        act_settings = QAction("Cài đặt", self)
        act_settings.triggered.connect(self.open_settings)

        act_merge_file = QAction("Gộp file", self)
        act_merge_file.setToolTip("Thêm dữ liệu từ file .txt/.md khác vào file đang mở và tự động gộp nghĩa các từ trùng")
        act_merge_file.triggered.connect(self.merge_file_dialog)

        for act in (act_open, act_merge_file, act_save, act_save_as):
            tb.addAction(act)
        tb.addSeparator()
        act_merge_dup = QAction("Gộp trùng từ gốc", self)
        act_merge_dup.triggered.connect(self.merge_duplicate_keys_action)

        act_move_names = QAction("Di chuyển sang Names", self)
        act_move_names.triggered.connect(lambda: self._transfer_selected_to_dict("names", remove_source=True))

        act_move_vp = QAction("Di chuyển sang Vietphrase", self)
        act_move_vp.triggered.connect(lambda: self._transfer_selected_to_dict("vietphrase", remove_source=True))

        act_save_names = QAction("Lưu vào Names", self)
        act_save_names.triggered.connect(lambda: self._transfer_selected_to_dict("names", remove_source=False))

        act_save_vp = QAction("Lưu vào Vietphrase", self)
        act_save_vp.triggered.connect(lambda: self._transfer_selected_to_dict("vietphrase", remove_source=False))

        for act in (act_add, act_del, act_merge_dup):
            tb.addAction(act)
        tb.addSeparator()
        for act in (act_move_names, act_move_vp, act_save_names, act_save_vp):
            tb.addAction(act)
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
        self.font_size_label.setStyleSheet("color: #94a3b8;")

        act_font_inc = QAction("A+", self)
        act_font_inc.setToolTip("Tăng cỡ chữ (Ctrl++)")
        act_font_inc.setShortcut(QKeySequence("Ctrl++"))
        act_font_inc.triggered.connect(lambda: self._change_font_size(1))

        tb.addAction(act_font_dec)
        tb.addWidget(self.font_size_label)
        tb.addAction(act_font_inc)
        tb.addSeparator()

        self.act_toggle_theme = QAction("🌙 Tối", self)
        self.act_toggle_theme.setToolTip("Chuyển đổi chế độ Sáng / Tối")
        self.act_toggle_theme.triggered.connect(self._toggle_theme)
        tb.addAction(self.act_toggle_theme)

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
        for w in [
            self.detail_key,
            self.detail_hanviet,
            self.detail_raw_val,
            self.meaning_list,
            self.search_input,
            *self.trans_widgets.values(),
        ]:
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
                        if isinstance(data.get("timeout"), int):
                            self.config.timeout = max(3, min(60, data["timeout"]))
                        if isinstance(data.get("last_dir"), str):
                            self.last_dir = data["last_dir"]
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
                "timeout": self.config.timeout,
                "last_dir": self.last_dir,
                "window_width": self.width(),
                "window_height": self.height(),
            }
            tmp_path = self._settings_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self._settings_path)
        except Exception:
            pass

    def _save_theme_pref(self, _theme: str):
        self._save_settings()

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
                QLineEdit, QComboBox, QListWidget { background: #14171c; border: 1px solid #334155; border-radius: 4px; padding: 3px 6px; }
                QLineEdit:focus, QComboBox:focus, QListWidget:focus { border: 1px solid #3b82f6; }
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
                QLineEdit, QComboBox, QListWidget { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 3px 6px; }
                QLineEdit:focus, QComboBox:focus, QListWidget:focus { border: 1px solid #2563eb; }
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

    def _setup_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search_input.setFocus)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._apply_detail_to_model)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._apply_detail_to_model)

    def _update_window_title(self):
        name = os.path.basename(self.current_file) if self.current_file else "Chưa mở file"
        star = " *" if self.model.modified else ""
        self.setWindowTitle(f"{name}{star} - Từ Điển & VietPhrase Editor")
        total = len(self.model.keys)
        shown = self.model.rowCount()
        if self.model.filtered_indices is not None:
            self.count_label.setText(f"Hiển thị {shown:,} / {total:,} dòng")
        else:
            self.count_label.setText(f"{total:,} dòng")

    # ------------------------------------------------------------------
    # MỞ & LƯU FILE (.TXT / .MD)
    # ------------------------------------------------------------------
    def _confirm_discard_changes(self) -> bool:
        if not self.model.modified:
            return True
        ans = QMessageBox.question(
            self,
            "Chưa lưu thay đổi",
            "File hiện tại có thay đổi chưa lưu. Bạn có muốn tiếp tục không?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return ans == QMessageBox.Yes

    def open_file_dialog(self):
        if not self._confirm_discard_changes():
            return
        start_dir = self.last_dir if (self.last_dir and os.path.isdir(self.last_dir)) else get_word_data_dir()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Mở file từ điển",
            start_dir,
            "Text & Markdown (*.txt *.md);;Text files (*.txt);;Markdown (*.md);;All files (*.*)",
        )
        if path:
            self.load_file(path)

    def merge_file_dialog(self):
        start_dir = self.last_dir if (self.last_dir and os.path.isdir(self.last_dir)) else get_word_data_dir()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file từ điển để gộp vào file hiện tại",
            start_dir,
            "Text & Markdown (*.txt *.md);;Text files (*.txt);;Markdown (*.md);;All files (*.*)",
        )
        if not path:
            return
        try:
            key_to_idx: Dict[str, int] = {k: i for i, k in enumerate(self.model.keys)}
            added = 0
            merged = 0
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                for raw in f:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    if not k:
                        continue
                    if k in key_to_idx:
                        idx = key_to_idx[k]
                        old_v = self.model.values[idx]
                        old_parts, old_sep = split_meanings(old_v)
                        new_parts, new_sep = split_meanings(v)
                        combined = list(old_parts)
                        seen = set(old_parts)
                        changed = False
                        for p in new_parts:
                            if p not in seen:
                                seen.add(p)
                                combined.append(p)
                                changed = True
                        if changed:
                            sep = old_sep if old_v else new_sep
                            self.model.update_entry(idx, k, join_meanings(combined, sep))
                            merged += 1
                    else:
                        new_idx = self.model.add_entry(k, v)
                        key_to_idx[k] = new_idx
                        added += 1
            self._update_window_title()
            self._run_search()
            self.status_label.setText(f"Đã gộp file: thêm {added:,} từ mới, gộp nghĩa {merged:,} từ trùng.")
            QMessageBox.information(
                self,
                "Hoàn tất gộp file",
                f"Đã gộp từ file:\n{os.path.basename(path)}\n\n• Thêm mới: {added:,} từ\n• Gộp nghĩa từ trùng: {merged:,} từ",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Lỗi gộp file", str(exc))

    def load_file(self, path: str):
        if self._load_worker and self._load_worker.isRunning():
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Đang nạp file: {os.path.basename(path)}...")

        self._load_worker = FileLoadWorker(path)
        self._load_worker.progress.connect(self.progress_bar.setValue)
        self._load_worker.finished_ok.connect(
            lambda keys, vals, struct, enc, sec: self._on_file_loaded(
                path, keys, vals, struct, enc, sec
            )
        )
        self._load_worker.failed.connect(self._on_file_error)
        self._load_worker.start()

    def _on_file_loaded(self, path, keys, values, structure, encoding, elapsed):
        self.progress_bar.setVisible(False)
        self.current_file = path
        self.last_dir = os.path.dirname(os.path.abspath(path))
        self._save_settings()
        self.current_real_idx = -1
        self.search_input.clear()
        self.model.load_data(keys, values, structure)
        self.table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        self._update_window_title()
        self.status_label.setText(
            f"Đã nạp {len(keys):,} mục ({encoding}) trong {elapsed:.2f}s"
        )

    def _on_file_error(self, err: str):
        self.progress_bar.setVisible(False)
        self.status_label.setText("Lỗi thao tác file.")
        QMessageBox.critical(self, "Lỗi", f"Không thể xử lý file:\n{err}")

    def save_file(self):
        if not self.current_file:
            self.save_file_as()
            return
        self._start_save(self.current_file)

    def save_file_as(self):
        default_name = self.current_file or os.path.join(get_word_data_dir(), "dictionary.txt")
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Lưu file từ điển",
            default_name,
            "Text files (*.txt);;Markdown files (*.md);;All files (*.*)",
        )
        if not path:
            return
        if "." not in os.path.basename(path):
            path += ".md" if "*.md" in selected_filter else ".txt"
        self._start_save(path)

    def _start_save(self, path: str):
        if self._save_worker and self._save_worker.isRunning():
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Đang lưu ra {os.path.basename(path)}...")

        self._save_worker = FileSaveWorker(
            path,
            self.model.keys,
            self.model.values,
            self.model.structure,
            keep_raw_lines=self.keep_raw_lines,
        )
        self._save_worker.progress.connect(self.progress_bar.setValue)
        self._save_worker.finished_ok.connect(self._on_file_saved)
        self._save_worker.failed.connect(self._on_file_error)
        self._save_worker.start()

    def _on_file_saved(self, path: str, elapsed: float):
        self.progress_bar.setVisible(False)
        self.current_file = path
        self.model.modified = False
        self._update_window_title()
        self.status_label.setText(
            f"Đã lưu {len(self.model.keys):,} mục ra {os.path.basename(path)} ({elapsed:.2f}s)"
        )

    # ------------------------------------------------------------------
    # TÌM KIẾM & LỌC
    # ------------------------------------------------------------------
    def _clear_search(self):
        self.search_input.clear()
        self._run_search()
        self.search_input.setFocus()

    def _show_regex_help(self):
        dlg = RegexHelpDialog(self)
        dlg.exec()

    def _show_table_context_menu(self, pos):
        menu = QMenu(self)
        menu.addAction("Thêm dòng", self.add_row_dialog)
        menu.addAction("Xóa dòng", self.delete_selected_rows)
        menu.addSeparator()
        menu.addAction(
            "Di chuyển sang Names",
            lambda: self._transfer_selected_to_dict("names", remove_source=True),
        )
        menu.addAction(
            "Di chuyển sang Vietphrase",
            lambda: self._transfer_selected_to_dict("vietphrase", remove_source=True),
        )
        menu.addAction(
            "Lưu vào Names",
            lambda: self._transfer_selected_to_dict("names", remove_source=False),
        )
        menu.addAction(
            "Lưu vào Vietphrase",
            lambda: self._transfer_selected_to_dict("vietphrase", remove_source=False),
        )
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _resolve_worddata_target(self, target_kind: str) -> Optional[str]:
        wd = get_word_data_dir()
        if target_kind == "names":
            candidates = ("Names.txt", "Names.md")
            title = "Chọn file Names đích"
            default_name = "Names.txt"
        else:
            candidates = ("Vietphrase.txt", "VietPhrase.txt", "Vietphrase.md", "VietPhrase.md")
            title = "Chọn file Vietphrase đích"
            default_name = "Vietphrase.txt"

        for fn in candidates:
            cand = os.path.join(wd, fn)
            if os.path.isfile(cand):
                return cand

        picked, _ = QFileDialog.getSaveFileName(
            self,
            title,
            os.path.join(wd, default_name),
            "Text files (*.txt);;Markdown files (*.md);;All files (*.*)",
        )
        return picked or None

    def _transfer_selected_to_dict(self, target_kind: str, remove_source: bool):
        selected_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if not selected_rows:
            QMessageBox.information(self, "Chưa chọn dòng", "Vui lòng chọn ít nhất 1 dòng trong bảng.")
            return

        pairs = []
        for v_row in selected_rows:
            r_idx = self.model.real_index(v_row)
            if len(selected_rows) == 1 and r_idx == self.current_real_idx:
                k = self.detail_key.text().strip()
                v = self.detail_raw_val.text().strip()
            else:
                k = self.model.keys[r_idx].strip()
                v = self.model.values[r_idx].strip()
            if k:
                pairs.append((k, v))

        if not pairs:
            QMessageBox.warning(self, "Không hợp lệ", "Không có từ gốc hợp lệ để chuyển/lưu.")
            return

        target_path = self._resolve_worddata_target(target_kind)
        if not target_path:
            return

        if self.current_file and os.path.abspath(target_path) == os.path.abspath(self.current_file):
            QMessageBox.warning(
                self,
                "Trùng file đang mở",
                f"File đích trùng với file bạn đang mở ({os.path.basename(target_path)}).",
            )
            return

        try:
            lines = []
            if os.path.isfile(target_path):
                enc = detect_encoding(target_path)
                with open(target_path, "r", encoding=enc, errors="replace") as f:
                    lines = f.read().splitlines()

            key_to_line_idx = {}
            for i, ln in enumerate(lines):
                s = ln.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k_existing = s.split("=", 1)[0].strip()
                if k_existing and k_existing not in key_to_line_idx:
                    key_to_line_idx[k_existing] = i

            added = 0
            updated = 0
            for k, v in pairs:
                if k in key_to_line_idx:
                    li = key_to_line_idx[k]
                    old_val = lines[li].split("=", 1)[1].strip()
                    parts, sep = split_meanings(old_val)
                    new_parts, new_sep = split_meanings(v)
                    if not parts and new_sep:
                        sep = new_sep
                    changed = False
                    for p in new_parts:
                        if p not in parts:
                            parts.append(p)
                            changed = True
                    if changed:
                        lines[li] = f"{k}={join_meanings(parts, sep)}"
                        updated += 1
                else:
                    key_to_line_idx[k] = len(lines)
                    lines.append(f"{k}={v}")
                    added += 1

            os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
            with open(target_path, "w", encoding="utf-8", errors="replace") as f:
                f.write("\n".join(lines) + ("\n" if lines else ""))

            if remove_source:
                self.model.delete_entries(selected_rows)
                self.current_real_idx = -1
                self.detail_key.clear()
                self.detail_hanviet.clear()
                self.detail_raw_val.clear()
                self.meaning_list.clear()
                self._clear_translation_outputs()
                self._update_window_title()

            action_name = "Di chuyển" if remove_source else "Lưu"
            self.status_label.setText(
                f"Đã {action_name.lower()} vào {os.path.basename(target_path)}: +{added} mới, {updated} cập nhật."
            )
            QMessageBox.information(
                self,
                f"{action_name} thành công",
                f"Đích: {target_path}\n- Thêm mới: {added} mục\n- Gộp/cập nhật: {updated} mục"
                + (f"\n- Đã xóa {len(selected_rows)} dòng khỏi bảng hiện tại." if remove_source else ""),
            )
        except Exception as exc:
            QMessageBox.critical(self, "Lỗi ghi file", f"Không thể ghi vào {target_path}:\n{exc}")

    def _run_search(self):
        if self._search_worker and self._search_worker.isRunning():
            self._search_worker.requestInterruption()
            self._search_worker.wait(100)

        query = self.search_input.text()
        scope = self.scope_combo.currentData()
        if not query.strip() and scope != "empty":
            self.model.apply_filter(None)
            self._update_window_title()
            return

        self.status_label.setText("Đang lọc dữ liệu...")
        self._search_worker = SearchWorker(
            self.model.keys,
            self.model.values,
            query,
            scope,
            self.case_cb.isChecked(),
            self.regex_cb.isChecked(),
        )
        self._search_worker.finished_ok.connect(self._on_search_done)
        self._search_worker.start()

    def _on_search_done(self, filtered, elapsed: float):
        self.search_input.mark_search_completed()
        self.model.apply_filter(filtered)
        self._update_window_title()
        if filtered is None:
            self.status_label.setText("Hiển thị toàn bộ dữ liệu.")
        else:
            self.status_label.setText(
                f"Tìm thấy {len(filtered):,} kết quả trong {elapsed:.2f}s"
            )

    # ------------------------------------------------------------------
    # THÊM / SỬA / XÓA DÒNG & CHI TIẾT NGHĨA & PHIÊN ÂM HÁN VIỆT
    # ------------------------------------------------------------------
    def add_row_dialog(self):
        dlg = AddEntryDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        key, val = dlg.get_data()

        if key in self.model.keys:
            existing_idx = self.model.keys.index(key)
            ans = QMessageBox.question(
                self,
                "Trùng từ gốc",
                f"Từ '{key}' đã tồn tại với nghĩa:\n{self.model.values[existing_idx]}\n\n"
                "Bạn có muốn gộp thêm nghĩa mới vào dòng đã có không?\n"
                "(Chọn No để vẫn thêm dòng mới riêng biệt)",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            )
            if ans == QMessageBox.Cancel:
                return
            if ans == QMessageBox.Yes:
                parts, sep = split_meanings(self.model.values[existing_idx])
                new_parts, _ = split_meanings(val)
                for p in new_parts:
                    if p not in parts:
                        parts.append(p)
                self.model.update_entry(existing_idx, key, join_meanings(parts, sep))
                self.status_label.setText(f"Đã gộp nghĩa vào '{key}'.")
                return

        r_idx = self.model.add_entry(key, val)
        self._update_window_title()
        v_row = self.model.rowCount() - 1
        if v_row >= 0:
            self.table.selectRow(v_row)
            self.table.scrollTo(self.model.index(v_row, 0))
        self.status_label.setText(f"Đã thêm dòng mới (#{r_idx + 1}): {key}")

    def merge_duplicate_keys_action(self):
        if not self.model.keys:
            return
        seen = set()
        dup_keys = set()
        dup_rows = 0
        for k in self.model.keys:
            if k in seen:
                dup_keys.add(k)
                dup_rows += 1
            else:
                seen.add(k)

        if dup_rows == 0:
            QMessageBox.information(
                self,
                "Không có trùng lặp",
                "Không tìm thấy dòng nào bị trùng Từ gốc trong từ điển hiện tại.",
            )
            return

        ans = QMessageBox.question(
            self,
            "Gộp dòng trùng từ gốc",
            f"Tìm thấy {len(dup_keys):,} từ gốc bị trùng (tổng cộng {dup_rows:,} dòng dư).\n\n"
            "Bạn có muốn gộp các nghĩa dịch (loại bỏ nghĩa trùng) vào dòng đầu tiên và xóa các dòng trùng phía sau không?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return

        groups, removed = self.model.merge_duplicate_keys()
        self.current_real_idx = -1
        if self.search_input.text().strip() or self.scope_combo.currentData() == "empty":
            self._run_search()
        elif self.model.sort_col != 0 or self.model.sort_order != Qt.AscendingOrder:
            self.model.sort(self.model.sort_col, self.model.sort_order)
        self._update_window_title()
        self.status_label.setText(
            f"Đã gộp {groups:,} từ gốc trùng (xóa {removed:,} dòng dư)."
        )

    def delete_selected_rows(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return
        rows = [idx.row() for idx in selected]
        if len(rows) > 1:
            ans = QMessageBox.question(
                self,
                "Xác nhận xóa",
                f"Bạn có chắc muốn xóa {len(rows):,} dòng đã chọn?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self.model.delete_entries(rows)
        self.current_real_idx = -1
        self.detail_key.clear()
        self.detail_hanviet.clear()
        self.detail_raw_val.clear()
        self.meaning_list.clear()
        self._clear_translation_outputs()
        self._update_window_title()
        self.status_label.setText(f"Đã xóa {len(rows):,} dòng.")

    def _clear_translation_outputs(self):
        for w in self.trans_widgets.values():
            w.clear()

    def _on_selection_changed(self):
        self._clear_translation_outputs()
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self.current_real_idx = -1
            return
        v_row = selected[0].row()
        r_idx = self.model.real_index(v_row)
        self.current_real_idx = r_idx

        key = self.model.keys[r_idx]
        val = self.model.values[r_idx]
        self.detail_key.setText(key)
        self.detail_raw_val.setText(val)
        self._populate_meaning_list(val)

    def _update_hanviet_preview(self, text: str):
        if not self.hanviet.loaded_path:
            self.hanviet.reload()
        if not self.hanviet.loaded_path:
            self.detail_hanviet.clear()
            return
        self.detail_hanviet.setText(self.hanviet.convert(text.strip()))

    def _apply_hanviet(self, replace: bool):
        text = self.detail_hanviet.text().strip()
        if not text:
            return
        self._insert_meaning_text(text, replace=replace)

    def _populate_meaning_list(self, val: str):
        parts, sep = split_meanings(val)
        self.detail_sep_combo.blockSignals(True)
        if sep in MEANING_SEPARATORS:
            self.detail_sep_combo.setCurrentText(sep)
        else:
            self.detail_sep_combo.setCurrentText("¦")
        self.detail_sep_combo.blockSignals(False)

        self.meaning_list.clear()
        for p in parts:
            self.meaning_list.addItem(QListWidgetItem(p))

    def _sync_list_from_raw(self, text: str):
        self._populate_meaning_list(text)

    def _on_detail_sep_changed(self, _new_sep: str):
        self._sync_raw_from_list()

    def _sync_raw_from_list(self):
        parts = [self.meaning_list.item(i).text() for i in range(self.meaning_list.count())]
        sep = self.detail_sep_combo.currentText() or "¦"
        self.detail_raw_val.setText(join_meanings(parts, sep))

    def _add_meaning_item(self):
        text, ok = QInputDialog.getText(self, "Thêm nghĩa", "Nhập nghĩa mới:")
        if ok and text.strip():
            self.meaning_list.addItem(QListWidgetItem(text.strip()))
            self._sync_raw_from_list()

    def _edit_meaning_item(self):
        item = self.meaning_list.currentItem()
        if not item:
            return
        text, ok = QInputDialog.getText(
            self, "Sửa nghĩa", "Nội dung nghĩa:", text=item.text()
        )
        if ok and text.strip():
            item.setText(text.strip())
            self._sync_raw_from_list()

    def _delete_meaning_item(self):
        row = self.meaning_list.currentRow()
        if row >= 0:
            self.meaning_list.takeItem(row)
            self._sync_raw_from_list()

    def _move_meaning_item(self, delta: int):
        row = self.meaning_list.currentRow()
        if row < 0:
            return
        target = row + delta
        if 0 <= target < self.meaning_list.count():
            item = self.meaning_list.takeItem(row)
            self.meaning_list.insertItem(target, item)
            self.meaning_list.setCurrentRow(target)
            self._sync_raw_from_list()

    def _apply_meaning_case(self, cap_words: Optional[int]):
        count = self.meaning_list.count()
        if count == 0:
            raw = self.detail_raw_val.text().strip()
            if not raw:
                return
            self._populate_meaning_list(raw)
            count = self.meaning_list.count()
            if count == 0:
                return

        selected = self.meaning_list.selectedItems()
        targets = selected if selected else [self.meaning_list.item(0)]
        for item in targets:
            if item is not None:
                item.setText(format_meaning_case(item.text(), cap_words))
        self._sync_raw_from_list()

    def _apply_detail_to_model(self):
        if self.current_real_idx < 0:
            return
        key = self.detail_key.text().strip()
        if not key:
            QMessageBox.warning(self, "Lỗi", "Từ gốc không được để trống.")
            return
        val = self.detail_raw_val.text().strip()
        self.model.update_entry(self.current_real_idx, key, val)
        self._update_window_title()
        self.status_label.setText(f"Đã cập nhật dòng #{self.current_real_idx + 1}.")

    def _insert_meaning_text(self, text: str, replace: bool):
        if self.current_real_idx < 0:
            return
        if replace or not self.detail_raw_val.text().strip():
            self.detail_raw_val.setText(text)
            self._populate_meaning_list(text)
        else:
            parts = [
                self.meaning_list.item(i).text()
                for i in range(self.meaning_list.count())
            ]
            if text not in parts:
                parts.append(text)
            sep = self.detail_sep_combo.currentText() or "¦"
            joined = join_meanings(parts, sep)
            self.detail_raw_val.setText(joined)
            self._populate_meaning_list(joined)

        self._apply_detail_to_model()

    # ------------------------------------------------------------------
    # DỊCH THUẬT
    # ------------------------------------------------------------------
    def _translate_current(self, engines: List[str]):
        text = self.detail_key.text().strip()
        if not text:
            QMessageBox.information(
                self, "Chưa có từ gốc", "Hãy chọn một dòng hoặc nhập Từ gốc trước khi dịch."
            )
            return

        for eng in engines:
            if eng in self.trans_widgets:
                self.trans_widgets[eng].setText("Đang dịch...")

        self._trans_worker = TranslateSingleWorker(self.translator, text, engines)
        self._trans_worker.result_ready.connect(self._on_single_trans_result)
        self._trans_worker.start()

    def _on_single_trans_result(self, eng: str, msg: str, ok: bool):
        widget = self.trans_widgets.get(eng)
        if not widget:
            return
        if ok:
            widget.setStyleSheet("")
            widget.setText(msg)
        else:
            widget.setStyleSheet("color: #c0392b;")
            widget.setText(f"[Lỗi] {msg}")

    def _apply_translation(self, eng: str, replace: bool):
        widget = self.trans_widgets.get(eng)
        if not widget:
            return
        text = widget.text().strip()
        if not text or text == "Đang dịch..." or text.startswith("[Lỗi]"):
            return
        self._insert_meaning_text(text, replace=replace)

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
    _init_font = QFont("Segoe UI")
    _init_font.setPixelSize(15)
    app.setFont(_init_font)

    win = MainWindow()
    win.show()

    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        win.load_file(sys.argv[1])

    sys.exit(app.exec())


if __name__ == "__main__":
    main()