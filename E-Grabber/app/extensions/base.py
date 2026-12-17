"""
Base extension class for E-Grabber.
All website extensions must inherit from this class.
"""
import json
import os
import re
import importlib
import importlib.util
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class NovelInfo:
    """Information about a novel/manga."""
    title: str = "Không rõ"
    author: str = "Không rõ"
    cover_url: str = ""
    description: str = ""
    genres: list[str] = field(default_factory=list)
    status: str = ""  # Đang ra, Hoàn thành
    url: str = ""
    title_mode: str = ""  # hanviet | hepburn | translate | keep | "" (auto)


@dataclass
class ChapterInfo:
    """Information about a chapter."""
    index: int = 0
    title: str = ""
    url: str = ""


@dataclass
class ChapterContent:
    """Content of a chapter."""
    title: str = ""
    content_html: str = ""  # For novel: HTML text content
    images: list[str] = field(default_factory=list)  # For manga: list of image URLs
    image_fallbacks: list[str] = field(default_factory=list)  # Optional backup URL per image
    is_manga: bool = False


class BaseExtension(ABC):
    """
    Base class for all website extensions.

    Each extension handles a specific website and provides methods to:
    - Parse novel/manga information
    - List chapters
    - Download chapter content
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name of this extension."""
        pass

    @property
    @abstractmethod
    def site_url(self) -> str:
        """Base URL of the supported website."""
        pass

    @property
    @abstractmethod
    def supported_domains(self) -> list[str]:
        """List of domains this extension can handle."""
        pass

    @property
    def is_manga(self) -> bool:
        """Whether this extension handles manga (images) instead of novels (text)."""
        return False

    @property
    def icon(self) -> str:
        """Optional icon identifier."""
        return "📖"

    @property
    def language(self) -> str:
        """Main language of titles on this site: 'zh', 'ja', 'ko', 'en', 'vi' or '' (unknown).
        Extensions may set a class attribute LANGUAGE = "zh" (etc.)."""
        return getattr(self, "LANGUAGE", "") or ""

    def can_handle(self, url: str) -> bool:
        """Check if this extension can handle the given URL."""
        from urllib.parse import urlparse
        parsed = urlparse(url)
        domain = parsed.netloc.lower().replace("www.", "")
        return any(d in domain for d in self.supported_domains)

    @abstractmethod
    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        """
        Get novel/manga information from the main page URL.

        Args:
            url: The novel/manga main page URL.
            session: Optional requests.Session for reuse.

        Returns:
            NovelInfo with title, author, cover, description, etc.
        """
        pass

    @abstractmethod
    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        """
        Get the list of chapters from the novel/manga page.

        Args:
            url: The novel/manga main page URL.
            session: Optional requests.Session for reuse.

        Returns:
            List of ChapterInfo, ordered by chapter number.
        """
        pass

    @abstractmethod
    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        """
        Download and parse the content of a single chapter.

        Args:
            chapter_url: URL of the chapter page.
            session: Optional requests.Session for reuse.

        Returns:
            ChapterContent with HTML text or image URLs.
        """
        pass

    def get_image_headers(self, page_url: str) -> dict:
        """HTTP headers used when downloading images (cover, manga pages).
        Many sites require a Referer from their own domain."""
        from urllib.parse import urlparse
        p = urlparse(page_url)
        return {"Referer": f"{p.scheme}://{p.netloc}/"}

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        """
        Generate a chapter URL from a base pattern and chapter number.
        Used for manual mode with URL patterns.

        Default implementation appends /chuong-{num}/ to base_url.
        Override for custom patterns.
        """
        base = base_url.rstrip("/")
        return f"{base}/chuong-{chapter_num}/"


class ExtensionManager:
    """Manages loading and finding extensions."""

    def __init__(self, extensions_dir: str = None):
        self.extensions: list[BaseExtension] = []
        self._builtin_dir = Path(__file__).parent
        self._user_dir = Path(extensions_dir) if extensions_dir else None
        self.load_extensions()

    def load_extensions(self):
        """Load all extensions from built-in and user directories."""
        self.extensions.clear()

        # Load built-in extensions
        self._load_from_directory(self._builtin_dir)

        # Load user extensions
        if self._user_dir and self._user_dir.exists():
            self._load_from_directory(self._user_dir)

    def _load_from_directory(self, directory: Path):
        """Load extensions from a directory."""
        for py_file in directory.glob("*.py"):
            if py_file.name.startswith("_") or py_file.name == "base.py":
                continue
            try:
                spec = importlib.util.spec_from_file_location(
                    f"ext_{py_file.stem}", str(py_file)
                )
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    # Find all BaseExtension subclasses in the module
                    for attr_name in dir(module):
                        attr = getattr(module, attr_name)
                        if (isinstance(attr, type) and
                                issubclass(attr, BaseExtension) and
                                attr is not BaseExtension):
                            try:
                                ext_instance = attr()
                                self.extensions.append(ext_instance)
                            except Exception:
                                pass
            except Exception as e:
                print(f"[ExtensionManager] Error loading {py_file.name}: {e}")

    def find_extension(self, url: str) -> Optional[BaseExtension]:
        """Find an extension that can handle the given URL."""
        for ext in self.extensions:
            try:
                if ext.can_handle(url):
                    return ext
            except Exception:
                continue   # malformed URL (e.g. 'local://<title>') -> no extension
        return None

    def get_all_extensions(self) -> list[BaseExtension]:
        """Get all loaded extensions."""
        return list(self.extensions)

    def get_extension_by_name(self, name: str) -> Optional[BaseExtension]:
        """Find an extension by name."""
        for ext in self.extensions:
            if ext.name == name:
                return ext
        return None

    def add_user_extension_dir(self, path: str):
        """Set user extension directory and reload."""
        self._user_dir = Path(path)
        self.load_extensions()


_CHAP_KEY_RE = re.compile(
    r'(?:chương|chuong|chap(?:ter)?|ep(?:isode)?)\s*[-_.\s]*(\d+(?:[.-]\d+)*)',
    re.IGNORECASE,
)


def parse_chapter_sort_key(href: str = "", title: str = "", chap_num=None) -> tuple:
    """Return a sort key ordering e.g. 180 < 180.1 < 180.5 < 180.10."""
    if chap_num is not None:
        parts = re.findall(r'\d+', str(chap_num))
        if parts:
            return (0, tuple(int(p) for p in parts))

    candidates = []
    for src in (title, href):
        clean = (src or "").split("#")[0].split("?")[0]
        m = _CHAP_KEY_RE.search(clean)
        if m:
            parts = tuple(int(p) for p in re.split(r'[.-]', m.group(1)) if p.isdigit())
            if parts:
                candidates.append(parts)

    if candidates:
        # If both title and href share the same major chapter, prefer the more specific one (e.g. (180, 1) over (180,))
        best = candidates[0]
        for cand in candidates[1:]:
            if cand[0] == best[0] and len(cand) > len(best):
                best = cand
        return (0, best)

    return (1, ())
