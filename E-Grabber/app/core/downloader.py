"""
Downloader engine for E-Grabber.
Handles downloading chapters with retry, delay, caching and progress tracking.

Every chapter is cached on disk (see chapter_cache.py), so:
  - downloading again only fetches chapters that are missing,
  - "Tải chương mới" in the library rebuilds the full EPUB quickly.
"""
import re
import time
import threading
import requests
from typing import Optional, Callable
from pathlib import Path

from app.extensions.base import (
    BaseExtension, NovelInfo, ChapterInfo, ChapterContent, ExtensionManager
)
from app.core.epub_builder import EpubBuilder
from app.core.chapter_cache import ChapterCache
from app.core import generic_parser
from app.core.library import Library, LibraryEntry
from app.core.settings import Settings


class DownloadTask:
    """Represents a download task with progress tracking."""

    def __init__(self):
        self.is_running = False
        self.is_cancelled = False
        self.current_chapter = 0
        self.total_chapters = 0
        self.current_title = ""
        self.progress_percent = 0.0
        self.status_message = ""
        self.error_message = ""
        self.epub_path = ""
        self.failed: list[str] = []
        self.new_chapters = 0
        self.novel_info: Optional[NovelInfo] = None


class Downloader:
    """Main download engine."""

    def __init__(self, settings: Settings, library: Library,
                 extension_manager: ExtensionManager):
        self.settings = settings
        self.library = library
        self.ext_manager = extension_manager
        self.translator = None
        self._current_task: Optional[DownloadTask] = None
        self._active_tasks: set[DownloadTask] = set()
        self._thread: Optional[threading.Thread] = None

    # ───────────────────────── state ─────────────────────────

    @property
    def current_task(self) -> Optional[DownloadTask]:
        return self._current_task

    def is_busy(self) -> bool:
        return any(t.is_running for t in list(self._active_tasks))

    def cancel(self):
        for t in list(self._active_tasks):
            t.is_cancelled = True

    def site_name(self, url: str = "", ext=None) -> str:
        """Website label used in folder names: the domain only (e.g. 'qb5.io')."""
        from urllib.parse import urlparse
        try:
            dom = urlparse((url or "").replace("{0}", "0")).netloc.lower()
        except Exception:
            dom = ""
        if dom.startswith("www."):
            dom = dom[4:]
        return dom.split(":")[0] or "manual"

    def _dir_owner_url(self, folder: Path) -> Optional[str]:
        """URL of the novel stored in `folder` (library entry or novel_info.json), or None."""
        try:
            target = folder.resolve()
        except OSError:
            return None
        for e in self.library.get_all_entries():
            if e.download_dir:
                try:
                    if Path(e.download_dir).resolve() == target:
                        return e.url
                except OSError:
                    continue
        meta = folder / "novel_info.json"
        if meta.is_file():
            try:
                import json
                return json.loads(meta.read_text(encoding="utf-8")).get("url") or None
            except Exception:
                return None
        return None

    @staticmethod
    def _folder_name(title: str, domain: str, n: int) -> str:
        name = f"{title} - {domain}" if n <= 1 else f"{title} ({n}) - {domain}"
        return EpubBuilder._sanitize_filename(name)

    def novel_dir(self, title: str, url: str = "", ext=None) -> Path:
        """
        Folder: '<title> - <domain>'. Same title + same domain but a different link
        becomes '<title> (2) - <domain>', '<title> (3) - <domain>', ...
        Folders created with older naming schemes are renamed automatically.
        """
        root = Path(self.settings.download_dir)
        if not url:
            return root / EpubBuilder._sanitize_filename(title)
        domain = self.site_name(url, ext)
        entry = self.library.get_entry_by_url(url)

        # 1) This link already owns a folder in the current naming scheme -> reuse it
        if entry is not None and entry.download_dir:
            cur = Path(entry.download_dir)
            if cur.is_dir() and cur.parent.resolve() == root.resolve():
                for n in range(1, 100):
                    if cur.name == self._folder_name(title, domain, n):
                        return cur

        # 2) First free slot (folder missing, or owned by this same link / nobody)
        n = 1
        while True:
            cand = root / self._folder_name(title, domain, n)
            owner = self._dir_owner_url(cand) if cand.exists() else None
            if not cand.exists() or owner in (None, url):
                break
            n += 1

        # 3) Migrate an old folder of this link (e.g. '<title>' or '<title> - <ExtName>')
        if entry is not None and entry.download_dir and not cand.exists():
            old = Path(entry.download_dir)
            if old.is_dir() and old.resolve() != cand.resolve():
                try:
                    old.rename(cand)
                    if entry.cover_path:
                        entry.cover_path = str(cand / Path(entry.cover_path).name)
                    if entry.epub_path:
                        entry.epub_path = str(cand / Path(entry.epub_path).name)
                    entry.download_dir = str(cand)
                    self.library.save()
                    self.library.save_novel_metadata(entry)
                except OSError:
                    return old
        return cand

    def epub_basename(self, novel_info: NovelInfo, url: str = "", novel_dir: Optional[Path] = None) -> str:
        """'<converted title> - <original title>[ (n)]' when a conversion exists, else original."""
        from app.core import title_romanizer
        title = novel_info.title
        suffix = ""
        if novel_dir is not None:
            m = re.search(r" \((\d+)\) - [^/\\]+$", novel_dir.name)
            if m:
                suffix = f" ({m.group(1)})"
        vi = ""
        ext = self.ext_manager.find_extension(url) if url and "{0}" not in url else None
        if not (ext is not None and ext.is_manga):
            entry = self.library.get_entry_by_url(url) if url else None
            mode = novel_info.title_mode or (entry.title_mode if entry is not None else "")
            if entry is not None and entry.title_vi and entry.title_mode:
                vi = entry.title_vi
            elif self.translator is not None and self.translator.enabled:
                vi = title_romanizer.convert_title(
                    title, mode or title_romanizer.auto_mode(title, ext),
                    translator=self.translator, blocking=True) or ""
        if vi and vi.strip() and vi.strip() != title.strip():
            return f"{vi.strip()} - {title}{suffix}"
        return f"{title}{suffix}"

    # ───────────────────────── scanning ─────────────────────────

    def scan_chapters(self, url: str, callback: Callable = None) -> tuple:
        """Returns ((NovelInfo, [ChapterInfo]), None) or (None, error_message)."""
        ext = self.ext_manager.find_extension(url)
        if not ext:
            return None, "Không tìm thấy extension hỗ trợ website này."
        session = self._create_session()
        try:
            novel_info = ext.get_novel_info(url, session=session)
            chapters = ext.get_chapter_list(url, session=session)
            return (novel_info, chapters), None
        except Exception as e:
            return None, f"Lỗi khi quét chương: {str(e)}"

    def cached_urls(self, title: str, chapters: list[ChapterInfo], url: str = "") -> set:
        """URLs of chapters already downloaded (cached) for this novel."""
        d = self.novel_dir(title, url)
        if not (d / ".cache").exists():
            return set()
        return ChapterCache(str(d)).cached_urls(c.url for c in chapters)

    # ───────────────────────── entry points ─────────────────────────

    def _start(self, worker: Callable, novel_info: Optional[NovelInfo],
               done_callback: Callable = None, allow_parallel: bool = False):
        if not allow_parallel and self.is_busy():
            return None
        task = DownloadTask()
        task.novel_info = novel_info
        task.is_running = True
        self._current_task = task
        self._active_tasks.add(task)

        def _run():
            try:
                worker(task)
            except Exception as e:
                task.error_message = str(e)
                task.status_message = f"Lỗi: {str(e)}"
            finally:
                task.is_running = False
                self._active_tasks.discard(task)
                if done_callback:
                    done_callback(task)

        t = threading.Thread(target=_run, daemon=True)
        self._thread = t
        t.start()
        return task

    def start_auto_download(
        self,
        url: str,
        novel_info: NovelInfo,
        chapters: list[ChapterInfo],
        selected: Optional[list[ChapterInfo]] = None,
        start_idx: int = 0,
        end_idx: int = -1,
        delay_ms: int = 500,
        progress_callback: Callable = None,
        done_callback: Callable = None,
        allow_parallel: bool = False,
    ):
        """Download `selected` chapters (default: chapters[start_idx:end_idx])."""
        if selected is None:
            selected = chapters[start_idx:(len(chapters) if end_idx < 0 else end_idx)]

        def worker(task):
            self._download_chapters(
                url=url, ext=self.ext_manager.find_extension(url), novel_info=novel_info,
                all_chapters=chapters, selected=selected, delay_ms=delay_ms,
                task=task, progress_callback=progress_callback)

        return self._start(worker, novel_info, done_callback, allow_parallel=allow_parallel)

    def start_update_download(
        self,
        url: str,
        delay_ms: int = 500,
        progress_callback: Callable = None,
        done_callback: Callable = None,
        allow_parallel: bool = False,
    ):
        """Library: rescan the novel, download only missing chapters, rebuild full EPUB."""
        def worker(task):
            task.status_message = "Đang quét mục lục..."
            if progress_callback:
                progress_callback(task)
            result, error = self.scan_chapters(url)
            if error:
                raise RuntimeError(error)
            novel_info, chapters = result
            task.novel_info = novel_info
            if not chapters:
                raise RuntimeError("Không tìm thấy chương nào.")
            self._download_chapters(
                url=url, ext=self.ext_manager.find_extension(url), novel_info=novel_info,
                all_chapters=chapters, selected=chapters, delay_ms=delay_ms,
                task=task, progress_callback=progress_callback)

        return self._start(worker, None, done_callback, allow_parallel=allow_parallel)

    @staticmethod
    def build_manual_chapters(base_url: str, start_num: int, end_num: int, ext=None) -> list[ChapterInfo]:
        """Build ChapterInfo list from a URL template with {0} or base_url/{i}."""
        chapters = []
        has_placeholder = "{0}" in base_url
        for i in range(start_num, end_num + 1):
            if has_placeholder:
                ch_url = base_url.replace("{0}", str(i))
            elif ext:
                ch_url = ext.get_chapter_url_pattern(base_url, i)
            else:
                ch_url = f"{base_url.rstrip('/')}/{i}"
            chapters.append(ChapterInfo(index=i, title=f"Chương {i}", url=ch_url))
        return chapters

    def save_novel_info_now(
        self,
        url: str,
        novel_info: NovelInfo,
        all_chapters: list[ChapterInfo],
        ext_name: str = "manual",
        status: str = "waiting",
        epub_path: str = "",
        cache: Optional[ChapterCache] = None,
    ) -> LibraryEntry:
        """Persist novel_info.json immediately (and update on pause/stop/done)."""
        novel_dir = self.novel_dir(novel_info.title, url)
        novel_dir.mkdir(parents=True, exist_ok=True)
        cache = cache or ChapterCache(str(novel_dir))
        downloaded = cache.cached_urls(c.url for c in all_chapters) if all_chapters else set()
        cover_path = novel_dir / "cover.jpg"

        entry = self.library.get_entry_by_url(url) or LibraryEntry()
        entry.title = novel_info.title
        entry.author = novel_info.author
        entry.url = url
        entry.cover_url = novel_info.cover_url
        if cover_path.exists():
            entry.cover_path = str(cover_path)
        entry.description = novel_info.description
        entry.extension_name = ext_name
        entry.total_chapters = len(all_chapters) if all_chapters else entry.total_chapters
        entry.downloaded_chapters = len(downloaded) if all_chapters else entry.downloaded_chapters
        if all_chapters:
            entry.downloaded_chapter_list = [c.url for c in all_chapters if c.url in downloaded]
        entry.download_dir = str(novel_dir)
        if epub_path:
            entry.epub_path = epub_path
        entry.genres = novel_info.genres
        entry.status = status
        ext = self.ext_manager.find_extension(url) if url and "{0}" not in url else None
        entry.is_manga = bool(ext is not None and ext.is_manga)
        if novel_info.title_mode:
            entry.title_mode = novel_info.title_mode
        if novel_info.status:
            entry.novel_status = novel_info.status
        if entry.is_manga:
            # Manga: never translate / convert metadata
            entry.title_vi = entry.author_vi = entry.description_vi = entry.genres_vi = ""
            entry.title_mode = ""
        elif self.translator and self.translator.enabled:
            from app.core.translator import html_to_text
            from app.core import title_romanizer
            mode = entry.title_mode or title_romanizer.auto_mode(novel_info.title, ext, url)
            if mode:
                conv = title_romanizer.convert_title(novel_info.title, mode, self.translator)
                if conv:
                    entry.title_mode = mode
                    entry.title_vi = conv if conv.strip() != novel_info.title.strip() else ""
            for src, attr in (
                (novel_info.author, "author_vi"),
                (html_to_text(novel_info.description), "description_vi"),
                (", ".join(novel_info.genres or []), "genres_vi"),
            ):
                if src:
                    tr_val = self.translator.cached(src)
                    if tr_val and tr_val.strip() != src.strip():
                        setattr(entry, attr, tr_val)

        if not entry.id:
            entry.id = self.library._generate_id(url)
        self.library.save_novel_metadata(entry)
        return entry

    def start_manual_download(
        self,
        base_url: str,
        start_num: int,
        end_num: int,
        title: str = "Không rõ",
        author: str = "Không rõ",
        description: str = "",
        cover_url: str = "",
        delay_ms: int = 500,
        auto_scan: bool = False,
        auto_detect: bool = True,
        title_selector: str = "",
        content_selector: str = "",
        chapters: Optional[list[ChapterInfo]] = None,
        selected: Optional[list[ChapterInfo]] = None,
        genres: Optional[list[str]] = None,
        novel_status: str = "",
        title_mode: str = "",
        progress_callback: Callable = None,
        done_callback: Callable = None,
        allow_parallel: bool = False,
    ):
        """
        Manual mode.
        auto_detect=True  -> try configured CSS selectors then heuristic block detection.
        auto_detect=False -> use the user-supplied CSS selectors on every chapter page.
        """
        novel_info = NovelInfo(title=title, author=author, description=description,
                               cover_url=cover_url, url=base_url, genres=list(genres or []),
                               status=novel_status, title_mode=title_mode)

        def worker(task):
            ext = None if "{0}" in base_url else self.ext_manager.find_extension(base_url)
            all_ch = list(chapters) if chapters else self.build_manual_chapters(base_url, start_num, end_num, ext)
            sel_ch = list(selected) if selected else all_ch

            content_fetcher = None
            if not auto_detect and (title_selector.strip() or content_selector.strip()):
                timeout = self.settings.timeout

                def content_fetcher(ch_url, session):
                    html = generic_parser.fetch_html(ch_url, session, timeout)
                    return generic_parser.extract_by_selectors(html, title_selector, content_selector)

            self._download_chapters(
                url=base_url, ext=ext, novel_info=novel_info,
                all_chapters=all_ch, selected=sel_ch, delay_ms=delay_ms,
                task=task, progress_callback=progress_callback,
                content_fetcher=content_fetcher)

        return self._start(worker, novel_info, done_callback, allow_parallel=allow_parallel)

    # ───────────────────────── core ─────────────────────────

    @staticmethod
    def _pick_best_title(chapter_title: str, content_title: str, index: int) -> str:
        ch_t = (chapter_title or "").strip()
        co_t = (content_title or "").strip()
        if not co_t:
            return ch_t or f"Chương {index}"
        if not ch_t:
            return co_t
        is_bare_ch = bool(
            re.match(
                r"^(?:chapter|ch\.?|chương|chuong|第)\s*\d+\s*(?:章|话|話|回|节|節)?$",
                ch_t,
                flags=re.IGNORECASE,
            )
        )
        if is_bare_ch and co_t.lower() != ch_t.lower():
            return co_t
        if len(co_t) > len(ch_t) and ch_t.lower() in co_t.lower():
            return co_t
        return ch_t

    def _fetch_content(self, ext, chapter, session, content_fetcher) -> ChapterContent:
        if content_fetcher:
            content = content_fetcher(chapter.url, session)
        elif ext:
            content = ext.get_chapter_content(chapter.url, session=session)
        else:
            html = generic_parser.fetch_html(chapter.url, session, self.settings.timeout)
            t_sels = [s.strip() for s in (self.settings.get("auto_title_selectors", "") or "").split(",") if s.strip()]
            c_sels = [s.strip() for s in (self.settings.get("auto_content_selectors", "") or "").split(",") if s.strip()]
            content = generic_parser.auto_detect(html, title_selectors=t_sels, content_selectors=c_sels)
        if not content or (not content.content_html and not content.images):
            raise ValueError("Không tìm thấy nội dung chương")
        return content

    def _download_images(self, ext, chapter, content, session, task) -> list[bytes]:
        headers = ext.get_image_headers(chapter.url) if ext else {}
        images = []
        for i, img_url in enumerate(content.images):
            if task.is_cancelled:
                break
            data = EpubBuilder.download_image(img_url, session=session, headers=headers,
                                              timeout=self.settings.timeout)
            if data is None and i < len(content.image_fallbacks) and content.image_fallbacks[i]:
                data = EpubBuilder.download_image(content.image_fallbacks[i], session=session,
                                                  headers=headers, timeout=self.settings.timeout)
            if data:
                images.append(data)
        return images

    def _download_chapters(
        self,
        url: str,
        ext: Optional[BaseExtension],
        novel_info: NovelInfo,
        all_chapters: list[ChapterInfo],
        selected: list[ChapterInfo],
        delay_ms: int,
        task: DownloadTask,
        progress_callback: Callable = None,
        content_fetcher: Callable = None,
    ):
        task.is_running = True
        task.is_cancelled = False
        task.novel_info = novel_info
        task.total_chapters = len(selected)

        def report():
            if progress_callback:
                progress_callback(task)

        novel_dir = self.novel_dir(novel_info.title, url, ext)
        novel_dir.mkdir(parents=True, exist_ok=True)
        cache = ChapterCache(str(novel_dir))
        session = self._create_session()
        is_manga = ext.is_manga if ext else False
        ext_name = ext.name if ext else "manual"
        self.save_novel_info_now(url, novel_info, all_chapters, ext_name=ext_name,
                                 status="downloading", cache=cache)

        text_chapters: list[tuple[str, ChapterContent]] = []
        manga_chapters: list[tuple[str, list[bytes]]] = []

        for i, chapter in enumerate(selected):
            if task.is_cancelled:
                task.status_message = "Đã hủy tải."
                report()
                return

            task.current_chapter = i + 1
            task.current_title = chapter.title or f"Chương {chapter.index}"
            task.progress_percent = (i / max(task.total_chapters, 1)) * 100

            # ---- from cache ----
            cached = cache.load(chapter.url)
            if cached:
                if cached[0] == "text":
                    content = cached[1]
                    best_title = self._pick_best_title(chapter.title, content.title, chapter.index)
                    text_chapters.append((best_title, content))
                else:
                    best_title = self._pick_best_title(chapter.title, cached[1], chapter.index)
                    manga_chapters.append((best_title, cached[2]))
                if i % 20 == 0:
                    task.status_message = f"Đã có sẵn: {task.current_title} ({i + 1}/{task.total_chapters})"
                    report()
                continue

            # ---- from network ----
            task.status_message = f"Đang tải: {task.current_title} ({i + 1}/{task.total_chapters})"
            report()

            ok = False
            for attempt in range(self.settings.max_retries):
                try:
                    content = self._fetch_content(ext, chapter, session, content_fetcher)
                    title = self._pick_best_title(chapter.title, content.title, chapter.index)
                    if is_manga or (content.images and not content.content_html):
                        images = self._download_images(ext, chapter, content, session, task)
                        if task.is_cancelled:
                            break
                        if not images:
                            raise ValueError("Không tải được ảnh nào")
                        cache.save_images(chapter.url, title, images)
                        manga_chapters.append((title, images))
                    else:
                        content.title = title
                        cache.save_text(chapter.url, content)
                        text_chapters.append((title, content))
                    task.new_chapters += 1
                    ok = True
                    break
                except Exception as e:
                    if attempt == self.settings.max_retries - 1:
                        task.status_message = f"⚠️ Lỗi tải {task.current_title}: {e}"
                        report()
                    else:
                        time.sleep(1)
            if not ok and not task.is_cancelled:
                task.failed.append(task.current_title)

            if delay_ms > 0 and i < len(selected) - 1:
                time.sleep(delay_ms / 1000.0)

        if task.is_cancelled:
            self.save_novel_info_now(url, novel_info, all_chapters, ext_name=ext_name,
                                     status="paused", cache=cache)
            task.status_message = "Đã hủy tải."
            report()
            return
        if not text_chapters and not manga_chapters:
            raise RuntimeError("Không tải được chương nào.")

        # ---- cover ----
        task.status_message = "Đang tải ảnh bìa..."
        report()
        cover_data = None
        cover_path = novel_dir / "cover.jpg"
        if novel_info.cover_url:
            headers = ext.get_image_headers(url) if ext else {}
            cover_data = EpubBuilder.download_image(novel_info.cover_url, session=session, headers=headers)
            if cover_data:
                cover_path.write_bytes(cover_data)
        if cover_data is None and cover_path.exists():
            cover_data = cover_path.read_bytes()
        # Fallback: pick a random cover from Cover/ folder (or placeholder)
        if cover_data is None:
            cover_data = EpubBuilder.get_fallback_cover(self.settings.app_dir)
            if cover_data:
                cover_path.write_bytes(cover_data)

        # ---- EPUB ----
        task.status_message = "Đang tạo file EPUB..."
        report()
        full = len(selected) == len(all_chapters)
        base_name = self.epub_basename(novel_info, url, novel_dir)
        filename = base_name if full else \
            f"{base_name} [{selected[0].index}-{selected[-1].index}]"

        builder = EpubBuilder(str(novel_dir))

        def epub_progress(current, total, msg):
            task.status_message = msg
            report()

        if manga_chapters and len(manga_chapters) >= len(text_chapters):
            epub_path = builder.build_manga_epub(
                novel_info=novel_info, chapters=manga_chapters,
                cover_image_data=cover_data, progress_callback=epub_progress, filename=filename)
        else:
            epub_path = builder.build_novel_epub(
                novel_info=novel_info, chapters=text_chapters,
                cover_image_data=cover_data, progress_callback=epub_progress, filename=filename)

        task.epub_path = epub_path
        task.progress_percent = 100.0
        msg = f"Hoàn thành! Đã lưu: {epub_path}"
        if task.failed:
            msg += f"  (⚠️ {len(task.failed)} chương lỗi)"
        task.status_message = msg

        # ---- library ----
        entry = self.save_novel_info_now(
            url, novel_info, all_chapters, ext_name=ext_name,
            status="complete" if len(cache.cached_urls(c.url for c in all_chapters)) >= len(all_chapters) else "incomplete",
            epub_path=epub_path, cache=cache,
        )
        self.library.add_entry(entry)
        report()

    def _create_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({
            "User-Agent": self.settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        })
        return session