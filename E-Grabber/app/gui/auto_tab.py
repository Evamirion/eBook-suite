"""
Auto download tab for E-Grabber GUI.
"""
import os
import threading
import customtkinter as ctk

from app.gui import theme
from tkinter import messagebox

from app.core.downloader import Downloader
from app.extensions.base import ChapterInfo, NovelInfo
from app.gui.chapter_list import ChapterList
from app.core.translator import html_to_text
from app.core import title_romanizer


class AutoTab(ctk.CTkFrame):
    """Tab for automatic novel/manga downloading."""

    def __init__(self, master, downloader: Downloader, settings,
                 download_queue=None, open_downloads=None, **kwargs):
        super().__init__(master, **kwargs)
        self.downloader = downloader
        self.settings = settings
        self.download_queue = download_queue
        self.open_downloads = open_downloads
        self._novel_info = None
        self._chapters: list[ChapterInfo] = []
        self.on_library_changed = None  # set by MainWindow
        self.translator = None          # set by MainWindow
        self._tr_requested = set()
        self._setup_ui()

    def load_url(self, url: str):
        """Fill the URL box and start scanning (used by the Library tab)."""
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, url)
        self._on_scan()

    def _setup_ui(self):
        self.grid_columnconfigure((0, 1), weight=1, uniform="split")
        self.grid_rowconfigure(0, weight=1)

        # ===================== LEFT: URL, info, options, actions =====================
        left = ctk.CTkScrollableFrame(self)
        left.grid(row=0, column=0, padx=(10, 5), pady=10, sticky="nsew")
        left.grid_columnconfigure(0, weight=1)

        # ---- URL Input ----
        url_frame = ctk.CTkFrame(left)
        url_frame.grid(row=0, column=0, padx=5, pady=5, sticky="ew")
        url_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(url_frame, text="🔗 Đường dẫn truyện:", font=("", 13, "bold")).grid(
            row=0, column=0, columnspan=2, padx=10, pady=(8, 4), sticky="w"
        )
        self.url_entry = ctk.CTkEntry(url_frame, placeholder_text="Nhập link trang truyện...")
        self.url_entry.grid(row=1, column=0, padx=(10, 5), pady=(0, 8), sticky="ew")

        self.scan_btn = ctk.CTkButton(
            url_frame, text="🔍 Quét chương", width=120, command=self._on_scan
        )
        self.scan_btn.grid(row=1, column=1, padx=(0, 10), pady=(0, 8))

        # ---- Novel Info ----
        info_frame = ctk.CTkFrame(left)
        info_frame.grid(row=1, column=0, padx=5, pady=5, sticky="ew")
        info_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(info_frame, text="📖 Thông tin truyện:", font=("", 13, "bold")).grid(
            row=0, column=0, padx=10, pady=(8, 4), sticky="w"
        )

        self.info_label = ctk.CTkLabel(
            info_frame, text="Chưa quét. Hãy nhập link và nhấn 'Quét chương'.",
            wraplength=500, justify="left", anchor="w"
        )
        self.info_label.grid(row=1, column=0, padx=10, pady=(0, 8), sticky="ew")

        # ---- Range & Delay ----
        options_frame = ctk.CTkFrame(left)
        options_frame.grid(row=2, column=0, padx=5, pady=5, sticky="ew")

        ctk.CTkLabel(options_frame, text="⚙️ Tùy chọn phạm vi:", font=("", 13, "bold")).grid(
            row=0, column=0, columnspan=4, padx=10, pady=(8, 4), sticky="w"
        )

        range_row = ctk.CTkFrame(options_frame, fg_color="transparent")
        range_row.grid(row=1, column=0, columnspan=4, padx=5, pady=(0, 6), sticky="w")
        ctk.CTkLabel(range_row, text="Từ:").pack(side="left", padx=(5, 4))
        self.start_entry = ctk.CTkEntry(range_row, width=70, placeholder_text="1")
        self.start_entry.pack(side="left", padx=4)
        ctk.CTkLabel(range_row, text="Đến:").pack(side="left", padx=(8, 4))
        self.end_entry = ctk.CTkEntry(range_row, width=70, placeholder_text="Cuối")
        self.end_entry.pack(side="left", padx=4)
        ctk.CTkLabel(range_row, text="Delay (ms):").pack(side="left", padx=(8, 4))
        self.delay_entry = ctk.CTkEntry(range_row, width=70)
        self.delay_entry.pack(side="left", padx=4)
        self.delay_entry.insert(0, str(self.settings.default_delay_ms))

        ctk.CTkButton(
            options_frame, text="☑ Chọn phạm vi", width=130, fg_color="gray30",
            hover_color="gray25", command=self._on_apply_range
        ).grid(row=2, column=0, padx=10, pady=(0, 10), sticky="w")

        # ---- Actions ----
        act_frame = ctk.CTkFrame(left)
        act_frame.grid(row=3, column=0, padx=5, pady=5, sticky="ew")
        act_frame.grid_columnconfigure((0, 1), weight=1)

        self.download_btn = ctk.CTkButton(
            act_frame, text="⬇️ Bắt đầu tải",
            fg_color="#27ae60", hover_color="#2ecc71",
            command=self._on_download, state="disabled"
        )
        self.download_btn.grid(row=0, column=0, padx=(10, 4), pady=(10, 4), sticky="ew")

        self.queue_btn = ctk.CTkButton(
            act_frame, text="➕ Thêm vào chờ tải",
            fg_color=theme.accent(), hover_color=theme.accent_hover(),
            command=self._on_add_to_queue, state="disabled"
        )
        self.queue_btn.grid(row=0, column=1, padx=(4, 10), pady=(10, 4), sticky="ew")

        self.open_dir_btn = ctk.CTkButton(
            act_frame, text="📂 Mở thư mục", fg_color="gray30", hover_color="gray25",
            command=self._on_open_dir, state="disabled"
        )
        self.open_dir_btn.grid(row=1, column=0, padx=(10, 4), pady=(4, 10), sticky="ew")

        if self.open_downloads:
            ctk.CTkButton(
                act_frame, text="📊 Mở Tiến trình tải",
                fg_color="gray30", hover_color="gray25",
                command=self.open_downloads,
            ).grid(row=1, column=1, padx=(4, 10), pady=(4, 10), sticky="ew")

        # ---- Status ----
        status_frame = ctk.CTkFrame(left)
        status_frame.grid(row=4, column=0, padx=5, pady=5, sticky="ew")
        status_frame.grid_columnconfigure(0, weight=1)
        self.progress_label = ctk.CTkLabel(
            status_frame, text="Sẵn sàng", anchor="w", justify="left", wraplength=500
        )
        self.progress_label.grid(row=0, column=0, padx=10, pady=8, sticky="ew")

        # ===================== RIGHT: Chapter list =====================
        self.chapter_list = ChapterList(self)
        self.chapter_list.grid(row=0, column=1, padx=(5, 10), pady=10, sticky="nsew")

    def _on_scan(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập đường dẫn truyện.")
            return

        self.scan_btn.configure(state="disabled", text="⏳ Đang quét...")
        self.info_label.configure(text="Đang quét thông tin truyện...")
        self.chapter_list.clear()
        self._log("Đang quét chương từ: " + url)

        def _scan_thread():
            result, error = self.downloader.scan_chapters(url)
            self.after(0, lambda: self._on_scan_done(result, error))

        threading.Thread(target=_scan_thread, daemon=True).start()

    def _on_scan_done(self, result, error):
        self.scan_btn.configure(state="normal", text="🔍 Quét chương")

        if error:
            self.info_label.configure(text=f"❌ Lỗi: {error}")
            self._log(f"Lỗi: {error}")
            messagebox.showerror("Lỗi", error)
            return

        novel_info, chapters = result
        self._novel_info = novel_info
        self._chapters = chapters
        self._ext = self.downloader.ext_manager.find_extension(self.url_entry.get().strip())
        self._tr_requested = set()
        self.render_info()

        # Update chapter list (mark chapters already downloaded)
        downloaded = self.downloader.cached_urls(novel_info.title, chapters, self.url_entry.get().strip())
        self.chapter_list.set_chapters(chapters, downloaded)
        if downloaded and len(downloaded) < len(chapters):
            self.chapter_list.check_not_downloaded()

        self.download_btn.configure(state="normal")
        self.queue_btn.configure(state="normal")
        msg = f"Tìm thấy {len(chapters)} chương."
        if downloaded:
            msg += f" Đã tải trước đó: {len(downloaded)} (sẽ không tải lại)."
        self._log(msg)

    def _translate_on(self) -> bool:
        """Translation applies only when enabled and the site is not a manga site."""
        tr = self.translator
        ext = getattr(self, "_ext", None)
        return tr is not None and tr.enabled and not (ext is not None and ext.is_manga)

    def render_info(self):
        """Show novel info; with translation enabled, show converted title + translated info."""
        ni = self._novel_info
        if not ni:
            return
        tr = self.translator
        on = self._translate_on()
        genres = ", ".join(ni.genres) if ni.genres else ""
        desc = html_to_text(ni.description)
        short = desc[:300] + ("…" if len(desc) > 300 else "")

        def both(text):
            if not on or not text:
                return text
            t = tr.cached(text)
            return f"{t}  ({text})" if t and t.strip() != text.strip() else text

        title_t, title_mode = None, ""
        if on:
            title_mode = ni.title_mode or title_romanizer.auto_mode(
                ni.title, getattr(self, "_ext", None), self.url_entry.get().strip())
            title_t = title_romanizer.convert_title(ni.title, title_mode, tr) if title_mode else None
        lines = [f"📖 {title_t}" if title_t and title_t != ni.title else f"📖 {ni.title}"]
        if title_t and title_t != ni.title:
            lines.append(f"      ↳ {ni.title}   [{title_romanizer.MODES.get(title_mode, '')}]")
        lines += [
            f"✍️ Tác giả: {both(ni.author)}",
            f"📚 Thể loại: {both(genres) or 'N/A'}",
            f"📊 Tình trạng: {both(ni.status) or 'N/A'}",
        ]
        if short:
            lines.append(f"📝 {(tr.cached(short) or short) if on else short}")
        self.info_label.configure(text="\n".join(lines))

        if on:
            wanted = [ni.author, genres, ni.status, short]
            if title_mode == "translate":
                wanted.append(ni.title)
            missing = [x for x in wanted
                       if x and tr.cached(x) is None and x not in self._tr_requested]
            if missing:
                self._tr_requested.update(missing)
                tr.translate_async(missing, lambda _r: self.render_info(), self)

    def _on_apply_range(self):
        if not self._chapters:
            return
        try:
            start = int(self.start_entry.get().strip() or 1)
            end = int(self.end_entry.get().strip() or len(self._chapters))
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Phạm vi chương không hợp lệ.")
            return
        self.chapter_list.check_range(start, end)

    def _prepare_download(self):
        if not self._chapters:
            messagebox.showwarning("Cảnh báo", "Chưa có danh sách chương. Hãy quét trước.")
            return None
        selected = self.chapter_list.selected_chapters()
        if not selected:
            messagebox.showwarning("Cảnh báo", "Hãy tích chọn ít nhất 1 chương.")
            return None
        try:
            delay_ms = int(self.delay_entry.get() or self.settings.default_delay_ms)
        except ValueError:
            delay_ms = self.settings.default_delay_ms
        # Title conversion: ask when the title language is unknown
        ni = self._novel_info
        if self._translate_on() and not ni.title_mode:
            mode = title_romanizer.auto_mode(ni.title, getattr(self, "_ext", None),
                                             self.url_entry.get().strip())
            if not mode:
                from app.gui.title_mode_dialog import ask_title_mode
                mode = ask_title_mode(self, ni.title, self.translator) or ""
            ni.title_mode = mode
        return selected, delay_ms

    def clear_form(self):
        """Reset scanned novel info and chapter list after queueing/starting download."""
        self._novel_info = None
        self._chapters = []
        self._tr_requested = set()
        self.url_entry.delete(0, "end")
        self.start_entry.delete(0, "end")
        self.end_entry.delete(0, "end")
        self.info_label.configure(text="Chưa quét. Hãy nhập link và nhấn 'Quét chương'.")
        self.chapter_list.clear()
        self.download_btn.configure(state="disabled")
        self.queue_btn.configure(state="disabled")

    def _on_add_to_queue(self):
        prep = self._prepare_download()
        if not prep or not self.download_queue:
            return
        selected, delay_ms = prep
        title = self._novel_info.title
        self.download_queue.add_auto(
            url=self.url_entry.get().strip(),
            novel_info=self._novel_info,
            chapters=self._chapters,
            selected=selected,
            delay_ms=delay_ms,
            start_now=False,
        )
        self.clear_form()
        self._log(f"✅ Đã thêm '{title}' ({len(selected)} chương) vào danh sách chờ tải.")

    def _on_download(self):
        prep = self._prepare_download()
        if not prep:
            return
        selected, delay_ms = prep

        if self.download_queue:
            title = self._novel_info.title
            self.download_queue.add_auto(
                url=self.url_entry.get().strip(),
                novel_info=self._novel_info,
                chapters=self._chapters,
                selected=selected,
                delay_ms=delay_ms,
                start_now=True,
            )
            self.clear_form()
            self._log(f"⬇️ Đang tải '{title}' trong thẻ Tiến trình tải...")
            if self.open_downloads:
                self.open_downloads()
            return

        self.download_btn.configure(state="disabled")
        self.scan_btn.configure(state="disabled")
        self._log(f"Bắt đầu tải {len(selected)} chương...")

        self.downloader.start_auto_download(
            url=self.url_entry.get().strip(),
            novel_info=self._novel_info,
            chapters=self._chapters,
            selected=selected,
            delay_ms=delay_ms,
            progress_callback=lambda task: self.after(0, lambda t=task: self._update_progress(t)),
            done_callback=lambda task: self.after(0, lambda t=task: self._on_download_done(t)),
        )

    def _update_progress(self, task):
        self._log(task.status_message)

    def _on_download_done(self, task):
        self.download_btn.configure(state="normal")
        self.scan_btn.configure(state="normal")

        if task.error_message:
            self._log(f"❌ {task.error_message}")
            messagebox.showerror("Lỗi", task.error_message)
        else:
            self._log(f"✅ {task.status_message}")
            self.open_dir_btn.configure(state="normal")
            if task.epub_path:
                self._epub_path = task.epub_path
                done = self.downloader.cached_urls(self._novel_info.title, self._chapters, self.url_entry.get().strip())
                prev_checked = set(self.chapter_list._checked)
                self.chapter_list.set_chapters(self._chapters, done, check_all=False)
                self.chapter_list._checked = prev_checked
                self.chapter_list._refresh()
                extra = f"\n\n⚠️ {len(task.failed)} chương lỗi: {', '.join(task.failed[:5])}" if task.failed else ""
                messagebox.showinfo("Thành công", f"Đã tải xong!\n{task.epub_path}{extra}")
            if self.on_library_changed:
                self.on_library_changed()

    def _on_open_dir(self):
        path = getattr(self, '_epub_path', '') or self.settings.download_dir
        if path:
            folder = os.path.dirname(path) if os.path.isfile(path) else path
            os.startfile(folder)

    def _log(self, message: str):
        self.progress_label.configure(text=message)
