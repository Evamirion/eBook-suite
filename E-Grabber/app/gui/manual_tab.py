"""
Manual download tab for E-Grabber GUI.
For websites without an extension.
Layout: inputs on the left (scrollable), generated chapter list on the right.
"""
import os
import threading
import customtkinter as ctk

from app.gui import theme
from tkinter import messagebox

from app.core import generic_parser, title_romanizer
from app.core.downloader import Downloader
from app.extensions.base import ChapterInfo
from app.gui.chapter_list import ChapterList

STATUS_OPTIONS = ["Còn tiếp", "Tạm dừng", "Hoàn thành"]


class ManualTab(ctk.CTkFrame):
    """Tab for manual novel/manga downloading with URL templates and CSS selectors."""

    def __init__(self, master, downloader: Downloader, settings,
                 download_queue=None, open_downloads=None, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.downloader = downloader
        self.settings = settings
        self.download_queue = download_queue
        self.open_downloads = open_downloads
        self.translator = None   # set by MainWindow
        self._chapters: list[ChapterInfo] = []
        self._epub_path = ""
        self._setup_ui()

    # ───────────────────────── UI ─────────────────────────

    def _section(self, parent, row, title):
        frame = ctk.CTkFrame(parent)
        frame.grid(row=row, column=0, padx=5, pady=5, sticky="ew")
        frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(frame, text=title, font=("", 13, "bold")).grid(
            row=0, column=0, columnspan=4, padx=10, pady=(8, 4), sticky="w")
        return frame

    def _setup_ui(self):
        self.grid_columnconfigure((0, 1), weight=1, uniform="split")
        self.grid_rowconfigure(0, weight=1)

        # ===================== LEFT: inputs & actions =====================
        left = ctk.CTkScrollableFrame(self)
        left.grid(row=0, column=0, padx=(10, 5), pady=10, sticky="nsew")
        left.grid_columnconfigure(0, weight=1)

        # ---- URL + range + search button ----
        url = self._section(left, 0, "🔗 Đường dẫn mẫu & phạm vi chương:")
        ctk.CTkLabel(url, text="URL mẫu:").grid(row=1, column=0, padx=10, pady=4, sticky="w")
        self.url_entry = ctk.CTkEntry(
            url, placeholder_text="https://www.qb5.io/xs-170/du-{0}.html  hoặc  https://site.com/truyen"
        )
        self.url_entry.grid(row=1, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(
            url,
            text="💡 Dùng {0} làm vị trí số chương (vd: .../du-{0}.html). Nếu không có {0} sẽ nối /{số}.",
            text_color="gray", justify="left", anchor="w", wraplength=490,
        ).grid(row=2, column=0, columnspan=4, padx=10, pady=(0, 4), sticky="w")

        range_row = ctk.CTkFrame(url, fg_color="transparent")
        range_row.grid(row=3, column=0, columnspan=4, padx=5, pady=(0, 8), sticky="ew")
        ctk.CTkLabel(range_row, text="Từ:").pack(side="left", padx=(5, 4))
        self.start_entry = ctk.CTkEntry(range_row, width=65, placeholder_text="1")
        self.start_entry.pack(side="left", padx=4)
        ctk.CTkLabel(range_row, text="Đến:").pack(side="left", padx=(8, 4))
        self.end_entry = ctk.CTkEntry(range_row, width=65, placeholder_text="100")
        self.end_entry.pack(side="left", padx=4)
        ctk.CTkLabel(range_row, text="Delay (ms):").pack(side="left", padx=(8, 4))
        self.delay_entry = ctk.CTkEntry(range_row, width=65)
        self.delay_entry.pack(side="left", padx=4)
        self.delay_entry.insert(0, str(self.settings.default_delay_ms))

        self.search_btn = ctk.CTkButton(
            range_row, text="🔍 Tìm kiếm chương", width=145,
            command=self._on_find_chapters,
        )
        self.search_btn.pack(side="right", padx=5)

        # ---- HTML elements ----
        sel = self._section(left, 1, "🧩 HTML element của chương (CSS selector):")
        self.auto_detect_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(sel, text="Tự động dò tìm tiêu đề và nội dung chương (dùng nhóm thẻ trong Cài đặt)",
                        variable=self.auto_detect_var,
                        command=self._on_auto_detect_change).grid(
            row=1, column=0, columnspan=4, padx=10, pady=(2, 6), sticky="w")

        ctk.CTkLabel(sel, text="Tiêu đề chương:").grid(row=2, column=0, padx=10, pady=4, sticky="w")
        self.title_sel_entry = ctk.CTkEntry(sel, placeholder_text="vd: h2.chapter-title  hoặc  h1")
        self.title_sel_entry.grid(row=2, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(sel, text="Nội dung chương:").grid(row=3, column=0, padx=10, pady=4, sticky="w")
        self.content_sel_entry = ctk.CTkEntry(sel, placeholder_text="vd: div#chapter-c  hoặc  .chapter-content")
        self.content_sel_entry.grid(row=3, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(sel, text="Mục lục (CSS):").grid(row=4, column=0, padx=10, pady=4, sticky="w")
        self.toc_sel_entry = ctk.CTkEntry(sel, placeholder_text="Không bắt buộc – vd: #list  hoặc  .listmain")
        self.toc_sel_entry.grid(row=4, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        self.sel_hint = ctk.CTkLabel(
            sel, text="", text_color="gray", justify="left", anchor="w", wraplength=480)
        self.sel_hint.grid(row=5, column=0, columnspan=4, padx=10, pady=(0, 8), sticky="w")

        # ---- Novel info ----
        info = self._section(left, 2, "📝 Thông tin truyện:")
        ctk.CTkLabel(info, text="Tên truyện:").grid(row=1, column=0, padx=10, pady=4, sticky="w")
        self.title_entry = ctk.CTkEntry(info, placeholder_text="Nhập tên truyện...")
        self.title_entry.grid(row=1, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(info, text="Tác giả:").grid(row=2, column=0, padx=10, pady=4, sticky="w")
        self.author_entry = ctk.CTkEntry(info, placeholder_text="Nhập tên tác giả...")
        self.author_entry.grid(row=2, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(info, text="Ảnh bìa (URL):").grid(row=3, column=0, padx=10, pady=4, sticky="w")
        self.cover_entry = ctk.CTkEntry(info, placeholder_text="Đường dẫn ảnh bìa (tùy chọn)...")
        self.cover_entry.grid(row=3, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(info, text="Thể loại:").grid(row=4, column=0, padx=10, pady=4, sticky="w")
        self.genres_entry = ctk.CTkEntry(info, placeholder_text="Cách nhau bởi dấu phẩy – vd: Tiên hiệp, Huyền huyễn")
        self.genres_entry.grid(row=4, column=1, columnspan=3, padx=(0, 10), pady=4, sticky="ew")

        ctk.CTkLabel(info, text="Tình trạng:").grid(row=5, column=0, padx=10, pady=4, sticky="w")
        self.status_var = ctk.StringVar(value=STATUS_OPTIONS[0])
        ctk.CTkOptionMenu(info, values=STATUS_OPTIONS, variable=self.status_var, width=150).grid(
            row=5, column=1, padx=(0, 10), pady=4, sticky="w")
        ctk.CTkLabel(info, text="(chỉ để ghi chú thông tin)", text_color="gray").grid(
            row=5, column=2, columnspan=2, padx=(0, 10), pady=4, sticky="w")

        ctk.CTkLabel(info, text="Lời dẫn:").grid(row=6, column=0, padx=10, pady=4, sticky="nw")
        self.desc_text = ctk.CTkTextbox(info, height=80)
        self.desc_text.grid(row=6, column=1, columnspan=3, padx=(0, 10), pady=(4, 10), sticky="ew")

        # ---- Actions ----
        act = ctk.CTkFrame(left)
        act.grid(row=3, column=0, padx=5, pady=5, sticky="ew")
        act.grid_columnconfigure((0, 1), weight=1)

        self.download_btn = ctk.CTkButton(
            act, text="⬇️ Bắt đầu tải",
            fg_color="#27ae60", hover_color="#2ecc71", command=self._on_download)
        self.download_btn.grid(row=0, column=0, padx=(10, 4), pady=(10, 4), sticky="ew")

        self.queue_btn = ctk.CTkButton(
            act, text="➕ Thêm vào chờ tải",
            fg_color=theme.accent(), hover_color=theme.accent_hover(), command=self._on_add_to_queue)
        self.queue_btn.grid(row=0, column=1, padx=(4, 10), pady=(10, 4), sticky="ew")

        self.open_dir_btn = ctk.CTkButton(
            act, text="📂 Mở thư mục", fg_color="gray30", hover_color="gray25",
            command=self._on_open_dir)
        self.open_dir_btn.grid(row=1, column=0, padx=(10, 4), pady=(4, 10), sticky="ew")

        if self.open_downloads:
            ctk.CTkButton(
                act, text="📊 Mở Tiến trình tải",
                fg_color="gray30", hover_color="gray25",
                command=self.open_downloads,
            ).grid(row=1, column=1, padx=(4, 10), pady=(4, 10), sticky="ew")

        # ---- Compact status ----
        status_box = ctk.CTkFrame(left)
        status_box.grid(row=4, column=0, padx=5, pady=5, sticky="ew")
        status_box.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(
            status_box, text="Sẵn sàng", anchor="w", justify="left", wraplength=490
        )
        self.status_label.grid(row=0, column=0, padx=10, pady=8, sticky="ew")

        # ===================== RIGHT: Chapter list =====================
        self.chapter_list = ChapterList(self)
        self.chapter_list.grid(row=0, column=1, padx=(5, 10), pady=10, sticky="nsew")

        self._on_auto_detect_change()

    # ───────────────────────── events ─────────────────────────

    def _on_auto_detect_change(self):
        auto = self.auto_detect_var.get()
        state = "disabled" if auto else "normal"
        self.title_sel_entry.configure(state=state)
        self.content_sel_entry.configure(state=state)
        self.toc_sel_entry.configure(state=state)
        if auto:
            self.sel_hint.configure(
                text="Ưu tiên dò theo nhóm CSS selector đã cấu hình trong Cài đặt (tiêu đề, nội dung, mục lục), "
                     "sau đó tự đoán.")
        else:
            self.sel_hint.configure(
                text="Nhập CSS selector (F12 → chuột phải vào phần tử → Copy selector). "
                     "Bắt buộc có ô Nội dung; ô Tiêu đề để trống sẽ dùng 'Chương x'; "
                     "ô Mục lục để trống sẽ dùng mẫu trong Cài đặt.")

    def _toc_selectors(self) -> list[str]:
        user = "" if self.auto_detect_var.get() else self.toc_sel_entry.get().strip()
        conf = self.settings.get("auto_toc_selectors", "") or ""
        sels = [s.strip() for s in user.split(",") if s.strip()]
        sels += [s.strip() for s in conf.split(",") if s.strip() and s.strip() not in sels]
        return sels

    def _parse_range(self, require: bool = True):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập đường dẫn mẫu.")
            return None
        s_txt, e_txt = self.start_entry.get().strip(), self.end_entry.get().strip()
        if not require and not s_txt and not e_txt:
            return url, None, None
        try:
            start_num = int(s_txt) if s_txt else 1
            end_num = int(e_txt) if e_txt else (None if not require else int(e_txt))
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập phạm vi chương hợp lệ.")
            return None
        if end_num is not None and start_num > end_num:
            messagebox.showwarning("Cảnh báo", "Chương bắt đầu phải nhỏ hơn chương kết thúc.")
            return None
        return url, start_num, end_num

    def _show_chapters(self, url):
        title = self.title_entry.get().strip()
        done = self.downloader.cached_urls(title, self._chapters, url) if title else set()
        self.chapter_list.set_chapters(self._chapters, done)

    def _on_find_chapters(self):
        url = self.url_entry.get().strip()
        if "{0}" in url:
            parsed = self._parse_range(require=True)
            if not parsed:
                return
            url, start_num, end_num = parsed
            self._chapters = self.downloader.build_manual_chapters(url, start_num, end_num)
            self._show_chapters(url)
            self.status_label.configure(
                text=f"🔍 Đã tạo {len(self._chapters)} chương ({start_num} → {end_num}).")
            return

        # No {0}: treat the URL as a table-of-contents page
        parsed = self._parse_range(require=False)
        if not parsed:
            return
        url, start_num, end_num = parsed
        selectors = self._toc_selectors()
        self.search_btn.configure(state="disabled", text="⏳ Đang quét...")
        self.status_label.configure(text="Đang đọc trang mục lục...")

        def work():
            try:
                session = self.downloader._create_session()
                html = generic_parser.fetch_html(url, session, self.settings.timeout)
                toc = generic_parser.extract_toc(html, url, selectors)
                err = None
            except Exception as e:
                toc, err = [], str(e)
            self.after(0, lambda: self._on_toc_done(url, start_num, end_num, toc, err))

        threading.Thread(target=work, daemon=True).start()

    def _on_toc_done(self, url, start_num, end_num, toc, err):
        self.search_btn.configure(state="normal", text="🔍 Tìm kiếm chương")
        if toc:
            chapters = [ChapterInfo(index=i + 1, title=t, url=u) for i, (t, u) in enumerate(toc)]
            if start_num is not None:
                last = end_num if end_num is not None else len(chapters)
                chapters = [c for c in chapters if start_num <= c.index <= last]
            self._chapters = chapters
            self._show_chapters(url)
            self.status_label.configure(
                text=f"🔍 Tìm thấy {len(toc)} chương trong mục lục, hiển thị {len(chapters)}.")
            return
        # Fallback: base_url/{n}
        if start_num is not None and end_num is not None:
            self._chapters = self.downloader.build_manual_chapters(url, start_num, end_num)
            self._show_chapters(url)
            self.status_label.configure(
                text=f"⚠️ Không đọc được mục lục{' (' + err + ')' if err else ''} – "
                     f"đã tạo {len(self._chapters)} chương theo dạng URL/số.")
        else:
            self.status_label.configure(text=f"❌ Không tìm thấy chương nào{': ' + err if err else ''}.")
            messagebox.showwarning(
                "Không tìm thấy mục lục",
                "Không tìm thấy danh sách chương trên trang này.\n\n"
                "• Nhập CSS Mục lục (bỏ tích Tự động dò tìm), hoặc\n"
                "• Dùng URL mẫu có {0} kèm Từ/Đến chương.")

    def _collect_params(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập đường dẫn mẫu.")
            return None
        if self._chapters:
            start_num, end_num = self._chapters[0].index, self._chapters[-1].index
        else:
            parsed = self._parse_range(require=True)
            if not parsed:
                return None
            url, start_num, end_num = parsed

        auto_detect = self.auto_detect_var.get()
        title_sel = self.title_sel_entry.get().strip()
        content_sel = self.content_sel_entry.get().strip()
        if not auto_detect and not content_sel:
            messagebox.showwarning(
                "Cảnh báo",
                "Hãy nhập HTML element cho nội dung chương hoặc tích 'Tự động dò tìm'.")
            return None

        try:
            delay_ms = int(self.delay_entry.get() or self.settings.default_delay_ms)
        except ValueError:
            delay_ms = self.settings.default_delay_ms

        chapters = list(self._chapters) if self._chapters else \
            self.downloader.build_manual_chapters(url, start_num, end_num)
        selected = self.chapter_list.selected_chapters() if self._chapters else list(chapters)
        if not selected:
            messagebox.showwarning("Cảnh báo", "Hãy tích chọn ít nhất 1 chương.")
            return None

        title = self.title_entry.get().strip() or "Truyện không tên"
        genres = [g.strip() for g in self.genres_entry.get().split(",") if g.strip()]
        title_mode = self._ask_title_mode(title, url)
        return {
            "base_url": url,
            "start_num": start_num,
            "end_num": end_num,
            "title": title,
            "author": self.author_entry.get().strip() or "Không rõ",
            "cover_url": self.cover_entry.get().strip(),
            "description": self.desc_text.get("1.0", "end").strip(),
            "delay_ms": delay_ms,
            "auto_scan": False,
            "auto_detect": auto_detect,
            "title_selector": title_sel,
            "content_selector": content_sel,
            "chapters": chapters,
            "selected": selected,
            "genres": genres,
            "novel_status": self.status_var.get(),
            "title_mode": title_mode,
        }

    def _ask_title_mode(self, title: str, url: str) -> str:
        """Title conversion mode; asks the user when the title language is unknown."""
        tr = self.translator
        if tr is None or not tr.enabled:
            return ""
        mode = title_romanizer.auto_mode(title, None, url)
        if mode:
            return mode
        from app.gui.title_mode_dialog import ask_title_mode
        return ask_title_mode(self, title, tr) or ""

    def clear_form(self):
        """Reset all fields and generated chapter list after queueing/starting download."""
        self._chapters = []
        self.url_entry.delete(0, "end")
        self.start_entry.delete(0, "end")
        self.end_entry.delete(0, "end")
        self.title_sel_entry.configure(state="normal")
        self.content_sel_entry.configure(state="normal")
        self.toc_sel_entry.configure(state="normal")
        self.title_sel_entry.delete(0, "end")
        self.content_sel_entry.delete(0, "end")
        self.toc_sel_entry.delete(0, "end")
        self._on_auto_detect_change()
        self.title_entry.delete(0, "end")
        self.author_entry.delete(0, "end")
        self.cover_entry.delete(0, "end")
        self.genres_entry.delete(0, "end")
        self.status_var.set(STATUS_OPTIONS[0])
        self.desc_text.delete("1.0", "end")
        self.chapter_list.clear()

    def _on_add_to_queue(self):
        params = self._collect_params()
        if not params or not self.download_queue:
            return
        title = params["title"]
        count = len(params["selected"])
        self.download_queue.add_manual(**params, start_now=False)
        self.clear_form()
        self.status_label.configure(
            text=f"✅ Đã thêm '{title}' ({count} chương) vào danh sách chờ tải."
        )

    def _on_download(self):
        params = self._collect_params()
        if not params:
            return
        title = params["title"]
        if self.download_queue:
            self.download_queue.add_manual(**params, start_now=True)
            self.clear_form()
            self.status_label.configure(text=f"⬇️ Đang tải '{title}' trong thẻ Tiến trình tải...")
            if self.open_downloads:
                self.open_downloads()
            return

        self.downloader.start_manual_download(
            **params,
            progress_callback=lambda t: self.after(0, lambda msg=t.status_message: self.status_label.configure(text=msg)),
            done_callback=lambda t: self.after(0, lambda task=t: self._on_fallback_done(task)),
        )
        self.clear_form()

    def _on_fallback_done(self, task):
        if task.error_message:
            self.status_label.configure(text=f"❌ {task.error_message}")
            messagebox.showerror("Lỗi", task.error_message)
        elif task.epub_path:
            self._epub_path = task.epub_path
            self.status_label.configure(text=f"✅ {task.status_message}")
            messagebox.showinfo("Thành công", f"Đã tải xong!\n{task.epub_path}")

    def _on_open_dir(self):
        path = self._epub_path or self.settings.download_dir
        folder = os.path.dirname(path) if os.path.isfile(path) else path
        if folder and os.path.isdir(folder):
            os.startfile(folder)
