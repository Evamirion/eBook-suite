#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TXT to EPUB Converter (GUI)
Hỗ trợ tự động nhận diện và tách Quyển/Tập, Chương/Hồi, tạo Mục lục (TOC)
cho 5 ngôn ngữ chính: Anh (EN), Việt (VI), Trung (ZH), Nhật (JA), Hàn (KO).
Chỉ sử dụng thư viện chuẩn Python (không cần cài thêm package ngoài).
"""

from __future__ import annotations

import html
import os
import re
import sys
import threading
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple


# ============================================================================
# 1. DATA MODELS
# ============================================================================

@dataclass
class Chapter:
    title: str
    paragraphs: List[str] = field(default_factory=list)
    volume_title: Optional[str] = None
    is_frontmatter: bool = False


@dataclass
class Volume:
    title: str
    chapters: List[Chapter] = field(default_factory=list)


@dataclass
class ParsedBook:
    title: str
    author: str
    language: str
    volumes: List[Volume] = field(default_factory=list)
    standalone_chapters: List[Chapter] = field(default_factory=list)

    @property
    def total_chapters(self) -> int:
        return len(self.standalone_chapters) + sum(len(v.chapters) for v in self.volumes)

    @property
    def total_volumes(self) -> int:
        return len(self.volumes)


# ============================================================================
# 2. ENCODING & LANGUAGE DETECTION
# ============================================================================

SUPPORTED_LANGUAGES = {
    "auto": "Tự động nhận diện (Auto)",
    "vi": "Tiếng Việt (Vietnamese)",
    "en": "Tiếng Anh (English)",
    "zh": "Tiếng Trung (Chinese)",
    "ja": "Tiếng Nhật (Japanese)",
    "ko": "Tiếng Hàn (Korean)",
}

# Thứ tự thử encoding phổ biến cho 5 ngôn ngữ
CANDIDATE_ENCODINGS = [
    "utf-8-sig",
    "utf-8",
    "utf-16",
    "utf-16-le",
    "utf-16-be",
    "gb18030",     # Trung giản thể (bao gồm GBK, GB2312)
    "big5",        # Trung phồn thể
    "cp932",       # Nhật Shift_JIS mở rộng
    "euc-jp",      # Nhật EUC-JP
    "cp949",       # Hàn mở rộng (bao gồm EUC-KR)
    "cp1258",      # Tiếng Việt Windows
    "cp1252",      # Tiếng Anh / Tây Âu
    "latin-1",
]


def read_text_auto_encoding(file_path: str) -> Tuple[str, str]:
    """Đọc file TXT và tự động nhận diện encoding."""
    raw = Path(file_path).read_bytes()

    # Kiểm tra BOM trước
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"

    for enc in CANDIDATE_ENCODINGS:
        try:
            text = raw.decode(enc)
            return text, enc
        except (UnicodeDecodeError, LookupError):
            continue

    return raw.decode("utf-8", errors="replace"), "utf-8 (replace)"


def detect_language(text: str) -> str:
    """Tự động nhận diện ngôn ngữ chính dựa trên mẫu ký tự đầu văn bản."""
    sample = text[:30000]
    if not sample.strip():
        return "en"

    hangul_count = len(re.findall(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]", sample))
    kana_count = len(re.findall(r"[\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF]", sample))
    cjk_count = len(re.findall(r"[\u4E00-\u9FFF\u3400-\u4DBF]", sample))
    vi_diacritics = len(
        re.findall(
            r"[ăâđêôơưĂÂĐÊÔƠƯáàảãạắằẳẵặấầẩẫậéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]",
            sample,
        )
    )

    if hangul_count > 30 and hangul_count >= kana_count:
        return "ko"
    if kana_count > 20:
        return "ja"
    if cjk_count > 50 and vi_diacritics < 10:
        return "zh"
    if vi_diacritics >= 15:
        return "vi"
    return "en"


# ============================================================================
# 3. MULTILINGUAL VOLUME & CHAPTER PATTERNS (EN, VI, ZH, JA, KO)
# ============================================================================

EN_NUM_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)"
)
VI_NUM_WORDS = (
    r"(?:nhất|nhì|hai|ba|tư|bốn|năm|lăm|sáu|bảy|tám|chín|mười|"
    r"một|linh|lẻ|mươi|trăm|ngàn|nghìn|thượng|trung|hạ|cuối)"
)
ROMAN_NUM = r"[IVXLCDM]{1,8}"
CJK_NUM = r"[零〇一二三四五六七八九十百千万兩两0-9０-９]+"

# --- VOLUME / BOOK / PART PATTERNS ---
VOLUME_PATTERNS: List[re.Pattern] = [
    re.compile(
        rf"^(?:Quyển|Tập|Phần|Bộ|Thiên)\s+(?:thứ\s+)?(?:[0-9]+|{ROMAN_NUM}|{VI_NUM_WORDS}(?:\s+{VI_NUM_WORDS})*)\b.*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:Book|Volume|Vol\.?|Part|Act|Section)\s+(?:[0-9]+|{ROMAN_NUM}|{EN_NUM_WORDS}(?:[-\s]+{EN_NUM_WORDS})*)\b.*$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:第\s*{CJK_NUM}\s*[卷巻部冊册篇集]|卷\s*{CJK_NUM}|[上中下前後前后]\s*[卷巻部篇])(?:[\s:：\-—·【\[「『].*)?$"
    ),
    re.compile(
        rf"^[【\[「『]?(?:第\s*{CJK_NUM}\s*[巻部編]|[上中下]\s*巻)(?:[】\]」』]?)(?:[\s:：\-—·].*)?$"
    ),
    re.compile(
        rf"^(?:제\s*[0-9]+\s*[권부편]|[0-9]+\s*권|[상중하]\s*권)(?:[\s:：\-—·].*)?$"
    ),
]

# --- CHAPTER PATTERNS ---
CHAPTER_PATTERNS: List[re.Pattern] = [
    re.compile(
        rf"^(?:Chương|Hồi|Tiết|Mục)\s+(?:thứ\s+)?(?:[0-9]+(?:\.[0-9]+)?|{ROMAN_NUM}|{VI_NUM_WORDS}(?:\s+{VI_NUM_WORDS})*)\b.*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:Lời\s+mở\s+đầu|Lời\s+nói\s+đầu|Lời\s+tác\s+giả|Mở\s+đầu|Giới\s+thiệu|Văn\s+án|Tự\s+truyện|Ngoại\s+truyện|Phiên\s+ngoại|Kết\s+thúc|Lời\s+kết|Vĩ\s+thanh|Phụ\s+lục)(?:\s*[:\-—].*)?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:Chapter|Ch\.?|Episode|Ep\.?)\s+(?:[0-9]+(?:\.[0-9]+)?|{ROMAN_NUM}|{EN_NUM_WORDS}(?:[-\s]+{EN_NUM_WORDS})*)\b.*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:Prologue|Epilogue|Preface|Foreword|Introduction|Afterword|Interlude|Appendix|Extra)(?:\s*[:\-—0-9].*)?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:第\s*{CJK_NUM}\s*[章节回折節幕话話].*|楔子.*|序章.*|序言.*|序幕.*|引言.*|前言.*|后记.*|後記.*|尾声.*|尾聲.*|番外(?:篇)?.*|完本感言.*|完结感言.*)$"
    ),
    re.compile(
        rf"^[【\[「『]?(?:第\s*{CJK_NUM}\s*[話章節回幕]|[0-9０-９]+\s*[話章節]|プロローグ|エピローグ|序章|終章|幕間|あとがき|番外編)(?:[】\]」』]?)(?:[\s:：\-—·].*)?$"
    ),
    re.compile(
        r"^(?:제\s*[0-9]+\s*[장화회절편]|[0-9]+\s*[화장회]|프롤로그|에필로그|서장|종장|외전|작가의\s*말|후기)(?:[\s:：\-—·].*)?$"
    ),
    # Dạng số đứng đầu: 01 紅絲巾, 02 一百零八刀, 001 Tên chương, 1. Title, 12、Title
    re.compile(
        r"^(?:0\d{1,3}|[1-9]\d{0,2})(?:\s*[\.、:：\-—]\s*|\s+)(?![年月日號号點点分秒歲岁斤兩两里裏丈尺寸個个名位人天夜次%％])\S.{0,55}$"
    ),
]


def _clean_heading_candidate(line: str) -> str:
    s = line.strip()
    if s.startswith("#"):
        s = s.lstrip("#").strip()
    return s


def _normalize_title(title: str) -> str:
    """Chuẩn hóa tiêu đề để so sánh trùng lặp (bỏ khoảng trắng thừa & dấu câu trang trí)."""
    return re.sub(r"[\s:：\-—·_]+", "", title).lower()


def is_volume_heading(line: str) -> Optional[str]:
    s = _clean_heading_candidate(line)
    if not s or len(s) > 100:
        return None
    if s.endswith((".", "。", "!", "！", "?", "？")) and len(s) > 35:
        return None
    for pat in VOLUME_PATTERNS:
        if pat.match(s):
            return s
    return None


def is_chapter_heading(line: str) -> Optional[str]:
    s = _clean_heading_candidate(line)
    if not s or len(s) > 120:
        return None
    if s.endswith((",", "，", ";", "；")):
        return None
    if s.endswith((".", "。", "!", "！", "?", "？")) and len(s) > 45:
        return None
    # Tránh nhận nhầm năm (1978, 2020...) hoặc số thập phân (1978.3...)
    if re.match(r"^(?:19|20)\d{2}(?:\.\d+|\s)", s):
        return None
    for pat in CHAPTER_PATTERNS:
        if pat.match(s):
            return s
    return None


# ============================================================================
# 4. TEXT PARSER (TÁCH QUYỂN, TÁCH CHƯƠNG)
# ============================================================================

FRONTMATTER_TITLES = {
    "vi": "Lời mở đầu",
    "en": "Preface",
    "zh": "序言",
    "ja": "はじめに",
    "ko": "머리말",
}

TOC_TITLES = {
    "vi": "Mục lục",
    "en": "Table of Contents",
    "zh": "目录",
    "ja": "目次",
    "ko": "목차",
}



SECTION_BREAK_MARKER = "__EPUB_SEC_BREAK__:"
CENTER_TAG_RE = re.compile(r"<?center>\s*([^<\n]{1,30}?)\s*</center>", re.IGNORECASE)
BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
BLOCK_END_TAG_RE = re.compile(r"</(?:p|div|h[1-6]|li|tr|blockquote)>", re.IGNORECASE)
ANY_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]{0,120}>")


def preprocess_txt_content(text: str) -> str:
    """
    Làm sạch HTML tag còn sót trong TXT và tách các cụm <center>...</center>
    (ví dụ <center>一</center>, <center>五</center>) thành dòng phân đoạn nổi bật.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # Tách <center>...</center> thành dòng riêng với marker đặc biệt
    def _replace_center(match: re.Match) -> str:
        inner = match.group(1).strip()
        if not inner:
            return "\n"
        return f"\n{SECTION_BREAK_MARKER}{inner}\n"

    text = CENTER_TAG_RE.sub(_replace_center, text)

    # Chuyển <br> và thẻ đóng block thành xuống dòng trước khi xóa các HTML tag khác
    text = BR_TAG_RE.sub("\n", text)
    text = BLOCK_END_TAG_RE.sub("\n", text)
    text = ANY_HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    return text


