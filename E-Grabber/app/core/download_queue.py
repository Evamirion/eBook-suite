"""
Download queue manager for E-Grabber.
Supports sequential ("Tải lần lượt") and parallel ("Tải tất cả") downloading,
plus per-item pause/resume, reordering, detailed logs, and disk persistence.
"""
import dataclasses
import json
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from app.core.downloader import Downloader, DownloadTask
from app.extensions.base import ChapterInfo, NovelInfo


_STATUS_ORDER = {
    "downloading": 0,
    "waiting": 1,
    "paused": 2,
    "error": 2,
    "done": 3,
}


@dataclass
class QueueItem:
    """A single queued or active download entry."""
    id: str
    title: str
    url: str
    mode: str                          # "auto" | "manual" | "update"
    status: str = "waiting"            # "waiting" | "downloading" | "paused" | "done" | "error"
    progress: float = 0.0
    current_chapter: int = 0
    total_chapters: int = 0
    status_message: str = "Đang chờ tải..."
    logs: list[str] = field(default_factory=list)
    epub_path: str = ""
    error_message: str = ""
    failed_chapters: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)
    task: Optional[DownloadTask] = None

    def append_log(self, msg: str):
        if not msg:
            return
        if self.logs and self.logs[-1] == msg:
            return
        self.logs.append(msg)
        if len(self.logs) > 500:
            self.logs = self.logs[-500:]


