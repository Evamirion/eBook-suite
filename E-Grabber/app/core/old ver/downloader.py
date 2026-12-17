"""
Downloader engine for E-Grabber.
Handles downloading chapters with retry, delay, caching and progress tracking.

Every chapter is cached on disk (see chapter_cache.py), so:
  - downloading again only fetches chapters that are missing,
  - "Tải chương mới" in the library rebuilds the full EPUB quickly.
"""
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
        """Website label used in folder names: extension name, else domain."""
        if ext is None and url and "{0}" not in url:
            ext = self.ext_manager.find_extension(url)
        if ext is not None:
            return ext.name
        from urllib.parse import urlparse
        try:
            dom = urlparse((url or "").replace("{0}", "0")).netloc.lower().replace("www.", "")
        except Exception:
            dom = ""
        return dom or "manual"

    def novel_dir(self, title: str, url: str = "", ext=None) -> Path:
        """Folder: '<title> - <website>'. Migrates a legacy '<title>' folder if found."""
        root = Path(self.settings.download_dir)
        if not url:
            return root / EpubBuilder._sanitize_filename(title)
        new_dir = root / EpubBuilder._sanitize_filename(f"{title} - {self.site_name(url, ext)}")
        if not new_dir.exists():
            legacy = root / EpubBuilder._sanitize_filename(title)
            entry = self.library.get_entry_by_url(url)
            same_novel = entry is not None and entry.download_dir and \
                Path(entry.download_dir).resolve() == legacy.resolve()
            if legacy.is_dir() and same_novel:
                try:
                    legacy.rename(new_dir)
                    if entry.cover_path:
                        entry.cover_path = str(new_dir / Path(entry.cover_path).name)
                    if entry.epub_path:
                        entry.epub_path = str(new_dir / Path(entry.epub_path).name)
                    entry.download_dir = str(new_dir)
                    self.library.save()
                except OSError:
                    return legacy
        return new_dir

    def epub_basename(self, novel_info: NovelInfo, url: str = "") -> str:
        """'<Vietnamese title> - <original title>' when a translation exists, else original."""
        title = novel_info.title
        vi = ""
        entry = self.library.get_entry_by_url(url) if url else None
        if entry is not None and entry.title_vi:
            vi = entry.title_vi
        elif self.translator is not None:
            try:
                vi = self.translator.cached(title) or ""
                if not vi and self.translator.enabled:
                    vi = self.translator.translate(title) or ""
            except Exception:
                vi = ""
        if vi and vi.strip() and vi.strip() != title.strip():
            return f"{vi.strip()} - {title}"
        return title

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
        if self.translator and self.translator.enabled:
            from app.core.translator import html_to_text
            for src, attr in (
                (novel_info.title, "title_vi"),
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
                               cover_url=cover_url, url=base_url)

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
                    text_chapters.append((chapter.title or content.title, content))
                else:
                    manga_chapters.append((chapter.title or cached[1], cached[2]))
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
                    title = chapter.title or content.title or f"Chương {chapter.index}"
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
        base_name = self.epub_basename(novel_info, url)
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