def parse_txt_to_book(
    text: str,
    title: str,
    author: str = "Unknown",
    language: str = "auto",
) -> ParsedBook:
    """Phân tích nội dung TXT thành cấu trúc Quyển (Volumes) và Chương (Chapters)."""
    if language == "auto" or language not in SUPPORTED_LANGUAGES:
        language = detect_language(text)

    text = preprocess_txt_content(text)
    lines = text.split("\n")

    book = ParsedBook(title=title, author=author or "Unknown", language=language)

    current_volume: Optional[Volume] = None
    current_chapter: Optional[Chapter] = None
    buffer_paragraphs: List[str] = []

    def flush_chapter():
        nonlocal current_chapter, buffer_paragraphs
        if current_chapter is not None:
            current_chapter.paragraphs.extend(buffer_paragraphs)
            if current_volume is not None:
                current_volume.chapters.append(current_chapter)
            else:
                book.standalone_chapters.append(current_chapter)
            current_chapter = None
            buffer_paragraphs = []
        elif buffer_paragraphs:
            non_empty = [p for p in buffer_paragraphs if p.strip()]
            if non_empty:
                fm = Chapter(
                    title=FRONTMATTER_TITLES.get(language, "Preface"),
                    paragraphs=non_empty,
                    is_frontmatter=True,
                )
                book.standalone_chapters.append(fm)
            buffer_paragraphs = []

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.startswith(SECTION_BREAK_MARKER):
            sec_label = stripped[len(SECTION_BREAK_MARKER):].strip()
            if sec_label:
                buffer_paragraphs.append(f"{SECTION_BREAK_MARKER}{sec_label}")
            continue

        vol_title = is_volume_heading(stripped)
        if vol_title:
            # Bỏ qua nếu tiêu đề quyển bị lặp ngay liên tiếp khi chưa có nội dung
            if (
                current_volume is not None
                and current_chapter is None
                and not buffer_paragraphs
                and not current_volume.chapters
                and _normalize_title(vol_title) == _normalize_title(current_volume.title)
            ):
                continue
            flush_chapter()
            current_volume = Volume(title=vol_title)
            book.volumes.append(current_volume)
            continue

        chap_title = is_chapter_heading(stripped)
        if chap_title:
            # Nếu tiêu đề chương hiện tại chưa có đoạn văn nào và dòng tiếp theo
            # lặp lại đúng tiêu đề chương đó (rất phổ biến ở truyện TXT tải về),
            # không tách thành chương rỗng thứ 2.
            if (
                current_chapter is not None
                and not current_chapter.paragraphs
                and not buffer_paragraphs
                and _normalize_title(chap_title) == _normalize_title(current_chapter.title)
            ):
                continue

            flush_chapter()
            current_chapter = Chapter(
                title=chap_title,
                volume_title=current_volume.title if current_volume else None,
            )
            continue

        buffer_paragraphs.append(stripped)

    flush_chapter()

    # Loại bỏ các chương rỗng do mục lục thô ở đầu file TXT gây ra
    # (nếu một chuỗi >= 2 chương liên tiếp không có nội dung nào)
    def _filter_empty_chapters(chapters: List[Chapter]) -> List[Chapter]:
        if len(chapters) <= 1:
            return chapters
        has_any_content = any(c.paragraphs for c in chapters)
        if not has_any_content:
            return chapters
        return [c for c in chapters if c.paragraphs]

    book.standalone_chapters = _filter_empty_chapters(book.standalone_chapters)
    for vol in book.volumes:
        vol.chapters = _filter_empty_chapters(vol.chapters)

    # Loại bỏ các quyển rỗng
    book.volumes = [v for v in book.volumes if v.chapters]

    # Nếu không nhận diện được chương nào cả, gom toàn bộ thành 1 chương
    if book.total_chapters == 0:
        all_paras = [ln.strip() for ln in lines if ln.strip()]
        if all_paras:
            book.standalone_chapters.append(
                Chapter(title=title or "Content", paragraphs=all_paras)
            )

    return book


