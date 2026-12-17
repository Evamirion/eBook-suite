"""
Library management tab for E-Grabber GUI.
  - Cards with cover thumbnails
  - Check for new chapters / download them in place (incremental EPUB rebuild)
"""
import io
import os
import shutil
import threading
import time
from pathlib import Path

import customtkinter as ctk

from app.gui import theme
from tkinter import messagebox
from PIL import Image

from app.core.library import Library, LibraryEntry, detect_manga_from_dir
from app.core.downloader import Downloader
from app.core.epub_builder import EpubBuilder
from app.core.translator import html_to_text
from app.core import title_romanizer
from app.core.textutil import fold_text

THUMB = (54, 74)
BIG = (150, 205)

SORT_OPTIONS = {
    "Mới cập nhật": "updated",
    "Tên (gốc)": "title",
    "Website": "website",
    "Số chương": "chapters",
}


class LibraryTab(ctk.CTkFrame):
    """Tab for managing downloaded novels/manga library."""

    def __init__(self, master, library: Library, downloader: Downloader,
                 settings, ext_manager, **kwargs):
        super().__init__(master, **kwargs)
        self.library = library
        self.downloader = downloader
        self.settings = settings
        self.ext_manager = ext_manager
        self.open_in_auto = None          # callback(url) set by MainWindow
        self.translator = None            # set by MainWindow (display-only translation)
        self._tr_requested: set[str] = set()
        self._selected_entry_id = None
        self._covers: dict[str, Image.Image] = {}   # entry_id -> PIL image
        self._big_cover_ctk = None
        self._loading: set[str] = set()
        self._new_counts: dict[str, int] = {}
        self._thumb_labels: dict[str, ctk.CTkLabel] = {}
        self._cards: dict[str, ctk.CTkFrame] = {}
        self._dirty = False
        self._setup_ui()
        self.refresh_list()

    # ───────────────────────── UI ─────────────────────────

    def _setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self)
        header.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="ew")
        self.count_label = ctk.CTkLabel(header, text="", font=("", 13, "bold"),
                                        fg_color=theme.accent(), corner_radius=6, padx=10, pady=2)
        self.count_label.pack(side="left", padx=(10, 10), pady=8)

        self.search_entry = ctk.CTkEntry(header, width=190, placeholder_text="🔎 Tìm kiếm truyện...")
        self.search_entry.pack(side="left", padx=(0, 2), pady=8)
        self.search_entry.bind("<KeyRelease>", lambda _e: self._on_search_changed())
        ctk.CTkButton(header, text="✖", width=30, fg_color="gray30", hover_color="gray25",
                      command=self._clear_search).pack(side="left", padx=(0, 10), pady=8)

        ctk.CTkLabel(header, text="Sắp xếp:").pack(side="left", padx=(10, 4), pady=8)
        cur_sort = self.settings.get("library_sort", "updated")
        self.sort_var = ctk.StringVar(
            value=next((k for k, v in SORT_OPTIONS.items() if v == cur_sort), "Mới cập nhật"))
        ctk.CTkOptionMenu(header, values=list(SORT_OPTIONS.keys()), variable=self.sort_var,
                          width=150, command=self._on_sort_changed).pack(side="left", padx=(0, 4), pady=8)
        self.sort_desc_var = ctk.BooleanVar(value=bool(self.settings.get("library_sort_desc", False)))
        ctk.CTkCheckBox(header, text="Giảm dần", variable=self.sort_desc_var, width=90,
                        command=self._on_sort_changed).pack(side="left", padx=(4, 10), pady=8)
        ctk.CTkButton(header, text="🔄 Làm mới", width=100, command=self.refresh_list).pack(
            side="right", padx=10, pady=8)
        ctk.CTkButton(header, text="📂 Quét lại thư viện", width=150, fg_color=theme.accent(),
                      command=self._on_rescan_library).pack(side="right", padx=(0, 8), pady=8)
        self.check_all_btn = ctk.CTkButton(header, text="🔍 Kiểm tra tất cả", width=140,
                                           command=self._on_check_all)
        self.check_all_btn.pack(side="right", padx=(0, 8), pady=8)

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.grid(row=1, column=0, padx=10, pady=(5, 10), sticky="nsew")
        content.grid_columnconfigure(0, weight=2, uniform="lib")   # list: narrower
        content.grid_columnconfigure(1, weight=3, uniform="lib")   # detail: wider
        content.grid_rowconfigure(0, weight=1)

        # ---- left: list ----
        self.scroll_frame = ctk.CTkScrollableFrame(content)
        self.scroll_frame.grid(row=0, column=0, padx=(0, 5), sticky="nsew")
        self.scroll_frame.grid_columnconfigure(0, weight=1)

        # ---- right: detail ----
        detail = ctk.CTkFrame(content)
        detail.grid(row=0, column=1, padx=(5, 0), sticky="nsew")
        detail.grid_columnconfigure(1, weight=1)
        detail.grid_rowconfigure(1, weight=1)

        # Cover on the left, title + info on the right (side by side)
        self.big_cover = ctk.CTkLabel(detail, text="📖", width=BIG[0], height=BIG[1],
                                      fg_color="gray20", corner_radius=6, font=("", 40))
        self.big_cover.grid(row=0, column=0, rowspan=2, padx=10, pady=10, sticky="nw")
        self.detail_title = ctk.CTkLabel(detail, text="Chọn một truyện ở danh sách bên trái",
                                         font=("", 16, "bold"), anchor="w", justify="left",
                                         wraplength=520)
        self.detail_title.grid(row=0, column=1, padx=(0, 10), pady=(10, 4), sticky="nw")

        self.detail_text = ctk.CTkTextbox(detail, wrap="word", height=BIG[1] - 30)
        self.detail_text.grid(row=1, column=1, padx=(0, 10), pady=(0, 10), sticky="nsew")

        btns = ctk.CTkFrame(detail, fg_color="transparent")
        btns.grid(row=2, column=0, columnspan=2, padx=10, pady=(0, 5), sticky="ew")
        btns.grid_columnconfigure((0, 1, 2), weight=1)
        self.update_btn = ctk.CTkButton(btns, text="🔍 Kiểm tra cập nhật", command=self._on_check_update)
        self.update_btn.grid(row=0, column=0, padx=3, pady=3, sticky="ew")
        self.download_new_btn = ctk.CTkButton(btns, text="⬇️ Tải chương mới", fg_color="#27ae60",
                                              hover_color="#2ecc71", command=self._on_download_new)
        self.download_new_btn.grid(row=0, column=1, padx=3, pady=3, sticky="ew")
        self.pick_btn = ctk.CTkButton(btns, text="☑ Chọn chương", command=self._on_open_in_auto)
        self.pick_btn.grid(row=0, column=2, padx=3, pady=3, sticky="ew")
        self.open_btn = ctk.CTkButton(btns, text="📂 Mở thư mục", fg_color="gray30",
                                      hover_color="gray25", command=self._on_open_dir)
        self.open_btn.grid(row=1, column=0, padx=3, pady=3, sticky="ew")
        self.cancel_btn = ctk.CTkButton(btns, text="❌ Hủy tải", fg_color="gray30", hover_color="gray25",
                                        command=self._on_cancel, state="disabled")
        self.cancel_btn.grid(row=1, column=1, padx=3, pady=3, sticky="ew")
        self.delete_btn = ctk.CTkButton(btns, text="🗑️ Xóa khỏi thư viện", fg_color="#c0392b",
                                        hover_color="#a93226", command=self._on_delete_entry)
        self.delete_btn.grid(row=1, column=2, padx=3, pady=3, sticky="ew")
        self.complete_btn = ctk.CTkButton(btns, text="✅ Truyện hoàn thành", fg_color=theme.accent(),
                                          hover_color=theme.accent_hover(), command=self._on_toggle_complete)
        self.complete_btn.grid(row=2, column=0, columnspan=2, padx=3, pady=(3, 0), sticky="ew")
        self.title_mode_btn = ctk.CTkButton(btns, text="🔤 Cách chuyển tên", fg_color="gray30",
                                            hover_color="gray25", command=self._on_change_title_mode)
        self.title_mode_btn.grid(row=2, column=2, padx=3, pady=(3, 0), sticky="ew")

        self.progress_bar = ctk.CTkProgressBar(detail)
        self.progress_bar.grid(row=3, column=0, columnspan=2, padx=10, pady=(5, 2), sticky="ew")
        self.progress_bar.set(0)
        self.progress_label = ctk.CTkLabel(detail, text="", anchor="w", justify="left",
                                           wraplength=520, text_color="gray")
        self.progress_label.grid(row=4, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="ew")

        self._set_buttons()

    # ───────────────────────── list ─────────────────────────

    def refresh_list(self):
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._thumb_labels.clear()
        self._cards.clear()

        all_entries = self.library.get_all_entries()
        q = fold_text(self.search_entry.get())
        entries = [e for e in all_entries if self._matches(e, q)] if q else all_entries
        entries = self._sorted_entries(entries)
        done_count = sum(1 for e in all_entries if e.is_completed)
        if q:
            self.count_label.configure(text=f"Tìm thấy {len(entries)} / {len(all_entries)} truyện")
        else:
            self.count_label.configure(
                text=f"Tổng: {len(all_entries)} truyện" + (f"  •  ✅ {done_count} hoàn thành" if done_count else ""))
        if not entries:
            ctk.CTkLabel(self.scroll_frame,
                         text=("🔎 Không có truyện nào khớp từ khóa." if q else
                               "📭 Chưa có truyện nào trong thư viện.\nHãy tải truyện để thêm vào đây!"),
                         text_color="gray").grid(row=0, column=0, padx=10, pady=20)
            return
        self._dirty = False
        for i, entry in enumerate(entries):
            self._create_card(i, entry)
        if self._dirty:
            self.library.save()
        if self._selected_entry_id:
            self._on_select_entry(self._selected_entry_id)
        to_translate = [e.title for e in entries
                        if not self._is_manga(e) and e.title_mode == "translate" and not e.title_vi]
        self._request_translations(to_translate, self.refresh_list)

    # ───────────────────────── search ─────────────────────────

    def _matches(self, e: LibraryEntry, q: str) -> bool:
        hay = fold_text(" ".join([
            e.title or "", e.title_vi or "", e.author or "", e.author_vi or "",
            e.extension_name or "", self.downloader.site_name(e.url) if e.url else "",
            " ".join(e.genres or []), e.genres_vi or "",
        ]))
        return all(w in hay for w in q.split())

    def _on_search_changed(self):
        if getattr(self, "_search_job", None):
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self.refresh_list)

    def _clear_search(self):
        self.search_entry.delete(0, "end")
        self.refresh_list()

    def _sorted_entries(self, entries):
        mode = SORT_OPTIONS.get(self.sort_var.get(), "updated")
        desc = bool(self.sort_desc_var.get())
        if mode == "title":
            key = lambda e: (e.title or "").casefold()
        elif mode == "website":
            key = lambda e: ((e.extension_name or "").casefold(), (e.title or "").casefold())
        elif mode == "chapters":
            key = lambda e: (e.total_chapters or 0, e.downloaded_chapters or 0)
        else:  # updated: newest first by default
            return sorted(entries, key=lambda e: e.date_updated or 0, reverse=not desc)
        return sorted(entries, key=key, reverse=desc)

    def _on_sort_changed(self, *_):
        self.settings.set("library_sort", SORT_OPTIONS.get(self.sort_var.get(), "updated"))
        self.settings.set("library_sort_desc", bool(self.sort_desc_var.get()))
        self.refresh_list()

    def _on_rescan_library(self):
        summary = self.library.rescan(self.settings.download_dir)
        if self._selected_entry_id and not self.library.get_entry(self._selected_entry_id):
            self._selected_entry_id = None
            self.detail_title.configure(text="Chọn một truyện ở danh sách bên trái")
            self._set_big_cover(None)
            self.detail_text.configure(state="normal")
            self.detail_text.delete("1.0", "end")
            self.detail_text.configure(state="disabled")
        self.refresh_list()
        self._set_buttons()

        removed = summary["removed"]
        added = summary["added"]
        lines = [
            f"• Hiện có trong thư viện: {summary['kept']} truyện",
            f"• Đã xóa (thư mục không còn): {len(removed)}",
            f"• Thêm mới từ thư mục tải: {len(added)}",
        ]
        if removed:
            lines.append("\nĐã xóa: " + ", ".join(removed[:5]) + ("..." if len(removed) > 5 else ""))
        if added:
            lines.append("\nĐã thêm: " + ", ".join(added[:5]) + ("..." if len(added) > 5 else ""))
        messagebox.showinfo("Quét lại thư viện", "\n".join(lines))

    # ───────────────────────── translation ─────────────────────────

    def _tr_on(self) -> bool:
        return self.translator is not None and self.translator.enabled

    def _tr(self, text: str):
        """Cached translation if different from the original, else None."""
        if not self._tr_on() or not text:
            return None
        t = self.translator.cached(text)
        return t if t and t.strip() != text.strip() else None

    def _tr_entry(self, entry: LibraryEntry, attr: str, raw_text: str):
        """Get translation from per-novel metadata first, then in-memory translator cache.
        Manga are never translated."""
        if not self._tr_on() or not raw_text or self._is_manga(entry):
            return None
        if attr == "title_vi":
            return self._title_conv(entry)
        stored = getattr(entry, attr, "")
        if stored and stored.strip() != raw_text.strip():
            return stored
        return self._tr(raw_text)

    def _is_manga(self, entry: LibraryEntry) -> bool:
        if entry.is_manga:
            return True
        if not hasattr(self, "_manga_cache"):
            self._manga_cache = {}
        if entry.id not in self._manga_cache:
            ext = self.ext_manager.find_extension(entry.url) if entry.url and "{0}" not in entry.url else None
            is_m = bool(ext is not None and ext.is_manga)
            if ext is None and detect_manga_from_dir(entry.download_dir):
                is_m = True          # local entry without link: decided from its files
            if is_m and not entry.is_manga:
                entry.is_manga = True
                entry.title_vi = entry.author_vi = entry.description_vi = entry.genres_vi = ""
                entry.title_mode = ""
                self.library.save_novel_metadata(entry)
                self._dirty = True
            self._manga_cache[entry.id] = is_m
        return self._manga_cache[entry.id]

    def _title_conv(self, entry: LibraryEntry):
        """Converted title (Hán Việt / Hepburn / Vietnamese) for display, or None."""
        title = entry.title or ""
        mode = entry.title_mode
        if not mode:
            ext = self.ext_manager.find_extension(entry.url) if entry.url and "{0}" not in entry.url else None
            mode = title_romanizer.auto_mode(title, ext, entry.url)
            if not mode:
                # Unknown language: keep any older stored translation until the user chooses
                return entry.title_vi if entry.title_vi and entry.title_vi.strip() != title.strip() else None
            entry.title_mode = mode
            if mode in ("hanviet", "hepburn", "keep"):
                conv = title_romanizer.convert_title(title, mode)
                entry.title_vi = conv if conv and conv.strip() != title.strip() else ""
            self.library.save_novel_metadata(entry)
            self._dirty = True
        if mode == "keep":
            return None
        if entry.title_vi and entry.title_vi.strip() != title.strip():
            return entry.title_vi
        conv = title_romanizer.convert_title(title, mode, self.translator)
        if conv and conv.strip() != title.strip():
            entry.title_vi = conv
            self.library.save_novel_metadata(entry)
            self._dirty = True
            return conv
        return None

    def _on_change_title_mode(self):
        entry = self._selected()
        if not entry:
            return
        if self._is_manga(entry):
            messagebox.showinfo("Truyện tranh", "Truyện tranh không tự chuyển / dịch tên.")
            return
        from app.gui.title_mode_dialog import ask_title_mode
        mode = ask_title_mode(self, entry.title, self.translator, current=entry.title_mode)
        if not mode:
            return
        entry.title_mode = mode
        conv = title_romanizer.convert_title(entry.title, mode, self.translator, blocking=True)
        entry.title_vi = conv if conv and conv.strip() != entry.title.strip() else ""
        self.library.save()
        self.library.save_novel_metadata(entry)
        self.refresh_list()

    def _request_translations(self, texts, on_done):
        if not self._tr_on():
            return
        missing = [t for t in texts if t and self.translator.cached(t) is None
                   and t not in self._tr_requested]
        if missing:
            self._tr_requested.update(missing)
            self.translator.translate_async(missing, lambda _r: on_done(), self)

    def _create_card(self, row: int, entry: LibraryEntry):
        selected = entry.id == self._selected_entry_id
        card = ctk.CTkFrame(self.scroll_frame, cursor="hand2",
                            border_width=2, border_color=theme.accent() if selected else "gray25")
        card.grid(row=row, column=0, padx=3, pady=3, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        self._cards[entry.id] = card

        thumb = ctk.CTkLabel(card, text="📖", width=THUMB[0], height=THUMB[1],
                             fg_color="gray20", corner_radius=4)
        thumb.grid(row=0, column=0, rowspan=3, padx=6, pady=6)
        self._thumb_labels[entry.id] = thumb
        self._show_cover(entry)

        title_tr = self._tr_entry(entry, "title_vi", entry.title)
        title = ctk.CTkLabel(card, text=f"{title_tr}  ·  {entry.title}" if title_tr else entry.title,
                             font=("", 13, "bold"), anchor="w")
        title.grid(row=0, column=1, padx=(0, 8), pady=(6, 0), sticky="w")

        txt = f"📊 {entry.downloaded_chapters}/{entry.total_chapters} chương  •  🌐 {entry.extension_name}"
        new = self._new_counts.get(entry.id)
        if new:
            txt += f"  •  🆕 {new} chương mới"
        elif entry.total_chapters and entry.downloaded_chapters >= entry.total_chapters:
            txt += "  ✅"
        info = ctk.CTkLabel(card, text=txt, text_color="#f0b429" if new else "gray",
                            font=("", 11), anchor="w")
        info.grid(row=1, column=1, padx=(0, 8), sticky="w")

        bar = ctk.CTkProgressBar(card, height=5)
        bar.grid(row=2, column=1, padx=(0, 10), pady=(0, 6), sticky="ew")
        bar.set(entry.downloaded_chapters / max(entry.total_chapters, 1))

        for w in (card, thumb, title, info, bar):
            w.bind("<Button-1>", lambda e, eid=entry.id: self._on_select_entry(eid))

    # ───────────────────────── covers ─────────────────────────

    def _show_cover(self, entry: LibraryEntry):
        img = self._covers.get(entry.id)
        if img is not None:
            self._apply_cover(entry.id, img)
        elif entry.id not in self._loading:
            self._loading.add(entry.id)
            threading.Thread(target=self._load_cover, args=(entry,), daemon=True).start()

    def _load_cover(self, entry: LibraryEntry):
        img = None
        try:
            path = Path(entry.cover_path) if entry.cover_path else None
            if not (path and path.is_file()) and entry.download_dir:
                path = Path(entry.download_dir) / "cover.jpg"

            data = None
            from_local = False
            if path and path.is_file():
                try:
                    raw = path.read_bytes()
                    img = Image.open(io.BytesIO(raw))
                    img.load()
                    from_local = True
                except Exception:
                    img = None

            if img is None and entry.cover_url:
                ext = self.ext_manager.find_extension(entry.url)
                headers = ext.get_image_headers(entry.url) if ext else {}
                data = EpubBuilder.download_image(entry.cover_url, headers=headers, timeout=15)

            if img is None and not data:
                data = EpubBuilder.get_fallback_cover(self.settings.app_dir)

            if img is None and data:
                img = Image.open(io.BytesIO(data))
                img.load()
                if not from_local and entry.download_dir and os.path.isdir(entry.download_dir):
                    save_path = Path(entry.download_dir) / "cover.jpg"
                    save_path.write_bytes(data)
                    entry.cover_path = str(save_path)
                    self.after(0, self.library.save)

            if img is not None:
                self._covers[entry.id] = img.convert("RGB")
                self.after(0, lambda eid=entry.id, cimg=self._covers[entry.id]: self._apply_cover(eid, cimg))
        except Exception:
            pass
        finally:
            self._loading.discard(entry.id)

    def _set_big_cover(self, img):
        if not self.big_cover.winfo_exists():
            return
        if img is not None:
            cimg = ctk.CTkImage(img, size=BIG)
            self._big_cover_ctk = cimg
            self.big_cover.configure(image=cimg, text="")
        else:
            self._big_cover_ctk = None
            if hasattr(self.big_cover, "_label"):
                self.big_cover._label.configure(image="")
            self.big_cover.configure(image=None, text="📖")

    def _apply_cover(self, entry_id: str, img: Image.Image):
        lbl = self._thumb_labels.get(entry_id)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(image=ctk.CTkImage(img, size=THUMB), text="")
        if entry_id == self._selected_entry_id:
            self._set_big_cover(img)

    # ───────────────────────── detail ─────────────────────────

    def _selected(self):
        return self.library.get_entry(self._selected_entry_id) if self._selected_entry_id else None

    def _set_buttons(self):
        entry = self._selected()
        has = entry is not None
        busy = self.downloader.is_busy()
        for b in (self.update_btn, self.pick_btn, self.open_btn, self.delete_btn, self.complete_btn,
                  self.title_mode_btn):
            b.configure(state="normal" if has else "disabled")
        if entry is not None:
            mode_name = title_romanizer.MODES.get(entry.title_mode, "Tự động")
            self.title_mode_btn.configure(text=f"🔤 Tên: {mode_name}")
        if entry and entry.is_completed:
            self.complete_btn.configure(text="🔓 Đã hoàn thành (Bỏ đánh dấu)", fg_color="gray35")
        else:
            self.complete_btn.configure(text="✅ Đánh dấu truyện hoàn thành (xóa cache)", fg_color=theme.accent())
        self.download_new_btn.configure(state="normal" if has and not busy else "disabled")
        self.cancel_btn.configure(state="normal" if busy else "disabled")

    def _on_select_entry(self, entry_id: str):
        prev = self._selected_entry_id
        self._selected_entry_id = entry_id
        for eid, card in self._cards.items():
            if eid in (prev, entry_id) and card.winfo_exists():
                card.configure(border_color=theme.accent() if eid == entry_id else "gray25")
        entry = self._selected()
        if not entry:
            return

        title_tr = self._tr_entry(entry, "title_vi", entry.title)
        self.detail_title.configure(text=f"{title_tr}\n{entry.title}" if title_tr else entry.title)
        self._set_big_cover(self._covers.get(entry.id))

        new = self._new_counts.get(entry.id)
        genres = ", ".join(entry.genres) if entry.genres else ""

        def both(attr, text):
            t = self._tr_entry(entry, attr, text)
            return f"{t}  ({text})" if t else text

        lines = [
            f"✍️  Tác giả: {both('author_vi', entry.author)}",
            f"🌐 Website: {entry.extension_name}",
            f"🔗 URL: {entry.url}",
            f"📊 Đã tải: {entry.downloaded_chapters}/{entry.total_chapters} chương"
            + (f"   🆕 {new} chương mới" if new else ""),
            f"🏷️  Thể loại: {both('genres_vi', genres) or 'N/A'}",
        ] + ([f"📌 Tình trạng: {entry.novel_status}"] if entry.novel_status else []) + [
            f"📅 Cập nhật: {time.strftime('%d/%m/%Y %H:%M', time.localtime(entry.date_updated))}",
            f"📁 Thư mục: {entry.download_dir}",
            f"📄 EPUB: {os.path.basename(entry.epub_path) if entry.epub_path else '-'}",
        ]
        desc = html_to_text(entry.description)
        if desc:
            desc_tr = self._tr_entry(entry, "description_vi", desc)
            if desc_tr:
                lines += ["", "📝 Giới thiệu (bản dịch):", desc_tr, "", "📜 Bản gốc:", desc]
            else:
                lines += ["", "📝 Giới thiệu:", desc]

        eid = entry.id
        manga = self._is_manga(entry)
        # Persist translated fields (not the title: handled by _title_conv) into novel_info.json
        if self._tr_on() and not manga:
            changed = False
            for src, attr in (
                (entry.author, "author_vi"),
                (desc, "description_vi"),
                (genres, "genres_vi"),
            ):
                t = self._tr(src)
                if t and getattr(entry, attr) != t:
                    setattr(entry, attr, t)
                    changed = True
            if changed or getattr(self, "_dirty", False):
                self._dirty = False
                self.library.save_novel_metadata(entry)
                self.library.save()

        need_tr = [] if manga else [
            src for src, attr in (
                (entry.author, "author_vi"),
                (genres, "genres_vi"),
                (desc, "description_vi"),
            )
            if src and not getattr(entry, attr)
        ]
        if not manga and entry.title_mode == "translate" and not entry.title_vi:
            need_tr.append(entry.title)
        self._request_translations(
            need_tr,
            lambda: self._on_select_entry(eid) if self._selected_entry_id == eid else None)
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", "\n".join(lines))
        self.detail_text.configure(state="disabled")
        self._set_buttons()

    # ───────────────────────── update check ─────────────────────────

    def _count_new(self, entry: LibraryEntry, chapters) -> int:
        have = set(entry.downloaded_chapter_list or [])
        return sum(1 for c in chapters if c.url not in have and c.title not in have)

    def _on_toggle_complete(self):
        entry = self._selected()
        if not entry:
            return
        if entry.is_completed:
            entry.is_completed = False
            self.library.save()
            self.library.save_novel_metadata(entry)
            self._set_buttons()
            self.refresh_list()
            return

        if not messagebox.askyesno(
            "Xác nhận hoàn thành",
            f"Đánh dấu '{entry.title}' đã hoàn thành?\n"
            "• Ngừng tự động dò tìm chương mới\n"
            "• Xóa thư mục tạm (.cache) để giải phóng dung lượng",
        ):
            return
        entry.is_completed = True
        entry.status = "complete"
        if entry.download_dir:
            cache_dir = Path(entry.download_dir) / ".cache"
            if cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)
        self.library.save()
        self.library.save_novel_metadata(entry)
        self._new_counts.pop(entry.id, None)
        self._set_buttons()
        self.refresh_list()
        messagebox.showinfo("Hoàn thành", f"Đã đánh dấu hoàn thành và xóa thư mục tạm của '{entry.title}'.")

    def _on_check_update(self):
        entry = self._selected()
        if not entry:
            return
        if entry.is_completed and not messagebox.askyesno(
            "Truyện đã hoàn thành",
            f"'{entry.title}' đang được đánh dấu hoàn thành (ngừng tự động dò chương mới).\n\nBạn vẫn muốn kiểm tra lại?"
        ):
            return
        self.update_btn.configure(state="disabled", text="⏳ Đang kiểm tra...")

        def work():
            result, error = self.downloader.scan_chapters(entry.url)
            self.after(0, lambda: self._on_check_done(entry, result, error))

        threading.Thread(target=work, daemon=True).start()

    def _on_check_done(self, entry, result, error):
        self.update_btn.configure(state="normal", text="🔍 Kiểm tra cập nhật")
        if error:
            messagebox.showerror("Lỗi", f"Không thể kiểm tra: {error}")
            return
        _, chapters = result
        new = self._count_new(entry, chapters)
        self._new_counts[entry.id] = new
        entry.total_chapters = len(chapters)
        self.library.save()
        self.refresh_list()
        if new and messagebox.askyesno(
                "Chương mới", f"'{entry.title}' có {new} chương chưa tải.\n\nTải ngay bây giờ?"):
            self._on_download_new()
        elif not new:
            messagebox.showinfo("Thông báo", f"'{entry.title}' đã tải đủ {len(chapters)} chương.")

    def _on_check_all(self):
        entries = self.library.get_all_entries()
        if not entries:
            return
        self.check_all_btn.configure(state="disabled", text="⏳ Đang kiểm tra...")

        def work():
            for e in entries:
                if e.is_completed:
                    continue
                result, error = self.downloader.scan_chapters(e.url)
                if not error:
                    _, chapters = result
                    self._new_counts[e.id] = self._count_new(e, chapters)
                    e.total_chapters = len(chapters)
            self.after(0, done)

        def done():
            self.library.save()
            self.check_all_btn.configure(state="normal", text="🔍 Kiểm tra tất cả")
            self.refresh_list()
            total = sum(self._new_counts.get(e.id, 0) for e in entries)
            messagebox.showinfo("Kiểm tra cập nhật",
                                f"Có tổng cộng {total} chương mới." if total else "Không có chương mới.")

        threading.Thread(target=work, daemon=True).start()

    # ───────────────────────── download new ─────────────────────────

    def _on_download_new(self):
        entry = self._selected()
        if not entry:
            return
        if self.downloader.is_busy():
            messagebox.showwarning("Đang bận", "Đang có một lượt tải khác, hãy đợi hoặc hủy trước.")
            return
        self.progress_bar.set(0)
        self.progress_label.configure(text="Đang chuẩn bị...")
        self.downloader.start_update_download(
            entry.url,
            delay_ms=self.settings.default_delay_ms,
            progress_callback=lambda t: self.after(0, lambda: self._on_progress(t)),
            done_callback=lambda t: self.after(0, lambda: self._on_update_done(entry, t)),
        )
        self._set_buttons()

    def _on_progress(self, task):
        self.progress_bar.set(task.progress_percent / 100.0)
        self.progress_label.configure(text=task.status_message)

    def _on_update_done(self, entry, task):
        self._set_buttons()
        if task.error_message:
            self.progress_label.configure(text=f"❌ {task.error_message}")
            messagebox.showerror("Lỗi", task.error_message)
            return
        if task.is_cancelled:
            self.progress_label.configure(text="Đã hủy.")
            return
        self.progress_bar.set(1)
        self._new_counts[entry.id] = len(task.failed)
        self.progress_label.configure(text=f"✅ {task.status_message}")
        self.library.load()
        self.refresh_list()
        extra = f"\n⚠️ {len(task.failed)} chương lỗi." if task.failed else ""
        messagebox.showinfo("Hoàn thành",
                            f"Đã tải {task.new_chapters} chương mới và cập nhật EPUB:\n{task.epub_path}{extra}")

    def _on_cancel(self):
        self.downloader.cancel()
        self.progress_label.configure(text="Đang hủy...")

    # ───────────────────────── misc ─────────────────────────

    def _on_open_in_auto(self):
        entry = self._selected()
        if entry and self.open_in_auto:
            self.open_in_auto(entry.url)

    def _on_open_dir(self):
        entry = self._selected()
        if entry and entry.download_dir and os.path.isdir(entry.download_dir):
            os.startfile(entry.download_dir)
        else:
            messagebox.showwarning("Cảnh báo", "Thư mục không tồn tại.")

    def _on_delete_entry(self):
        entry = self._selected()
        if not entry:
            return
        if messagebox.askyesno("Xác nhận", f"Xóa '{entry.title}' khỏi thư viện?\n(File EPUB và các chương đã tải vẫn được giữ lại)"):
            self.library.remove_entry(entry.id)
            self._covers.pop(entry.id, None)
            self._new_counts.pop(entry.id, None)
            self._loading.discard(entry.id)
            self._selected_entry_id = None
            self.detail_title.configure(text="Chọn một truyện ở danh sách bên trái")
            self._set_big_cover(None)
            self.detail_text.configure(state="normal")
            self.detail_text.delete("1.0", "end")
            self.detail_text.configure(state="disabled")
            self.refresh_list()
            self._set_buttons()

