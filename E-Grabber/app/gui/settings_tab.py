"""
Settings tab for E-Grabber GUI.
Layout: settings options on the left (scrollable), extensions table on the right.
"""
import os
import customtkinter as ctk

from app.gui import theme
from tkinter import filedialog, messagebox

from app.core.settings import Settings
from app.core.translator import LANGUAGES, PROVIDERS
from app.extensions.base import ExtensionManager
from app.core.textutil import fold_text


class SettingsTab(ctk.CTkFrame):
    """Tab for application settings."""

    def __init__(self, master, settings: Settings, ext_manager: ExtensionManager,
                 translator=None, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.settings = settings
        self.ext_manager = ext_manager
        self.translator = translator
        self.on_translate_changed = None  # set by MainWindow
        self._setup_ui()

    def _setup_ui(self):
        self.grid_columnconfigure((0, 1), weight=1, uniform="split")
        self.grid_rowconfigure(0, weight=1)

        # ===================== LEFT: Settings options =====================
        left = ctk.CTkScrollableFrame(self)
        left.grid(row=0, column=0, padx=(10, 5), pady=10, sticky="nsew")
        left.grid_columnconfigure(0, weight=1)

        # ===== Download Settings =====
        dl_frame = ctk.CTkFrame(left)
        dl_frame.grid(row=0, column=0, padx=5, pady=5, sticky="ew")
        dl_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(dl_frame, text="📁 Cài đặt tải xuống", font=("", 14, "bold")).grid(
            row=0, column=0, columnspan=3, padx=10, pady=(10, 5), sticky="w"
        )

        ctk.CTkLabel(dl_frame, text="Thư mục lưu:").grid(
            row=1, column=0, padx=10, pady=6, sticky="w"
        )
        self.dir_entry = ctk.CTkEntry(dl_frame)
        self.dir_entry.grid(row=1, column=1, padx=5, pady=6, sticky="ew")
        self.dir_entry.insert(0, self.settings.download_dir)

        ctk.CTkButton(
            dl_frame, text="📂 Chọn", width=75,
            command=self._on_browse_dir
        ).grid(row=1, column=2, padx=(4, 10), pady=6)

        num_row = ctk.CTkFrame(dl_frame, fg_color="transparent")
        num_row.grid(row=2, column=0, columnspan=3, padx=10, pady=(2, 10), sticky="ew")

        ctk.CTkLabel(num_row, text="Delay (ms):").pack(side="left", padx=(0, 4))
        self.delay_entry = ctk.CTkEntry(num_row, width=65)
        self.delay_entry.pack(side="left", padx=(0, 12))
        self.delay_entry.insert(0, str(self.settings.default_delay_ms))

        ctk.CTkLabel(num_row, text="Thử lại:").pack(side="left", padx=(0, 4))
        self.retry_entry = ctk.CTkEntry(num_row, width=55)
        self.retry_entry.pack(side="left", padx=(0, 12))
        self.retry_entry.insert(0, str(self.settings.max_retries))

        ctk.CTkLabel(num_row, text="Timeout (s):").pack(side="left", padx=(0, 4))
        self.timeout_entry = ctk.CTkEntry(num_row, width=55)
        self.timeout_entry.pack(side="left")
        self.timeout_entry.insert(0, str(self.settings.timeout))

        # ===== Concurrent Download Limits =====
        conc_frame = ctk.CTkFrame(left)
        conc_frame.grid(row=1, column=0, padx=5, pady=5, sticky="ew")
        conc_frame.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(conc_frame, text="⚡ Số truyện tải đồng thời", font=("", 14, "bold")).grid(
            row=0, column=0, columnspan=4, padx=10, pady=(10, 4), sticky="w"
        )

        ctk.CTkLabel(conc_frame, text="Cùng 1 website:").grid(row=1, column=0, padx=10, pady=(4, 10), sticky="w")
        self.same_site_entry = ctk.CTkEntry(conc_frame, width=70)
        self.same_site_entry.grid(row=1, column=1, padx=(0, 16), pady=(4, 10), sticky="w")
        self.same_site_entry.insert(0, str(self.settings.get("max_concurrent_same_site", 1)))

        ctk.CTkLabel(conc_frame, text="Mọi website (tổng):").grid(row=1, column=2, padx=(0, 6), pady=(4, 10), sticky="w")
        self.total_conc_entry = ctk.CTkEntry(conc_frame, width=70)
        self.total_conc_entry.grid(row=1, column=3, padx=(0, 10), pady=(4, 10), sticky="w")
        self.total_conc_entry.insert(0, str(self.settings.get("max_concurrent_total", 3)))

        # ===== Translation (display only) =====
        tr_frame = ctk.CTkFrame(left)
        tr_frame.grid(row=2, column=0, padx=5, pady=5, sticky="ew")
        tr_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(tr_frame, text="🌐 Dịch thông tin truyện",
                     font=("", 14, "bold")).grid(row=0, column=0, columnspan=3, padx=10, pady=(10, 4), sticky="w")

        self.translate_var = ctk.BooleanVar(value=bool(self.settings.get("translate_enabled", False)))
        ctk.CTkSwitch(tr_frame, text="Bật dịch tên, tác giả, thể loại, lời dẫn",
                      variable=self.translate_var, command=self._on_translate_changed).grid(
            row=1, column=0, columnspan=3, padx=10, pady=4, sticky="w")

        lang_row = ctk.CTkFrame(tr_frame, fg_color="transparent")
        lang_row.grid(row=2, column=0, columnspan=3, padx=10, pady=4, sticky="ew")
        ctk.CTkLabel(lang_row, text="Ngôn ngữ:").pack(side="left", padx=(0, 5))
        lang_names = list(LANGUAGES.keys())
        current = next((n for n, c in LANGUAGES.items()
                        if c == self.settings.get("translate_target", "vi")), lang_names[0])
        self.lang_var = ctk.StringVar(value=current)
        ctk.CTkOptionMenu(lang_row, values=lang_names, variable=self.lang_var, width=130,
                          command=lambda _v: self._on_translate_changed()).pack(side="left", padx=(0, 10))

        ctk.CTkLabel(lang_row, text="Nguồn:").pack(side="left", padx=(0, 5))
        prov_names = list(PROVIDERS.keys())
        cur_prov = next((n for n, c in PROVIDERS.items()
                         if c == self.settings.get("translate_provider", "google")), prov_names[0])
        self.provider_var = ctk.StringVar(value=cur_prov)
        ctk.CTkOptionMenu(lang_row, values=prov_names, variable=self.provider_var, width=145,
                          command=lambda _v: self._on_translate_changed()).pack(side="left")

        key_row = ctk.CTkFrame(tr_frame, fg_color="transparent")
        key_row.grid(row=3, column=0, columnspan=3, padx=10, pady=4, sticky="ew")
        key_row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(key_row, text="DeepL Key:").grid(row=0, column=0, padx=(0, 6), sticky="w")
        self.deepl_key_entry = ctk.CTkEntry(key_row, placeholder_text="Tùy chọn (nếu dùng DeepL)...")
        self.deepl_key_entry.grid(row=0, column=1, padx=(0, 8), sticky="ew")
        self.deepl_key_entry.insert(0, self.settings.get("deepl_api_key", "") or "")
        ctk.CTkButton(key_row, text="🗑️ Xóa cache RAM", width=120, fg_color="gray30",
                      hover_color="gray25", command=self._on_clear_translations).grid(row=0, column=2)

        ctk.CTkLabel(tr_frame, text="Bản dịch được lưu trực tiếp trong novel_info.json của từng truyện (KHÔNG đưa vào EPUB).",
                     text_color="gray", wraplength=480, justify="left").grid(
            row=4, column=0, columnspan=3, padx=10, pady=(2, 10), sticky="w")

        # ===== Auto-detect CSS Selectors =====
        css_frame = ctk.CTkFrame(left)
        css_frame.grid(row=3, column=0, padx=5, pady=5, sticky="ew")
        css_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(css_frame, text="🧩 Nhóm thẻ CSS tự động dò tìm (Thẻ Thủ công)",
                     font=("", 13, "bold")).grid(row=0, column=0, columnspan=2, padx=10, pady=(8, 4), sticky="w")

        ctk.CTkLabel(css_frame, text="CSS Tiêu đề:").grid(row=1, column=0, padx=10, pady=4, sticky="w")
        self.title_css_entry = ctk.CTkEntry(css_frame)
        self.title_css_entry.grid(row=1, column=1, padx=(0, 10), pady=4, sticky="ew")
        self.title_css_entry.insert(0, self.settings.get("auto_title_selectors", ""))

        ctk.CTkLabel(css_frame, text="CSS Nội dung:").grid(row=2, column=0, padx=10, pady=4, sticky="w")
        self.content_css_entry = ctk.CTkEntry(css_frame)
        self.content_css_entry.grid(row=2, column=1, padx=(0, 10), pady=4, sticky="ew")
        self.content_css_entry.insert(0, self.settings.get("auto_content_selectors", ""))

        ctk.CTkLabel(css_frame, text="CSS Mục lục:").grid(row=3, column=0, padx=10, pady=(4, 8), sticky="w")
        self.toc_css_entry = ctk.CTkEntry(css_frame)
        self.toc_css_entry.grid(row=3, column=1, padx=(0, 10), pady=(4, 8), sticky="ew")
        self.toc_css_entry.insert(0, self.settings.get("auto_toc_selectors", ""))

        # ===== Accent color =====
        color_frame = ctk.CTkFrame(left)
        color_frame.grid(row=4, column=0, padx=5, pady=5, sticky="ew")
        ctk.CTkLabel(color_frame, text="🎨 Màu nhấn:", font=("", 13, "bold")).pack(
            side="left", padx=10, pady=10)
        self.accent_var = ctk.StringVar(value=self.settings.get("accent_color", "Blue") or "Blue")
        ctk.CTkOptionMenu(color_frame, values=list(theme.ACCENTS.keys()), variable=self.accent_var,
                          width=130, command=self._on_accent_preview).pack(side="left", padx=4, pady=10)
        self.accent_swatch = ctk.CTkLabel(color_frame, text="", width=60, height=24, corner_radius=6,
                                          fg_color=theme.ACCENTS.get(self.accent_var.get(), theme.ACCENTS["Blue"])[0])
        self.accent_swatch.pack(side="left", padx=8, pady=10)
        ctk.CTkLabel(color_frame, text="(mở lại app để áp dụng)", text_color="gray").pack(
            side="left", padx=4, pady=10)

        # ===== Save Button & About =====
        save_row = ctk.CTkFrame(left)
        save_row.grid(row=5, column=0, padx=5, pady=5, sticky="ew")
        save_row.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            save_row, text="💾 Lưu cài đặt (setting.ini)", height=36,
            fg_color="#27ae60", hover_color="#2ecc71", font=("", 13, "bold"),
            command=self._on_save
        ).grid(row=0, column=0, padx=10, pady=10, sticky="ew")

        about_frame = ctk.CTkFrame(left)
        about_frame.grid(row=6, column=0, padx=5, pady=5, sticky="ew")
        ctk.CTkLabel(about_frame, text="📖 E-Grabber v1.0.0 - Novel & Manga Downloader",
                     font=("", 12, "bold")).pack(padx=10, pady=(8, 2))
        ctk.CTkLabel(about_frame, text="Tải truyện chữ & truyện tranh từ nhiều website, xuất thành file EPUB",
                     text_color="gray").pack(padx=10, pady=(0, 8))

        # ===================== RIGHT: Extensions Table =====================
        ext_frame = ctk.CTkFrame(self)
        ext_frame.grid(row=0, column=1, padx=(5, 10), pady=10, sticky="nsew")
        ext_frame.grid_columnconfigure(0, weight=1)
        ext_frame.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(ext_frame, text="🧩 Danh mục Website hỗ trợ (Extensions)",
                     font=("", 15, "bold")).grid(row=0, column=0, padx=12, pady=(10, 4), sticky="w")

        ctk.CTkLabel(
            ext_frame,
            text="Mỗi website là một extension riêng. Thêm extension mới bằng cách sao chép file _template.py.",
            text_color="gray", wraplength=520, justify="left"
        ).grid(row=1, column=0, padx=12, pady=(0, 6), sticky="w")

        flt = ctk.CTkFrame(ext_frame, fg_color="transparent")
        flt.grid(row=2, column=0, padx=10, pady=(0, 4), sticky="ew")
        flt.grid_columnconfigure(0, weight=1)
        self.ext_filter_entry = ctk.CTkEntry(flt, placeholder_text="🔎 Lọc extension (tên, website, domain, Novel/Manga)...")
        self.ext_filter_entry.grid(row=0, column=0, sticky="ew")
        self.ext_filter_entry.bind("<KeyRelease>", lambda _e: self._refresh_extensions())
        ctk.CTkButton(flt, text="✖", width=32, fg_color="gray30", hover_color="gray25",
                      command=self._clear_ext_filter).grid(row=0, column=1, padx=(4, 0))
        self.ext_count_label = ctk.CTkLabel(flt, text="", text_color="gray", width=110)
        self.ext_count_label.grid(row=0, column=2, padx=(8, 0))

        self.ext_scroll = ctk.CTkScrollableFrame(ext_frame)
        self.ext_scroll.grid(row=3, column=0, padx=10, pady=5, sticky="nsew")
        self._refresh_extensions()

        ext_btn_frame = ctk.CTkFrame(ext_frame, fg_color="transparent")
        ext_btn_frame.grid(row=4, column=0, padx=10, pady=(4, 10), sticky="ew")

        ctk.CTkButton(
            ext_btn_frame, text="🔄 Làm mới Extensions", width=155,
            command=self._on_reload_ext
        ).pack(side="left", padx=4, pady=4)

        ctk.CTkButton(
            ext_btn_frame, text="📁 Mở thư mục", width=130,
            command=self._on_open_ext_dir
        ).pack(side="left", padx=4, pady=4)

        ctk.CTkButton(
            ext_btn_frame, text="📋 Hướng dẫn tạo Extension", width=185,
            command=self._on_show_ext_guide
        ).pack(side="right", padx=4, pady=4)

    # ───────────────────────── events ─────────────────────────

    def _on_translate_changed(self):
        self.settings.set("translate_enabled", bool(self.translate_var.get()))
        self.settings.set("translate_target", LANGUAGES.get(self.lang_var.get(), "vi"))
        self.settings.set("translate_provider", PROVIDERS.get(self.provider_var.get(), "google"))
        self.settings.set("deepl_api_key", self.deepl_key_entry.get().strip())
        if self.on_translate_changed:
            self.on_translate_changed()

    def _on_clear_translations(self):
        if self.translator:
            self.translator.clear_cache()
        messagebox.showinfo("Thông báo", "Đã xóa bộ nhớ dịch tạm.")
        if self.on_translate_changed:
            self.on_translate_changed()

    def _on_browse_dir(self):
        directory = filedialog.askdirectory(
            title="Chọn thư mục lưu truyện",
            initialdir=self.settings.download_dir
        )
        if directory:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, directory)

    def _on_save(self):
        new_dir = self.dir_entry.get().strip()
        if new_dir:
            self.settings.download_dir = new_dir

        try:
            self.settings.default_delay_ms = int(self.delay_entry.get())
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Delay không hợp lệ.")
            return

        try:
            self.settings.set("max_retries", int(self.retry_entry.get()))
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Số lần thử lại không hợp lệ.")
            return

        try:
            self.settings.set("timeout_seconds", int(self.timeout_entry.get()))
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Timeout không hợp lệ.")
            return

        try:
            same_site = max(1, int(self.same_site_entry.get()))
            total_conc = max(1, int(self.total_conc_entry.get()))
            self.settings.set("max_concurrent_same_site", same_site)
            self.settings.set("max_concurrent_total", total_conc)
        except ValueError:
            messagebox.showwarning("Cảnh báo", "Số truyện tải đồng thời phải là số nguyên >= 1.")
            return

        self.settings.set("deepl_api_key", self.deepl_key_entry.get().strip())
        self.settings.set("translate_provider", PROVIDERS.get(self.provider_var.get(), "google"))
        self.settings.set("auto_title_selectors", self.title_css_entry.get().strip())
        self.settings.set("auto_content_selectors", self.content_css_entry.get().strip())
        self.settings.set("auto_toc_selectors", self.toc_css_entry.get().strip())
        old_accent = self.settings.get("accent_color", "Blue")
        self.settings.set("accent_color", self.accent_var.get())
        self.settings.save()
        msg = f"Đã lưu cài đặt vào:\n{self.settings.ini_file}"
        if self.accent_var.get() != old_accent:
            msg += "\n\n🎨 Màu nhấn mới sẽ áp dụng đầy đủ sau khi mở lại ứng dụng."
        messagebox.showinfo("Thành công", msg)

    def _on_accent_preview(self, name):
        self.accent_swatch.configure(fg_color=theme.ACCENTS.get(name, theme.ACCENTS["Blue"])[0])

    def _clear_ext_filter(self):
        self.ext_filter_entry.delete(0, "end")
        self._refresh_extensions()

    def _refresh_extensions(self):
        """Refresh the extensions list display as a multi-column table (with filter)."""
        for widget in self.ext_scroll.winfo_children():
            widget.destroy()

        all_exts = self.ext_manager.get_all_extensions()
        q = fold_text(self.ext_filter_entry.get()) if hasattr(self, "ext_filter_entry") else ""
        if q:
            def hay(e):
                return fold_text(" ".join([e.name, e.site_url, " ".join(e.supported_domains),
                                           "manga" if e.is_manga else "novel"]))
            extensions = [e for e in all_exts if all(w in hay(e) for w in q.split())]
        else:
            extensions = list(all_exts)
        if hasattr(self, "ext_count_label"):
            self.ext_count_label.configure(
                text=f"{len(extensions)} / {len(all_exts)} extension" if q else f"{len(all_exts)} extension")

        if not extensions:
            ctk.CTkLabel(
                self.ext_scroll,
                text=("🔎 Không có extension nào khớp bộ lọc." if all_exts else
                      "⚠️ Chưa có extension nào được tải.\nHãy thêm file extension vào thư mục extensions/"),
                text_color="gray", font=("", 13)
            ).grid(row=0, column=0, padx=10, pady=20)
            return

        cols = 2
        for c in range(cols):
            self.ext_scroll.grid_columnconfigure(c, weight=1, uniform="extcol")

        for i, ext in enumerate(extensions):
            r, c = divmod(i, cols)
            card = ctk.CTkFrame(self.ext_scroll, border_width=1, border_color="gray30", corner_radius=8)
            card.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
            card.grid_columnconfigure(0, weight=1)

            top = ctk.CTkFrame(card, fg_color="transparent")
            top.grid(row=0, column=0, padx=12, pady=(10, 4), sticky="ew")
            top.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(
                top, text=f"{ext.icon} {ext.name}",
                font=("", 15, "bold"), anchor="w"
            ).grid(row=0, column=0, sticky="w")

            type_text = "🖼️ Manga" if ext.is_manga else "📖 Novel"
            badge_color = "#8e44ad" if ext.is_manga else theme.accent()
            ctk.CTkLabel(
                top, text=type_text, font=("", 11, "bold"),
                fg_color=badge_color, corner_radius=6, padx=8, pady=2
            ).grid(row=0, column=1, padx=(8, 0), sticky="e")

            ctk.CTkLabel(
                card, text=f"🌐 {ext.site_url}",
                font=("", 12), anchor="w"
            ).grid(row=1, column=0, padx=12, pady=(2, 2), sticky="ew")

            domains = ", ".join(ext.supported_domains)
            ctk.CTkLabel(
                card, text=f"Domains: {domains}",
                text_color="gray", font=("", 11), anchor="w", justify="left", wraplength=230
            ).grid(row=2, column=0, padx=12, pady=(0, 10), sticky="ew")

    def _on_reload_ext(self):
        self.ext_manager.load_extensions()
        self._refresh_extensions()
        messagebox.showinfo("Thành công", f"Đã tải {len(self.ext_manager.extensions)} extension(s).")

    def _on_open_ext_dir(self):
        ext_dir = str(self.ext_manager._builtin_dir)
        if os.path.isdir(ext_dir):
            os.startfile(ext_dir)
        else:
            messagebox.showinfo("Thông báo", f"Thư mục: {ext_dir}")

    def _on_show_ext_guide(self):
        guide = (
            "📋 HƯỚNG DẪN TẠO EXTENSION MỚI\n"
            "═" * 40 + "\n\n"
            "1. Mở thư mục Extensions\n"
            "2. Copy file '_template.py' thành tên mới (vd: metruyencv.py)\n"
            "3. Mở file và chỉnh sửa:\n"
            "   • name: Tên website\n"
            "   • site_url: URL website\n"
            "   • supported_domains: Domain website\n"
            "   • is_manga: True nếu là truyện tranh\n\n"
            "4. Implement 3 phương thức:\n"
            "   • get_novel_info(): Lấy tên, tác giả, ảnh bìa, mô tả\n"
            "   • get_chapter_list(): Lấy danh sách các chương\n"
            "   • get_chapter_content(): Lấy nội dung từng chương\n\n"
            "5. Dùng BeautifulSoup với CSS selectors phù hợp\n"
            "6. Lưu file và nhấn 'Làm mới Extensions'\n\n"
            "💡 Mẹo: Dùng DevTools (F12) trên trình duyệt để tìm CSS selectors"
        )
        guide_window = ctk.CTkToplevel(self)
        guide_window.title("Hướng dẫn tạo Extension")
        guide_window.geometry("600x500")
        guide_window.transient(self.winfo_toplevel())

        text = ctk.CTkTextbox(guide_window)
        text.pack(fill="both", expand=True, padx=10, pady=10)
        text.insert("1.0", guide)
        text.configure(state="disabled")