# ============================================================================
# 5. EPUB GENERATOR (EPUB 2 + EPUB 3 HYBRID, TOC.NCX + NAV.XHTML + TOC.XHTML)
# ============================================================================

EPUB_CSS = """\
@charset "UTF-8";
body {
    font-family: "Noto Serif", "Georgia", "Times New Roman", "Songti SC", "SimSun", "Yu Mincho", "Batang", serif;
    line-height: 1.75;
    margin: 5% 6%;
    color: #1f2328;
    font-size: 1.05em;
}
h1.book-title {
    text-align: center;
    font-size: 1.9em;
    margin-top: 2em;
    margin-bottom: 0.4em;
    line-height: 1.3;
}
p.book-author {
    text-align: center;
    font-size: 1.1em;
    color: #555;
    margin-bottom: 2em;
}
h1.volume-title {
    text-align: center;
    font-size: 1.6em;
    margin-top: 2.5em;
    margin-bottom: 1em;
    padding-bottom: 0.4em;
    border-bottom: 1px solid #ccc;
}
h2.chapter-title {
    font-size: 1.35em;
    margin-top: 1.2em;
    margin-bottom: 1em;
    line-height: 1.35;
    color: #111;
    border-bottom: 1px solid #e5e7eb;
    padding-bottom: 0.35em;
}
p {
    margin: 0.65em 0;
    text-indent: 1.5em;
    text-align: justify;
}
p.no-indent {
    text-indent: 0;
}
p.section-break {
    text-indent: 0;
    text-align: center;
    margin: 1.4em 0;
    font-weight: bold;
    color: #555;
    letter-spacing: 0.15em;
}
nav#toc ol, div.toc-list ol {
    list-style-type: none;
    padding-left: 1.2em;
}
nav#toc > ol, div.toc-list > ol {
    padding-left: 0;
}
nav#toc li, div.toc-list li {
    margin: 0.4em 0;
}
a {
    color: #1d4ed8;
    text-decoration: none;
}
"""


