"""
Library manager for E-Grabber.
Tracks downloaded novels/manga and their status.
"""
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

NOVEL_INFO_FILENAME = "novel_info.json"


def detect_manga_from_dir(folder) -> bool:
    """Guess whether a downloaded folder holds a manga: image chapters in .cache,
    otherwise an EPUB made mostly of images."""
    import zipfile
    d = Path(folder) if folder else None
    if d is None or not d.is_dir():
        return False
    cache = d / ".cache"
    if cache.is_dir():
        for p in cache.iterdir():
            if p.is_dir() and (p / "meta.json").is_file():
                return True
            if p.suffix == ".json":
                return False
    for epub in sorted(d.glob("*.epub"))[:1]:
        try:
            names = zipfile.ZipFile(epub).namelist()
        except Exception:
            return False
        imgs = sum(1 for n in names if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))
                   and "cover" not in n.lower())
        pages = sum(1 for n in names if n.lower().endswith((".xhtml", ".html")))
        return imgs >= 5 and imgs > pages * 2
    return False


class LibraryEntry:
    """Represents a single novel/manga in the library."""

    def __init__(self, **kwargs):
        self.id: str = kwargs.get("id", "")
        self.title: str = kwargs.get("title", "Không rõ")
        self.author: str = kwargs.get("author", "Không rõ")
        self.url: str = kwargs.get("url", "")
        self.cover_url: str = kwargs.get("cover_url", "")
        self.cover_path: str = kwargs.get("cover_path", "")
        self.description: str = kwargs.get("description", "")
        self.extension_name: str = kwargs.get("extension_name", "")
        self.total_chapters: int = kwargs.get("total_chapters", 0)
        self.downloaded_chapters: int = kwargs.get("downloaded_chapters", 0)
        self.downloaded_chapter_list: list = kwargs.get("downloaded_chapter_list", [])
        self.download_dir: str = kwargs.get("download_dir", "")
        self.epub_path: str = kwargs.get("epub_path", "")
        self.date_added: float = kwargs.get("date_added", time.time())
        self.date_updated: float = kwargs.get("date_updated", time.time())
        self.status: str = kwargs.get("status", "incomplete")  # complete, incomplete, updating, paused
        self.is_completed: bool = bool(kwargs.get("is_completed", False))
        self.genres: list = kwargs.get("genres", [])
        self.title_vi: str = kwargs.get("title_vi", "")
        self.author_vi: str = kwargs.get("author_vi", "")
        self.description_vi: str = kwargs.get("description_vi", "")
        self.genres_vi: str = kwargs.get("genres_vi", "")
        self.title_mode: str = kwargs.get("title_mode", "")
        self.novel_status: str = kwargs.get("novel_status", "")  # Còn tiếp / Tạm dừng / Hoàn thành (info only)
        self.is_manga: bool = bool(kwargs.get("is_manga", False))

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "title": self.title,
            "author": self.author,
            "url": self.url,
            "cover_url": self.cover_url,
            "cover_path": self.cover_path,
            "description": self.description,
            "extension_name": self.extension_name,
            "total_chapters": self.total_chapters,
            "downloaded_chapters": self.downloaded_chapters,
            "downloaded_chapter_list": self.downloaded_chapter_list,
            "download_dir": self.download_dir,
            "epub_path": self.epub_path,
            "date_added": self.date_added,
            "date_updated": self.date_updated,
            "status": self.status,
            "is_completed": self.is_completed,
            "is_manga": self.is_manga,
            "genres": self.genres,
        }
        if self.title_mode:
            d["title_mode"] = self.title_mode
        if self.novel_status:
            d["novel_status"] = self.novel_status
        if self.title_vi:
            d["title_vi"] = self.title_vi
        if self.author_vi:
            d["author_vi"] = self.author_vi
        if self.description_vi:
            d["description_vi"] = self.description_vi
        if self.genres_vi:
            d["genres_vi"] = self.genres_vi
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "LibraryEntry":
        return cls(**data)


