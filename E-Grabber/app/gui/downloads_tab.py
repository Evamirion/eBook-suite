"""
Downloads / Queue manager tab for E-Grabber GUI.
Shows queued, active, paused, completed, and failed downloads with both
compact list view and expandable detailed progress/log view.
"""
import os
import customtkinter as ctk

from app.gui import theme
from tkinter import messagebox

from app.core.download_queue import DownloadQueue, QueueItem


_STATUS_META = {
    "waiting":     ("⏳ Chờ tải",   "gray60"),
    "downloading": ("⬇️ Đang tải",  "#3498db"),
    "paused":      ("⏸️ Tạm dừng",  "#f39c12"),
    "done":        ("✅ Hoàn thành", "#2ecc71"),
    "error":       ("❌ Lỗi",       "#e74c3c"),
}


class DownloadsTab(ctk.CTkFrame):
    """Tab for managing the download queue and viewing compact/detailed progress."""

    def __init__(self, master, queue: DownloadQueue, settings, **kwargs):
        super().__init__(master, **kwargs)
        self.queue = queue
        self.settings = settings
        self._selected_id = None
        self._show_detail = True
        self._widgets: dict[str, dict] = {}
        self._setup_ui()

    # ───────────────────────── UI ─────────────────────────

    def _setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ===== Toolbar =====
        bar = ctk.CTkFrame(self)
        bar.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="ew")

        ctk.CTkButton(
            bar, text="▶️ Tải lần lượt", width=130,
            fg_color="#27ae60", hover_color="#2ecc71",
            command=self.queue.start_sequential,
        ).pack(side="left", padx=(10, 4), pady=8)

        ctk.CTkButton(
            bar, text="⚡ Tải tất cả", width=120,
            fg_color=theme.accent(), hover_color=theme.accent_hover(),
            command=self.queue.start_all,
        ).pack(side="left", padx=4, pady=8)

        ctk.CTkButton(
            bar, text="⏸️ Dừng tất cả", width=120,
            fg_color="#e67e22", hover_color="#d35400",
            command=self.queue.stop_all,
        ).pack(side="left", padx=4, pady=8)

        ctk.CTkLabel(bar, text="|", text_color="gray40").pack(side="left", padx=6)

        self.item_toggle_btn = ctk.CTkButton(
            bar, text="▶️ Tiếp tục", width=105,
            command=self._on_toggle_selected, state="disabled",
        )
        self.item_toggle_btn.pack(side="left", padx=4, pady=8)

        self.up_btn = ctk.CTkButton(
            bar, text="⬆️", width=38, fg_color="gray30", hover_color="gray25",
            command=lambda: self._on_move(-1), state="disabled",
        )
        self.up_btn.pack(side="left", padx=2, pady=8)

        self.down_btn = ctk.CTkButton(
            bar, text="⬇️", width=38, fg_color="gray30", hover_color="gray25",
            command=lambda: self._on_move(1), state="disabled",
        )
        self.down_btn.pack(side="left", padx=2, pady=8)

        self.remove_btn = ctk.CTkButton(
            bar, text="🗑️ Xóa", width=80, fg_color="#c0392b", hover_color="#a93226",
            command=self._on_remove_selected, state="disabled",
        )
        self.remove_btn.pack(side="left", padx=4, pady=8)

        self.detail_toggle_btn = ctk.CTkButton(
            bar, text="◀️ Thu gọn chi tiết", width=145,
            fg_color="gray30", hover_color="gray25",
            command=self._on_toggle_detail,
        )
        self.detail_toggle_btn.pack(side="right", padx=(4, 10), pady=8)

        ctk.CTkButton(
            bar, text="🧹 Xóa đã xong", width=120,
            fg_color="gray30", hover_color="gray25",
            command=self.queue.clear_done,
        ).pack(side="right", padx=4, pady=8)

        # ===== 2-Column Vertical Split: Left (compact list) | Right (detail + logs) =====
        self.split = ctk.CTkFrame(self, fg_color="transparent")
        self.split.grid(row=1, column=0, padx=10, pady=(5, 10), sticky="nsew")
        self.split.grid_columnconfigure((0, 1), weight=1, uniform="dl_split")
        self.split.grid_rowconfigure(0, weight=1)

        self.list_frame = ctk.CTkScrollableFrame(
            self.split, label_text="📋 Danh sách hàng đợi tải (Thu gọn)"
        )
        self.list_frame.grid(row=0, column=0, padx=(0, 5), sticky="nsew")
        self.list_frame.grid_columnconfigure(0, weight=1)

        self.detail_frame = ctk.CTkFrame(self.split)
        self.detail_frame.grid(row=0, column=1, padx=(5, 0), sticky="nsew")
        self.detail_frame.grid_columnconfigure(0, weight=1)
        self.detail_frame.grid_rowconfigure(3, weight=1)

        det_head = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        det_head.grid(row=0, column=0, padx=10, pady=(8, 4), sticky="ew")
        det_head.grid_columnconfigure(0, weight=1)

        self.det_title = ctk.CTkLabel(
            det_head, text="📊 Chi tiết tiến trình — Chọn một truyện ở bên trái",
            font=("", 14, "bold"), anchor="w", wraplength=420, justify="left",
        )
        self.det_title.grid(row=0, column=0, sticky="w")

        self.det_open_btn = ctk.CTkButton(
            det_head, text="📂 Mở thư mục", width=120,
            command=self._on_open_dir, state="disabled",
        )
        self.det_open_btn.grid(row=0, column=1, padx=(8, 0), sticky="e")

        self.det_bar = ctk.CTkProgressBar(self.detail_frame)
        self.det_bar.grid(row=1, column=0, padx=10, pady=4, sticky="ew")
        self.det_bar.set(0)

        self.det_status = ctk.CTkLabel(
            self.detail_frame, text="Chưa chọn mục nào.", anchor="w",
            justify="left", wraplength=520, text_color="gray",
        )
        self.det_status.grid(row=2, column=0, padx=10, pady=(0, 4), sticky="ew")

        self.det_log = ctk.CTkTextbox(self.detail_frame)
        self.det_log.grid(row=3, column=0, padx=10, pady=(0, 10), sticky="nsew")
        self.det_log.configure(state="disabled")

        self.rebuild_list()

    # ───────────────────────── queue sync ─────────────────────────

    def handle_queue_event(self, item_id: str | None, structural: bool):
        """Called from Queue threads; marshals to Tk main thread."""
        self.after(0, lambda: self._apply_queue_event(item_id, structural))

    def _apply_queue_event(self, item_id: str | None, structural: bool):
        if structural or not self._widgets:
            self.rebuild_list()
        elif item_id and item_id in self._widgets:
            item = self.queue.get_item(item_id)
            if item:
                self._update_card(item)
        else:
            for item in list(self.queue.items):
                if item.id in self._widgets:
                    self._update_card(item)

        if self._selected_id and (item_id is None or item_id == self._selected_id):
            self._render_detail()
        self._update_buttons()

    def rebuild_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        self._widgets.clear()

        items = list(self.queue.items)
        if not items:
            ctk.CTkLabel(
                self.list_frame,
                text="📭 Hàng đợi tải đang trống.\nHãy vào thẻ 'Tự động' hoặc 'Thủ công' và nhấn '➕ Thêm vào chờ tải'!",
                text_color="gray", font=("", 13),
            ).grid(row=0, column=0, padx=10, pady=30)
            self._selected_id = None
            self._render_detail()
            self._update_buttons()
            return

        if self._selected_id and not any(x.id == self._selected_id for x in items):
            self._selected_id = None
        if self._selected_id is None:
            self._selected_id = items[0].id

        for row, item in enumerate(items):
            self._create_card(row, item)

        self._render_detail()
        self._update_buttons()

    def _create_card(self, row: int, item: QueueItem):
        selected = item.id == self._selected_id
        card = ctk.CTkFrame(
            self.list_frame, cursor="hand2",
            border_width=2, border_color=theme.accent() if selected else "gray25",
        )
        card.grid(row=row, column=0, padx=4, pady=3, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        badge = ctk.CTkLabel(card, text="", width=110, anchor="w", font=("", 12, "bold"))
        badge.grid(row=0, column=0, padx=(10, 6), pady=(6, 2), sticky="w")

        title = ctk.CTkLabel(card, text=item.title, font=("", 13, "bold"), anchor="w")
        title.grid(row=0, column=1, padx=4, pady=(6, 2), sticky="ew")

        pct_lbl = ctk.CTkLabel(card, text="", width=130, anchor="e", font=("", 12))
        pct_lbl.grid(row=0, column=2, padx=(6, 10), pady=(6, 2), sticky="e")

        bar = ctk.CTkProgressBar(card, height=8)
        bar.grid(row=1, column=0, columnspan=2, padx=(10, 8), pady=(2, 6), sticky="ew")

        msg_lbl = ctk.CTkLabel(card, text="", text_color="gray", font=("", 11), anchor="w")
        msg_lbl.grid(row=1, column=2, padx=(6, 10), pady=(0, 6), sticky="e")

        self._widgets[item.id] = {
            "card": card,
            "badge": badge,
            "title": title,
            "pct": pct_lbl,
            "bar": bar,
            "msg": msg_lbl,
        }
        self._apply_card_layout(item.id)
        self._update_card(item)

        for w in (card, badge, title, pct_lbl, bar, msg_lbl):
            w.bind("<Button-1>", lambda _e, iid=item.id: self._select(iid))

    def _apply_card_layout(self, item_id: str):
        w = self._widgets.get(item_id)
        if not w:
            return
        if self._show_detail:
            w["msg"].grid_remove()
            w["bar"].grid(row=1, column=0, columnspan=3, padx=10, pady=(2, 8), sticky="ew")
        else:
            w["bar"].grid(row=1, column=0, columnspan=2, padx=(10, 8), pady=(2, 6), sticky="ew")
            w["msg"].grid(row=1, column=2, padx=(6, 10), pady=(0, 6), sticky="e")

    def _update_card(self, item: QueueItem):
        w = self._widgets.get(item.id)
        if not w:
            return
        label, color = _STATUS_META.get(item.status, ("⏳ Chờ", "gray"))
        w["badge"].configure(text=label, text_color=color)
        w["title"].configure(text=item.title)
        chap_txt = f"{item.current_chapter}/{item.total_chapters}" if item.total_chapters else "-"
        w["pct"].configure(text=f"{item.progress:5.1f}%  ({chap_txt})")
        w["bar"].set(max(0.0, min(1.0, item.progress / 100.0)))
        if not self._show_detail:
            w["msg"].configure(text=(item.status_message or "")[:55])

    def _select(self, item_id: str):
        prev = self._selected_id
        self._selected_id = item_id
        for iid in (prev, item_id):
            if iid and iid in self._widgets:
                card = self._widgets[iid]["card"]
                if card.winfo_exists():
                    card.configure(border_color=theme.accent() if iid == item_id else "gray25")
        self._render_detail()
        self._update_buttons()

    def _render_detail(self):
        item = self.queue.get_item(self._selected_id) if self._selected_id else None
        if not item:
            self.det_title.configure(text="📊 Chi tiết tiến trình — Chưa chọn mục nào")
            self.det_bar.set(0)
            self.det_status.configure(text="Chưa có dữ liệu.")
            self.det_open_btn.configure(state="disabled")
            self.det_log.configure(state="normal")
            self.det_log.delete("1.0", "end")
            self.det_log.configure(state="disabled")
            return

        label, _ = _STATUS_META.get(item.status, ("", "gray"))
        self.det_title.configure(text=f"📊 {item.title}  [{label}]")
        self.det_bar.set(max(0.0, min(1.0, item.progress / 100.0)))
        self.det_status.configure(
            text=f"{item.status_message}   •   Tiến độ: {item.progress:.1f}% ({item.current_chapter}/{item.total_chapters} chương)   •   {item.url}"
        )
        can_open = bool(item.epub_path and os.path.exists(item.epub_path))
        self.det_open_btn.configure(state="normal" if can_open else "disabled")

        self.det_log.configure(state="normal")
        self.det_log.delete("1.0", "end")
        self.det_log.insert("1.0", "\n".join(item.logs))
        self.det_log.see("end")
        self.det_log.configure(state="disabled")

    def _update_buttons(self):
        item = self.queue.get_item(self._selected_id) if self._selected_id else None
        if not item:
            for b in (self.item_toggle_btn, self.up_btn, self.down_btn, self.remove_btn):
                b.configure(state="disabled")
            return

        self.up_btn.configure(state="normal")
        self.down_btn.configure(state="normal")
        self.remove_btn.configure(state="normal")

        if item.status == "downloading":
            self.item_toggle_btn.configure(state="normal", text="⏸️ Dừng")
        elif item.status in ("waiting", "paused", "error"):
            self.item_toggle_btn.configure(state="normal", text="▶️ Tải mục này")
        else:
            self.item_toggle_btn.configure(state="disabled", text="✅ Đã xong")

    # ───────────────────────── actions ─────────────────────────

    def _on_toggle_selected(self):
        item = self.queue.get_item(self._selected_id) if self._selected_id else None
        if not item:
            return
        if item.status == "downloading":
            self.queue.pause_item(item.id)
        else:
            self.queue.resume_item(item.id)

    def _on_move(self, delta: int):
        if self._selected_id:
            self.queue.move_item(self._selected_id, delta)

    def _on_remove_selected(self):
        if self._selected_id:
            self.queue.remove_item(self._selected_id)

    def _on_toggle_detail(self):
        self._show_detail = not self._show_detail
        if self._show_detail:
            self.split.grid_columnconfigure(1, weight=1, uniform="dl_split")
            self.list_frame.grid(row=0, column=0, columnspan=1, padx=(0, 5), sticky="nsew")
            self.detail_frame.grid()
            self.detail_toggle_btn.configure(text="◀️ Thu gọn chi tiết")
        else:
            self.detail_frame.grid_remove()
            self.split.grid_columnconfigure(1, weight=0, uniform="")
            self.list_frame.grid(row=0, column=0, columnspan=2, padx=0, sticky="nsew")
            self.detail_toggle_btn.configure(text="▶️ Hiện chi tiết")
        for item in list(self.queue.items):
            if item.id in self._widgets:
                self._apply_card_layout(item.id)
                self._update_card(item)

    def _on_open_dir(self):
        item = self.queue.get_item(self._selected_id) if self._selected_id else None
        if not item:
            return
        path = item.epub_path or self.settings.download_dir
        folder = os.path.dirname(path) if os.path.isfile(path) else path
        if folder and os.path.isdir(folder):
            os.startfile(folder)
        else:
            messagebox.showwarning("Cảnh báo", "Thư mục không tồn tại.")