def _wrap_xhtml(title: str, lang: str, body_html: str, is_nav: bool = False) -> str:
    nav_ns = ' xmlns:epub="http://www.idpf.org/2007/ops"' if is_nav else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml"{nav_ns} xml:lang="{html.escape(lang)}" lang="{html.escape(lang)}">\n'
        "<head>\n"
        '  <meta charset="utf-8" />\n'
        f"  <title>{html.escape(title)}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="style.css" />\n'
        "</head>\n"
        "<body>\n"
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )


def build_epub(book: ParsedBook, output_path: str) -> str:
    """Tạo file EPUB hoàn chỉnh (hỗ trợ cả EPUB 2 NCX và EPUB 3 Nav + Mục lục HTML)."""
    book_uuid = str(uuid.uuid4())
    toc_label = TOC_TITLES.get(book.language, "Table of Contents")
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest_items: List[Tuple[str, str, str, str]] = [
        ("style", "style.css", "text/css", ""),
        ("ncx", "toc.ncx", "application/x-dtbncx+xml", ""),
        ("nav", "nav.xhtml", "application/xhtml+xml", ' properties="nav"'),
    ]
    spine_ids: List[str] = []
    xhtml_files: dict[str, str] = {}

    title_body = (
        f'<h1 class="book-title">{html.escape(book.title)}</h1>\n'
        f'<p class="book-author">{html.escape(book.author)}</p>'
    )
    xhtml_files["titlepage.xhtml"] = _wrap_xhtml(book.title, book.language, title_body)
    manifest_items.append(("titlepage", "titlepage.xhtml", "application/xhtml+xml", ""))
    spine_ids.append("titlepage")

    manifest_items.append(("tocpage", "toc.xhtml", "application/xhtml+xml", ""))
    spine_ids.append("tocpage")

    toc_tree: List[Tuple[str, str, str, List[Tuple[str, str, str]]]] = []
    chap_counter = 0

    def add_chapter_file(chap: Chapter) -> Tuple[str, str, str]:
        nonlocal chap_counter
        chap_counter += 1
        item_id = f"chap_{chap_counter:04d}"
        filename = f"{item_id}.xhtml"
        para_lines = []
        for p in chap.paragraphs:
            if p.startswith(SECTION_BREAK_MARKER):
                sec_text = p[len(SECTION_BREAK_MARKER):].strip()
                para_lines.append(
                    f'  <p class="section-break">✦ ─── {html.escape(sec_text)} ─── ✦</p>'
                )
            else:
                para_lines.append(f"  <p>{html.escape(p)}</p>")
        paras_html = "\n".join(para_lines)
        body = f'<h2 class="chapter-title">{html.escape(chap.title)}</h2>\n{paras_html}'
        xhtml_files[filename] = _wrap_xhtml(chap.title, book.language, body)
        manifest_items.append((item_id, filename, "application/xhtml+xml", ""))
        spine_ids.append(item_id)
        return item_id, chap.title, filename

    for chap in book.standalone_chapters:
        cid, ctitle, chref = add_chapter_file(chap)
        toc_tree.append((cid, ctitle, chref, []))

    for v_idx, vol in enumerate(book.volumes, start=1):
        vol_id = f"vol_{v_idx:03d}"
        vol_filename = f"{vol_id}.xhtml"
        vol_body = f'<h1 class="volume-title">{html.escape(vol.title)}</h1>'
        xhtml_files[vol_filename] = _wrap_xhtml(vol.title, book.language, vol_body)
        manifest_items.append((vol_id, vol_filename, "application/xhtml+xml", ""))
        spine_ids.append(vol_id)

        children: List[Tuple[str, str, str]] = []
        for chap in vol.chapters:
            cid, ctitle, chref = add_chapter_file(chap)
            children.append((cid, ctitle, chref))
        toc_tree.append((vol_id, vol.title, vol_filename, children))

    nav_li_lines: List[str] = []
    for _, label, href, children in toc_tree:
        if children:
            sub_lines = "\n".join(
                f'          <li><a href="{chref}">{html.escape(clabel)}</a></li>'
                for _, clabel, chref in children
            )
            nav_li_lines.append(
                f'      <li>\n        <a href="{href}">{html.escape(label)}</a>\n'
                f'        <ol>\n{sub_lines}\n        </ol>\n      </li>'
            )
        else:
            nav_li_lines.append(f'      <li><a href="{href}">{html.escape(label)}</a></li>')

    nav_list_html = "<ol>\n" + "\n".join(nav_li_lines) + "\n    </ol>"
    nav_body = (
        f'<nav epub:type="toc" id="toc">\n'
        f'  <h2 class="chapter-title">{html.escape(toc_label)}</h2>\n'
        f"  {nav_list_html}\n"
        f"</nav>"
    )
    xhtml_files["nav.xhtml"] = _wrap_xhtml(toc_label, book.language, nav_body, is_nav=True)

    toc_page_body = (
        f'<div class="toc-list">\n'
        f'  <h2 class="chapter-title">{html.escape(toc_label)}</h2>\n'
        f"  {nav_list_html}\n"
        f"</div>"
    )
    xhtml_files["toc.xhtml"] = _wrap_xhtml(toc_label, book.language, toc_page_body)

    play_order = 0
    nav_points: List[str] = []

    def next_order() -> int:
        nonlocal play_order
        play_order += 1
        return play_order

    o = next_order()
    nav_points.append(
        f'    <navPoint id="navPoint-toc" playOrder="{o}">\n'
        f'      <navLabel><text>{html.escape(toc_label)}</text></navLabel>\n'
        f'      <content src="toc.xhtml" />\n'
        f"    </navPoint>"
    )

    for item_id, label, href, children in toc_tree:
        o = next_order()
        if children:
            child_xml = []
            for cid, clabel, chref in children:
                co = next_order()
                child_xml.append(
                    f'      <navPoint id="navPoint-{cid}" playOrder="{co}">\n'
                    f'        <navLabel><text>{html.escape(clabel)}</text></navLabel>\n'
                    f'        <content src="{chref}" />\n'
                    f"      </navPoint>"
                )
            nav_points.append(
                f'    <navPoint id="navPoint-{item_id}" playOrder="{o}">\n'
                f'      <navLabel><text>{html.escape(label)}</text></navLabel>\n'
                f'      <content src="{href}" />\n'
                + "\n".join(child_xml)
                + "\n    </navPoint>"
            )
        else:
            nav_points.append(
                f'    <navPoint id="navPoint-{item_id}" playOrder="{o}">\n'
                f'      <navLabel><text>{html.escape(label)}</text></navLabel>\n'
                f'      <content src="{href}" />\n'
                f"    </navPoint>"
            )

    depth = 2 if book.volumes else 1
    toc_ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        "  <head>\n"
        f'    <meta name="dtb:uid" content="urn:uuid:{book_uuid}" />\n'
        f'    <meta name="dtb:depth" content="{depth}" />\n'
        '    <meta name="dtb:totalPageCount" content="0" />\n'
        '    <meta name="dtb:maxPageNumber" content="0" />\n'
        "  </head>\n"
        f"  <docTitle><text>{html.escape(book.title)}</text></docTitle>\n"
        "  <navMap>\n"
        + "\n".join(nav_points)
        + "\n  </navMap>\n"
        "</ncx>\n"
    )

    manifest_xml = "\n".join(
        f'    <item id="{iid}" href="{href}" media-type="{mtype}"{props} />'
        for iid, href, mtype, props in manifest_items
    )
    spine_xml = "\n".join(f'    <itemref idref="{sid}" />' for sid in spine_ids)

    content_opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="3.0">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="BookId">urn:uuid:{book_uuid}</dc:identifier>\n'
        f"    <dc:title>{html.escape(book.title)}</dc:title>\n"
        f"    <dc:creator>{html.escape(book.author)}</dc:creator>\n"
        f"    <dc:language>{html.escape(book.language)}</dc:language>\n"
        f'    <meta property="dcterms:modified">{now_iso}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        f"{manifest_xml}\n"
        "  </manifest>\n"
        '  <spine toc="ncx">\n'
        f"{spine_xml}\n"
        "  </spine>\n"
        "</package>\n"
    )

    container_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    with zipfile.ZipFile(output_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", content_opf, compress_type=zipfile.ZIP_DEFLATED)
        for fname, fcontent in xhtml_files.items():
            zf.writestr(f"OEBPS/{fname}", fcontent, compress_type=zipfile.ZIP_DEFLATED)

    return output_path


def convert_txt_to_epub(
    txt_path: str,
    epub_path: str,
    title: Optional[str] = None,
    author: str = "Unknown",
    language: str = "auto",
    log_callback: Optional[Callable[[str], None]] = None,
) -> ParsedBook:
    """Pipeline chuyển đổi hoàn chỉnh từ TXT sang EPUB."""
    def log(msg: str):
        if log_callback:
            log_callback(msg)

    log(f"Đang đọc file: {txt_path}")
    text, enc = read_text_auto_encoding(txt_path)
    log(f"Đã nhận diện bảng mã (encoding): {enc}")

    inferred_title = title.strip() if title and title.strip() else Path(txt_path).stem
    book = parse_txt_to_book(
        text=text,
        title=inferred_title,
        author=author.strip() if author and author.strip() else "Unknown",
        language=language,
    )
    log(
        f"Ngôn ngữ: {book.language.upper()} | "
        f"Quyển: {book.total_volumes} | Chương: {book.total_chapters}"
    )

    build_epub(book, epub_path)
    log(f"Xuất EPUB thành công: {epub_path}")
    return book




def convert_folder_to_epub(
    input_dir: str,
    output_dir: str,
    author: str = "Unknown",
    language: str = "auto",
    recursive: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> Tuple[int, List[Tuple[str, str]]]:
    """Chuyển đổi đồng loạt tất cả file TXT trong thư mục sang EPUB."""
    def log(msg: str):
        if log_callback:
            log_callback(msg)

    in_path = Path(input_dir)
    out_path = Path(output_dir)
    pattern = "**/*.txt" if recursive else "*.txt"
    txt_files = sorted(
        [f for f in in_path.glob(pattern) if f.is_file()],
        key=lambda x: str(x).lower(),
    )

    total = len(txt_files)
    if total == 0:
        raise FileNotFoundError(f"Không tìm thấy file .txt nào trong thư mục: {input_dir}")

    out_path.mkdir(parents=True, exist_ok=True)
    log(f"Tìm thấy {total} file TXT. Bắt đầu chuyển đổi đồng loạt...")

    success_count = 0
    errors: List[Tuple[str, str]] = []

    for idx, txt_file in enumerate(txt_files, start=1):
        rel = txt_file.relative_to(in_path)
        target_epub = (out_path / rel).with_suffix(".epub")
        target_epub.parent.mkdir(parents=True, exist_ok=True)

        log(f"\n[{idx}/{total}] {rel}")
        try:
            book = convert_txt_to_epub(
                txt_path=str(txt_file),
                epub_path=str(target_epub),
                title=txt_file.stem,
                author=author,
                language=language,
                log_callback=log_callback,
            )
            success_count += 1
        except Exception as exc:
            errors.append((str(rel), str(exc)))
            log(f"  -> LỖI: {exc}")

        if progress_callback:
            progress_callback(idx, total)

    return success_count, errors


# ============================================================================
# 6. GUI APPLICATION (TKINTER - 2 Ô CHÍNH: NHẬP TXT & XUẤT/CONVERT EPUB)
# ============================================================================

def _hide_console_on_windows() -> None:
    """Ẩn cửa sổ dòng lệnh (CLI/Console) trên Windows khi chạy giao diện GUI."""
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE = 0
        except Exception:
            pass


def launch_gui() -> None:
    _hide_console_on_windows()
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError as exc:
        raise RuntimeError(
            "Không tìm thấy thư viện tkinter. Trên Linux hãy cài đặt `python3-tk`."
        ) from exc

    root = tk.Tk()
    root.title("TXT → EPUB Converter (EN / VI / ZH / JA / KO)")
    root.geometry("760x560")
    root.minsize(660, 480)

    style = ttk.Style()
    if "clam" in style.theme_names():
        style.theme_use("clam")

    main_frame = ttk.Frame(root, padding=16)
    main_frame.pack(fill=tk.BOTH, expand=True)

    ttk.Label(
        main_frame,
        text="Chuyển đổi TXT sang EPUB (Tự động tách Quyển, Chương & tạo Mục lục)",
        font=("Segoe UI", 12, "bold"),
    ).pack(anchor=tk.W, pady=(0, 12))

    # --- KHUNG 2 Ô CHÍNH ---
    io_frame = ttk.LabelFrame(main_frame, text="Tệp / Thư mục đầu vào & đầu ra", padding=12)
    io_frame.pack(fill=tk.X, pady=(0, 10))
    io_frame.columnconfigure(1, weight=1)

    input_var = tk.StringVar()
    output_var = tk.StringVar()
    title_var = tk.StringVar()
    author_var = tk.StringVar(value="Unknown")
    lang_var = tk.StringVar(value="auto")
    recursive_var = tk.BooleanVar(value=False)

    def browse_txt():
        path = filedialog.askopenfilename(
            title="Chọn file TXT",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if path:
            input_var.set(path)
            p = Path(path)
            output_var.set(str(p.with_suffix(".epub")))
            title_var.set(p.stem)
            title_entry.configure(state=tk.NORMAL)

    def browse_folder():
        folder = filedialog.askdirectory(title="Chọn thư mục chứa các file TXT")
        if folder:
            input_var.set(folder)
            p = Path(folder)
            output_var.set(str(p / "EPUB_Output"))
            title_var.set("(Tự động lấy theo tên từng file TXT)")
            title_entry.configure(state=tk.DISABLED)

    def browse_output():
        in_val = input_var.get().strip()
        if in_val and os.path.isdir(in_val):
            folder = filedialog.askdirectory(title="Chọn thư mục lưu các file EPUB")
            if folder:
                output_var.set(folder)
        else:
            initial_name = Path(in_val).stem + ".epub" if in_val else "output.epub"
            path = filedialog.asksaveasfilename(
                title="Lưu file EPUB",
                defaultextension=".epub",
                initialfile=initial_name,
                filetypes=[("EPUB files", "*.epub"), ("All files", "*.*")],
            )
            if path:
                output_var.set(path)

    # Ô 1: Nhập file TXT hoặc Thư mục
    ttk.Label(io_frame, text="1. Đầu vào (TXT / Thư mục):").grid(row=0, column=0, sticky=tk.W, pady=4, padx=(0, 8))
    ttk.Entry(io_frame, textvariable=input_var).grid(row=0, column=1, sticky=tk.EW, pady=4)
    in_btn_box = ttk.Frame(io_frame)
    in_btn_box.grid(row=0, column=2, padx=(8, 0), pady=4)
    ttk.Button(in_btn_box, text="Chọn TXT...", command=browse_txt, width=12).pack(side=tk.LEFT, padx=(0, 4))
    ttk.Button(in_btn_box, text="Thư mục...", command=browse_folder, width=12).pack(side=tk.LEFT)

    # Ô 2: Đầu ra EPUB (File hoặc Thư mục)
    ttk.Label(io_frame, text="2. Đầu ra (EPUB / Thư mục):").grid(row=1, column=0, sticky=tk.W, pady=4, padx=(0, 8))
    ttk.Entry(io_frame, textvariable=output_var).grid(row=1, column=1, sticky=tk.EW, pady=4)
    ttk.Button(io_frame, text="Chọn nơi lưu...", command=browse_output, width=25).grid(row=1, column=2, padx=(8, 0), pady=4)

    # --- TÙY CHỌN METADATA & NGÔN NGỮ ---
    meta_frame = ttk.LabelFrame(main_frame, text="Thông tin sách, Ngôn ngữ & Tùy chọn hàng loạt", padding=12)
    meta_frame.pack(fill=tk.X, pady=(0, 10))
    meta_frame.columnconfigure(1, weight=1)
    meta_frame.columnconfigure(3, weight=1)

    ttk.Label(meta_frame, text="Tên sách:").grid(row=0, column=0, sticky=tk.W, padx=(0, 6), pady=4)
    title_entry = ttk.Entry(meta_frame, textvariable=title_var)
    title_entry.grid(row=0, column=1, sticky=tk.EW, padx=(0, 12), pady=4)

    ttk.Label(meta_frame, text="Tác giả:").grid(row=0, column=2, sticky=tk.W, padx=(0, 6), pady=4)
    ttk.Entry(meta_frame, textvariable=author_var).grid(row=0, column=3, sticky=tk.EW, pady=4)

    ttk.Label(meta_frame, text="Ngôn ngữ:").grid(row=1, column=0, sticky=tk.W, padx=(0, 6), pady=4)
    lang_labels = list(SUPPORTED_LANGUAGES.values())
    lang_keys = list(SUPPORTED_LANGUAGES.keys())
    lang_combo = ttk.Combobox(meta_frame, values=lang_labels, state="readonly")
    lang_combo.current(0)
    lang_combo.grid(row=1, column=1, sticky=tk.EW, padx=(0, 12), pady=4)

    def on_lang_select(_event=None):
        idx = lang_combo.current()
        if 0 <= idx < len(lang_keys):
            lang_var.set(lang_keys[idx])

    lang_combo.bind("<<ComboboxSelected>>", on_lang_select)

    ttk.Checkbutton(
        meta_frame,
        text="Quét cả thư mục con (khi chọn Thư mục)",
        variable=recursive_var,
    ).grid(row=1, column=2, columnspan=2, sticky=tk.W, pady=4)

    # --- NÚT CHUYỂN ĐỔI ---
    btn_frame = ttk.Frame(main_frame)
    btn_frame.pack(fill=tk.X, pady=(0, 10))

    progress = ttk.Progressbar(btn_frame, mode="indeterminate")
    progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))

    # --- KHUNG LOG & XEM TRƯỚC MỤC LỤC ---
    log_frame = ttk.LabelFrame(main_frame, text="Nhật ký & Cấu trúc mục lục nhận diện được", padding=8)
    log_frame.pack(fill=tk.BOTH, expand=True)

    log_text = tk.Text(log_frame, height=10, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 9))
    scrollbar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=log_text.yview)
    log_text.configure(yscrollcommand=scrollbar.set)
    log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def append_log(msg: str):
        def _write():
            log_text.configure(state=tk.NORMAL)
            log_text.insert(tk.END, msg + "\n")
            log_text.see(tk.END)
            log_text.configure(state=tk.DISABLED)
        root.after(0, _write)

    def clear_log():
        log_text.configure(state=tk.NORMAL)
        log_text.delete("1.0", tk.END)
        log_text.configure(state=tk.DISABLED)

    def run_conversion():
        in_path = input_var.get().strip()
        out_path = output_var.get().strip()

        if not in_path or (not os.path.isfile(in_path) and not os.path.isdir(in_path)):
            messagebox.showwarning(
                "Thiếu đầu vào",
                "Vui lòng chọn file TXT hoặc thư mục chứa file TXT hợp lệ ở Ô 1.",
            )
            return

        is_batch = os.path.isdir(in_path)
        if not out_path:
            out_path = str(Path(in_path) / "EPUB_Output") if is_batch else str(Path(in_path).with_suffix(".epub"))
            output_var.set(out_path)

        clear_log()
        convert_btn.configure(state=tk.DISABLED)

        if is_batch:
            progress.configure(mode="determinate", value=0, maximum=100)
        else:
            progress.configure(mode="indeterminate")
            progress.start(12)

        def worker():
            try:
                if is_batch:
                    def on_prog(done: int, total: int):
                        pct = int(done * 100 / max(total, 1))
                        root.after(0, lambda: progress.configure(value=pct))

                    ok_count, errors = convert_folder_to_epub(
                        input_dir=in_path,
                        output_dir=out_path,
                        author=author_var.get(),
                        language=lang_var.get(),
                        recursive=recursive_var.get(),
                        log_callback=append_log,
                        progress_callback=on_prog,
                    )

                    def _done_batch():
                        convert_btn.configure(state=tk.NORMAL)
                        msg = (
                            f"Đã hoàn tất chuyển đổi đồng loạt!\n"
                            f"Thành công: {ok_count} file\n"
                            f"Thất bại: {len(errors)} file\n"
                            f"Thư mục lưu: {out_path}"
                        )
                        if errors:
                            messagebox.showwarning("Hoàn tất (có lỗi)", msg)
                        else:
                            messagebox.showinfo("Hoàn tất", msg)
                    root.after(0, _done_batch)
                else:
                    book = convert_txt_to_epub(
                        txt_path=in_path,
                        epub_path=out_path,
                        title=title_var.get(),
                        author=author_var.get(),
                        language=lang_var.get(),
                        log_callback=append_log,
                    )
                    append_log("-" * 50)
                    for c in book.standalone_chapters:
                        append_log(f"  [Chương] {c.title}")
                    for v in book.volumes:
                        append_log(f"[Quyển] {v.title} ({len(v.chapters)} chương)")
                        for c in v.chapters[:10]:
                            append_log(f"    • {c.title}")
                        if len(v.chapters) > 10:
                            append_log(f"    ... (+{len(v.chapters) - 10} chương nữa)")
                    if not book.volumes and len(book.standalone_chapters) > 15:
                        append_log(f"  (Hiển thị toàn bộ {len(book.standalone_chapters)} chương trong mục lục EPUB)")

                    def _done_single():
                        progress.stop()
                        convert_btn.configure(state=tk.NORMAL)
                        messagebox.showinfo(
                            "Hoàn tất",
                            f"Chuyển đổi thành công!\n"
                            f"Ngôn ngữ: {book.language.upper()}\n"
                            f"Số quyển: {book.total_volumes}\n"
                            f"Số chương: {book.total_chapters}\n"
                            f"Đã lưu tại: {out_path}",
                        )
                    root.after(0, _done_single)
            except Exception as err:
                def _err():
                    progress.stop()
                    convert_btn.configure(state=tk.NORMAL)
                    append_log(f"LỖI: {err}")
                    messagebox.showerror("Lỗi chuyển đổi", str(err))
                root.after(0, _err)

        threading.Thread(target=worker, daemon=True).start()

    convert_btn = ttk.Button(
        btn_frame,
        text="Chuyển đổi sang EPUB",
        command=run_conversion,
        width=24,
    )
    convert_btn.pack(side=tk.RIGHT)

    root.mainloop()


if __name__ == "__main__":
    launch_gui()