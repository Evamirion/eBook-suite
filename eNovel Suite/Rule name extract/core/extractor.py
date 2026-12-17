from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup
from charset_normalizer import from_bytes

SUPPORTED_EXTENSIONS = {".txt", ".md", ".html", ".htm", ".epub"}
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")


def _decode_bytes(raw: bytes) -> str:
    result = from_bytes(raw).best()
    if result is not None:
        return str(result)
    for enc in ("utf-8", "utf-8-sig", "utf-16", "gb18030", "gbk", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _clean_html(html_text: str) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "head", "meta", "link"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _clean_markdown(md_text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", "\n", md_text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s{0,3}(?:#{1,6}|>|[-*+]\s+)\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[`*_~]+", "", text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_epub_via_ebooklib(path: Path) -> str:
    import ebooklib
    from ebooklib import epub

    book = epub.read_epub(str(path), options={"ignore_ncx": True})
    chunks: list[str] = []
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        cleaned = _clean_html(_decode_bytes(item.get_content()))
        if cleaned:
            chunks.append(cleaned)
    return "\n\n".join(chunks)


def _extract_epub_via_zip(path: Path) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        opf_path = None
        if "META-INF/container.xml" in zf.namelist():
            container_xml = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in container_xml.iter():
                if elem.tag.endswith("rootfile") and "full-path" in elem.attrib:
                    opf_path = elem.attrib["full-path"]
                    break

        ordered_files: list[str] = []
        if opf_path and opf_path in zf.namelist():
            opf_dir = str(Path(opf_path).parent)
            opf_dir = "" if opf_dir == "." else opf_dir + "/"
            opf_root = ET.fromstring(zf.read(opf_path))
            manifest: dict[str, str] = {}
            for elem in opf_root.iter():
                if elem.tag.endswith("item") and "id" in elem.attrib and "href" in elem.attrib:
                    manifest[elem.attrib["id"]] = opf_dir + elem.attrib["href"]
            for elem in opf_root.iter():
                if elem.tag.endswith("itemref") and "idref" in elem.attrib:
                    href = manifest.get(elem.attrib["idref"])
                    if href and href in zf.namelist():
                        ordered_files.append(href)

        if not ordered_files:
            ordered_files = sorted(
                name
                for name in zf.namelist()
                if name.lower().endswith((".xhtml", ".html", ".htm"))
            )

        for name in ordered_files:
            cleaned = _clean_html(_decode_bytes(zf.read(name)))
            if cleaned:
                chunks.append(cleaned)

    return "\n\n".join(chunks)


def extract_text(file_path: str | Path) -> str:
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file: {path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Định dạng '{ext}' chưa được hỗ trợ. Hỗ trợ: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    if ext == ".txt":
        raw = _decode_bytes(path.read_bytes())
    elif ext == ".md":
        raw = _clean_markdown(_decode_bytes(path.read_bytes()))
    elif ext in {".html", ".htm"}:
        raw = _clean_html(_decode_bytes(path.read_bytes()))
    else:
        try:
            raw = _extract_epub_via_ebooklib(path)
        except Exception:
            raw = _extract_epub_via_zip(path)

    return _INVISIBLE_RE.sub("", raw)