class DownloadQueue:
    """Manages queued novel/manga download tasks with disk persistence."""

    def __init__(self, downloader: Downloader, max_parallel: int = 3, data_dir: str = None):
        self.downloader = downloader
        self.max_parallel = max(1, int(max_parallel))
        self.queue_file = Path(data_dir) / "download_queue.json" if data_dir else None
        self.items: list[QueueItem] = []
        self.queue_mode: str = "idle"  # "idle" | "sequential" | "parallel"
        self._lock = threading.RLock()
        self.on_change: Optional[Callable[[Optional[str], bool], None]] = None
        self.on_library_changed: Optional[Callable[[], None]] = None
        if self.queue_file:
            self.load()

    # ───────────────────────── adding items ─────────────────────────

    def add_auto(
        self,
        url: str,
        novel_info: NovelInfo,
        chapters: list[ChapterInfo],
        selected: list[ChapterInfo],
        delay_ms: int = 500,
        start_now: bool = False,
    ) -> QueueItem:
        item = QueueItem(
            id=uuid.uuid4().hex[:10],
            title=novel_info.title or url,
            url=url,
            mode="auto",
            total_chapters=len(selected),
            status_message=f"Chờ tải {len(selected)} chương...",
            payload={
                "novel_info": novel_info,
                "chapters": list(chapters),
                "selected": list(selected),
                "delay_ms": delay_ms,
            },
        )
        item.append_log(f"Đã thêm vào hàng đợi: {item.title} ({len(selected)} chương)")
        ext = self.downloader.ext_manager.find_extension(url)
        self.downloader.save_novel_info_now(
            url, novel_info, chapters, ext_name=ext.name if ext else "auto",
            status="downloading" if start_now else "waiting",
        )
        return self._enqueue(item, start_now=start_now)

    def add_manual(
        self,
        base_url: str,
        start_num: int,
        end_num: int,
        title: str,
        author: str,
        description: str,
        cover_url: str,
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
        start_now: bool = False,
    ) -> QueueItem:
        all_ch = list(chapters) if chapters else self.downloader.build_manual_chapters(base_url, start_num, end_num)
        sel_ch = list(selected) if selected else all_ch
        total = len(sel_ch)
        item = QueueItem(
            id=uuid.uuid4().hex[:10],
            title=title or base_url,
            url=base_url,
            mode="manual",
            total_chapters=total,
            status_message=f"Chờ tải {total} chương ({start_num} → {end_num})...",
            payload={
                "base_url": base_url,
                "start_num": start_num,
                "end_num": end_num,
                "title": title,
                "author": author,
                "description": description,
                "cover_url": cover_url,
                "delay_ms": delay_ms,
                "auto_scan": auto_scan,
                "auto_detect": auto_detect,
                "title_selector": title_selector,
                "content_selector": content_selector,
                "chapters": all_ch,
                "selected": sel_ch,
                "genres": list(genres or []),
                "novel_status": novel_status,
                "title_mode": title_mode,
            },
        )
        item.append_log(f"Đã thêm vào hàng đợi (Thủ công): {item.title} ({total} chương)")
        ni = NovelInfo(title=title, author=author, description=description, cover_url=cover_url,
                       url=base_url, genres=list(genres or []), status=novel_status, title_mode=title_mode)
        self.downloader.save_novel_info_now(
            base_url, ni, all_ch, ext_name="manual",
            status="downloading" if start_now else "waiting",
        )
        return self._enqueue(item, start_now=start_now)

    def add_update(
        self,
        url: str,
        title: str,
        delay_ms: int = 500,
        start_now: bool = False,
    ) -> QueueItem:
        item = QueueItem(
            id=uuid.uuid4().hex[:10],
            title=title or url,
            url=url,
            mode="update",
            status_message="Chờ kiểm tra & tải chương mới...",
            payload={"url": url, "delay_ms": delay_ms},
        )
        item.append_log(f"Đã thêm vào hàng đợi (Cập nhật): {item.title}")
        return self._enqueue(item, start_now=start_now)

    def _enqueue(self, item: QueueItem, start_now: bool = False) -> QueueItem:
        with self._lock:
            self.items.append(item)
            self._sort_items()
        self._notify(item.id, structural=True)
        if start_now:
            self.resume_item(item.id)
        elif self.queue_mode in ("sequential", "parallel"):
            self._schedule()
        return item

    def _sort_items(self):
        """Keep items grouped: downloading -> waiting -> paused/error -> done."""
        self.items.sort(key=lambda x: _STATUS_ORDER.get(x.status, 9))

    @staticmethod
    def _site_key(url: str) -> str:
        try:
            return urlparse(url).netloc.lower().replace("www.", "") or "unknown"
        except Exception:
            return "unknown"

    # ───────────────────────── queue controls ─────────────────────────

    def start_sequential(self):
        """Download waiting/paused items one by one."""
        with self._lock:
            self.queue_mode = "sequential"
            for it in self.items:
                if it.status in ("paused", "error"):
                    it.status = "waiting"
                    it.error_message = ""
                    it.status_message = "Đang chờ tải (lần lượt)..."
            self._sort_items()
        self._notify(None, structural=True)
        self._schedule()

    def start_all(self):
        """Download all waiting/paused items concurrently (respecting total & per-site limits)."""
        with self._lock:
            self.queue_mode = "parallel"
            for it in self.items:
                if it.status in ("paused", "error"):
                    it.status = "waiting"
                    it.error_message = ""
                    it.status_message = "Đang chờ tải..."
            self._sort_items()
        self._notify(None, structural=True)
        self._schedule()

    def stop_all(self):
        """Pause/stop all active downloads and halt queue auto-advance."""
        with self._lock:
            self.queue_mode = "idle"
            for it in self.items:
                if it.status == "downloading" and it.task:
                    it.task.is_cancelled = True
                    it.status_message = "Đang dừng..."
                    it.append_log("Đang dừng tải...")
        self._notify(None, structural=False)

    def pause_item(self, item_id: str):
        structural = False
        with self._lock:
            it = self._get(item_id)
            if not it:
                return
            if it.status == "downloading" and it.task:
                it.task.is_cancelled = True
                it.status_message = "Đang dừng..."
                it.append_log("Người dùng yêu cầu dừng.")
            elif it.status == "waiting":
                it.status = "paused"
                it.status_message = "Đã tạm dừng."
                self._sort_items()
                structural = True
        self._notify(item_id, structural=structural)

    def resume_item(self, item_id: str):
        with self._lock:
            it = self._get(item_id)
            if not it or it.status in ("downloading", "done"):
                return
            it.error_message = ""
            self._launch_item(it)
            self._sort_items()
        self._notify(item_id, structural=True)

    def remove_item(self, item_id: str):
        with self._lock:
            it = self._get(item_id)
            if not it:
                return
            if it.status == "downloading" and it.task:
                it.task.is_cancelled = True
            self.items = [x for x in self.items if x.id != item_id]
        self._notify(None, structural=True)

    def clear_done(self):
        with self._lock:
            self.items = [x for x in self.items if x.status != "done"]
        self._notify(None, structural=True)

    def move_item(self, item_id: str, delta: int):
        with self._lock:
            idx = next((i for i, x in enumerate(self.items) if x.id == item_id), -1)
            if idx < 0:
                return
            new_idx = idx + delta
            if 0 <= new_idx < len(self.items):
                self.items[idx], self.items[new_idx] = self.items[new_idx], self.items[idx]
        self._notify(item_id, structural=True)

    def get_item(self, item_id: str) -> Optional[QueueItem]:
        with self._lock:
            return self._get(item_id)

    # ───────────────────────── scheduling ─────────────────────────

    def _get(self, item_id: str) -> Optional[QueueItem]:
        return next((x for x in self.items if x.id == item_id), None)

    def _schedule(self):
        launched = False
        with self._lock:
            if self.queue_mode == "idle":
                return
            s = getattr(self.downloader, "settings", None)
            total_limit = max(1, int(s.get("max_concurrent_total", self.max_parallel) if s else self.max_parallel))
            site_limit = max(1, int(s.get("max_concurrent_same_site", 1) if s else 1))
            if self.queue_mode == "sequential":
                total_limit = 1

            active_items = [x for x in self.items if x.status == "downloading"]
            active_total = len(active_items)
            site_counts: dict[str, int] = {}
            for x in active_items:
                sk = self._site_key(x.url)
                site_counts[sk] = site_counts.get(sk, 0) + 1

            for it in list(self.items):
                if active_total >= total_limit:
                    break
                if it.status != "waiting":
                    continue
                sk = self._site_key(it.url)
                if self.queue_mode == "parallel" and site_counts.get(sk, 0) >= site_limit:
                    continue
                self._launch_item(it)
                active_total += 1
                site_counts[sk] = site_counts.get(sk, 0) + 1
                launched = True

            if launched:
                self._sort_items()
            if active_total == 0 and not any(x.status == "waiting" for x in self.items):
                self.queue_mode = "idle"
        if launched:
            self._notify(None, structural=True)

    def _launch_item(self, it: QueueItem):
        it.status = "downloading"
        it.error_message = ""
        it.status_message = "Đang bắt đầu tải..."
        it.append_log("Bắt đầu tải...")

        def on_prog(task: DownloadTask):
            it.progress = task.progress_percent
            it.current_chapter = task.current_chapter
            it.total_chapters = task.total_chapters or it.total_chapters
            if task.status_message:
                it.status_message = task.status_message
                it.append_log(task.status_message)
            self._notify(it.id, structural=False)

        def on_done(task: DownloadTask):
            with self._lock:
                it.task = None
                it.failed_chapters = list(task.failed)
                if task.is_cancelled:
                    it.status = "paused"
                    it.status_message = "Đã tạm dừng."
                    it.append_log("Đã tạm dừng (chương đã tải được lưu cache).")
                elif task.error_message:
                    it.status = "error"
                    it.error_message = task.error_message
                    it.status_message = f"❌ {task.error_message}"
                    it.append_log(f"Lỗi: {task.error_message}")
                else:
                    it.status = "done"
                    it.progress = 100.0
                    it.epub_path = task.epub_path
                    it.status_message = task.status_message or "Hoàn thành!"
                    if task.epub_path:
                        it.append_log(f"Hoàn thành: {task.epub_path}")
                self._sort_items()
            self._notify(it.id, structural=True)
            if not task.is_cancelled and not task.error_message and self.on_library_changed:
                self.on_library_changed()
            self.save()
            self._schedule()

        p = it.payload
        if it.mode == "auto":
            it.task = self.downloader.start_auto_download(
                url=it.url,
                novel_info=p["novel_info"],
                chapters=p["chapters"],
                selected=p["selected"],
                delay_ms=p.get("delay_ms", 500),
                progress_callback=on_prog,
                done_callback=on_done,
                allow_parallel=True,
            )
        elif it.mode == "manual":
            it.task = self.downloader.start_manual_download(
                base_url=p["base_url"],
                start_num=p["start_num"],
                end_num=p["end_num"],
                title=p["title"],
                author=p["author"],
                description=p["description"],
                cover_url=p["cover_url"],
                delay_ms=p.get("delay_ms", 500),
                auto_scan=p.get("auto_scan", False),
                auto_detect=p.get("auto_detect", True),
                title_selector=p.get("title_selector", ""),
                content_selector=p.get("content_selector", ""),
                chapters=p.get("chapters"),
                selected=p.get("selected"),
                genres=p.get("genres"),
                novel_status=p.get("novel_status", ""),
                title_mode=p.get("title_mode", ""),
                progress_callback=on_prog,
                done_callback=on_done,
                allow_parallel=True,
            )
        elif it.mode == "update":
            it.task = self.downloader.start_update_download(
                url=p["url"],
                delay_ms=p.get("delay_ms", 500),
                progress_callback=on_prog,
                done_callback=on_done,
                allow_parallel=True,
            )

    def _notify(self, item_id: Optional[str], structural: bool):
        if structural:
            self.save()
        if self.on_change:
            self.on_change(item_id, structural)

    # ───────────────────────── persistence ─────────────────────────

    @staticmethod
    def _serialize_payload(mode: str, payload: dict) -> dict:
        out = dict(payload)
        if "novel_info" in out and dataclasses.is_dataclass(out["novel_info"]):
            out["novel_info"] = dataclasses.asdict(out["novel_info"])
        for key in ("chapters", "selected"):
            if key in out and isinstance(out[key], list):
                out[key] = [dataclasses.asdict(c) if dataclasses.is_dataclass(c) else c for c in out[key]]
        return out

    @staticmethod
    def _deserialize_payload(mode: str, raw: dict) -> dict:
        out = dict(raw)
        if "novel_info" in out and isinstance(out["novel_info"], dict):
            out["novel_info"] = NovelInfo(**out["novel_info"])
        for key in ("chapters", "selected"):
            if key in out and isinstance(out[key], list):
                out[key] = [ChapterInfo(**c) if isinstance(c, dict) else c for c in out[key]]
        return out

    def save(self):
        """Persist queue items to disk so unfinished downloads can be resumed after restart."""
        if not self.queue_file:
            return
        with self._lock:
            serialized = []
            for it in self.items:
                serialized.append({
                    "id": it.id,
                    "title": it.title,
                    "url": it.url,
                    "mode": it.mode,
                    "status": it.status,
                    "progress": it.progress,
                    "current_chapter": it.current_chapter,
                    "total_chapters": it.total_chapters,
                    "status_message": it.status_message,
                    "logs": it.logs[-100:],
                    "epub_path": it.epub_path,
                    "error_message": it.error_message,
                    "failed_chapters": it.failed_chapters,
                    "payload": self._serialize_payload(it.mode, it.payload),
                })
            try:
                self.queue_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self.queue_file, "w", encoding="utf-8") as f:
                    json.dump({"items": serialized}, f, ensure_ascii=False, indent=2)
            except OSError:
                pass

    def load(self):
        """Load saved queue items from disk; any 'downloading' items become 'paused'."""
        if not self.queue_file or not self.queue_file.is_file():
            return
        with self._lock:
            try:
                with open(self.queue_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError):
                return

            loaded = []
            for d in data.get("items", []):
                try:
                    mode = d.get("mode", "auto")
                    status = d.get("status", "waiting")
                    status_msg = d.get("status_message", "")
                    if status == "downloading":
                        status = "paused"
                        status_msg = "Đã tạm dừng (chờ tiếp tục sau khi mở lại app)."
                    item = QueueItem(
                        id=d["id"],
                        title=d.get("title", ""),
                        url=d.get("url", ""),
                        mode=mode,
                        status=status,
                        progress=float(d.get("progress", 0.0)),
                        current_chapter=int(d.get("current_chapter", 0)),
                        total_chapters=int(d.get("total_chapters", 0)),
                        status_message=status_msg,
                        logs=list(d.get("logs", [])),
                        epub_path=d.get("epub_path", ""),
                        error_message=d.get("error_message", ""),
                        failed_chapters=list(d.get("failed_chapters", [])),
                        payload=self._deserialize_payload(mode, d.get("payload", {})),
                    )
                    loaded.append(item)
                except Exception:
                    continue
            self.items = loaded