class Library:
    """Manages the library of downloaded novels/manga."""

    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.library_file = self.data_dir / "library.json"
        self.entries: dict[str, LibraryEntry] = {}
        self._lock = threading.RLock()
        self.load()

    def load(self):
        """Load library from disk."""
        with self._lock:
            if self.library_file.exists():
                try:
                    with open(self.library_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    self.entries = {
                        k: LibraryEntry.from_dict(v)
                        for k, v in data.get("entries", {}).items()
                    }
                except (json.JSONDecodeError, IOError):
                    self.entries = {}

    def save(self):
        """Save library to disk."""
        with self._lock:
            data = {"entries": {k: v.to_dict() for k, v in self.entries.items()}}
            with open(self.library_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

    @staticmethod
    def save_novel_metadata(entry: LibraryEntry):
        """Persist novel metadata JSON inside its download directory."""
        if not entry.download_dir or not os.path.isdir(entry.download_dir):
            return
        meta_path = Path(entry.download_dir) / NOVEL_INFO_FILENAME
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(entry.to_dict(), f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def add_entry(self, entry: LibraryEntry) -> str:
        """Add or update a library entry."""
        with self._lock:
            if not entry.id:
                entry.id = self._generate_id(entry.url)
            entry.date_updated = time.time()
            self.entries[entry.id] = entry
            self.save()
            self.save_novel_metadata(entry)
            return entry.id

    def remove_entry(self, entry_id: str):
        """Remove a library entry."""
        with self._lock:
            if entry_id in self.entries:
                del self.entries[entry_id]
                self.save()

    def rescan(self, download_dir: str) -> dict:
        """
        Rescan library against disk:
        - Remove entries whose download_dir no longer exists.
        - Discover novel folders in download_dir that aren't in library yet.
        Returns {"kept": int, "removed": [titles], "added": [titles]}.
        """
        with self._lock:
            removed = []
            added = []
            known_dirs = set()

            for eid, entry in list(self.entries.items()):
                if not entry.download_dir or not os.path.isdir(entry.download_dir):
                    removed.append(entry.title)
                    del self.entries[eid]
                    continue

                d = Path(entry.download_dir)
                known_dirs.add(os.path.normcase(os.path.abspath(str(d))))
                if not entry.cover_path or not os.path.isfile(entry.cover_path):
                    c = d / "cover.jpg"
                    if c.is_file():
                        entry.cover_path = str(c)
                if not entry.epub_path or not os.path.isfile(entry.epub_path):
                    epubs = sorted(d.glob("*.epub"))
                    if epubs:
                        entry.epub_path = str(epubs[0])
                if not (d / NOVEL_INFO_FILENAME).is_file():
                    self.save_novel_metadata(entry)

            dl_root = Path(download_dir)
            if dl_root.is_dir():
                for d in sorted(dl_root.iterdir()):
                    if not d.is_dir():
                        continue
                    norm = os.path.normcase(os.path.abspath(str(d)))
                    if norm in known_dirs:
                        continue

                    meta_file = d / NOVEL_INFO_FILENAME
                    epubs = sorted(d.glob("*.epub"))
                    cache_dir = d / ".cache"

                    entry = None
                    if meta_file.is_file():
                        try:
                            with open(meta_file, "r", encoding="utf-8") as f:
                                entry = LibraryEntry.from_dict(json.load(f))
                        except (json.JSONDecodeError, OSError, TypeError):
                            entry = None

                    if entry is None and (epubs or cache_dir.is_dir()):
                        cached_count = 0
                        if cache_dir.is_dir():
                            cached_count = sum(1 for p in cache_dir.iterdir()
                                               if p.is_dir() or p.suffix == ".json")
                        entry = LibraryEntry(
                            title=d.name,
                            url=f"local://{d.name}",
                            extension_name="local",
                            total_chapters=cached_count,
                            downloaded_chapters=cached_count,
                            status="complete" if epubs else "incomplete",
                        )

                    if entry is not None:
                        entry.download_dir = str(d)
                        if not entry.is_manga:
                            entry.is_manga = detect_manga_from_dir(d)
                        c = d / "cover.jpg"
                        if c.is_file():
                            entry.cover_path = str(c)
                        if not entry.epub_path or not os.path.isfile(entry.epub_path):
                            if epubs:
                                entry.epub_path = str(epubs[0])
                        if not entry.id:
                            entry.id = self._generate_id(entry.url or str(d))
                        self.entries[entry.id] = entry
                        self.save_novel_metadata(entry)
                        added.append(entry.title)

            self.save()
            return {"kept": len(self.entries), "removed": removed, "added": added}

    def get_entry(self, entry_id: str) -> Optional[LibraryEntry]:
        return self.entries.get(entry_id)

    def get_entry_by_url(self, url: str) -> Optional[LibraryEntry]:
        """Find an entry by URL."""
        for entry in self.entries.values():
            if entry.url == url:
                return entry
        return None

    def get_all_entries(self) -> list[LibraryEntry]:
        """Get all entries sorted by date_updated descending."""
        return sorted(self.entries.values(), key=lambda e: e.date_updated, reverse=True)

    def update_progress(self, entry_id: str, downloaded: int, total: int,
                        chapter_list: list = None):
        """Update download progress for an entry."""
        entry = self.entries.get(entry_id)
        if entry:
            entry.downloaded_chapters = downloaded
            entry.total_chapters = total
            if chapter_list is not None:
                entry.downloaded_chapter_list = chapter_list
            entry.date_updated = time.time()
            if downloaded >= total and total > 0:
                entry.status = "complete"
            else:
                entry.status = "incomplete"
            self.save()

    def _generate_id(self, url: str) -> str:
        """Generate a unique ID from URL."""
        import hashlib
        return hashlib.md5(url.encode()).hexdigest()[:12]
