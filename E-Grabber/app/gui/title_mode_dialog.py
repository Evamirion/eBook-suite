"""
Dialog asking how to convert a novel title whose language could not be detected
(e.g. a title written only in Han characters: Chinese or Japanese kanji?).
"""
import threading
import customtkinter as ctk

from app.core import title_romanizer


class TitleModeDialog(ctk.CTkToplevel):
    def __init__(self, master, title: str, translator=None, current: str = ""):
        super().__init__(master)
        self.title("Chọn cách chuyển tên truyện")
        self.geometry("560x400")
        self.resizable(False, False)
        self.transient(master.winfo_toplevel())
        self.result = None
        self._title = title
        self._translator = translator

        ctk.CTkLabel(self, text="Chưa xác định được ngôn ngữ của tên truyện:",
                     font=("", 13, "bold")).pack(padx=16, pady=(14, 2), anchor="w")
        ctk.CTkLabel(self, text=title, font=("", 16), wraplength=520, justify="left").pack(
            padx=16, pady=(0, 10), anchor="w")
        ctk.CTkLabel(self, text="Chọn cách hiển thị tên (dùng cho thư viện và tên file EPUB):",
                     text_color="gray").pack(padx=16, pady=(0, 6), anchor="w")

        self.mode_var = ctk.StringVar(value=current or "hanviet")
        previews = {
            "hanviet": title_romanizer.to_hanviet(title),
            "hepburn": title_romanizer.to_hepburn(title),
            "translate": (translator.cached(title) if translator else None) or "⏳ đang dịch...",
            "keep": title,
        }
        self._preview_labels = {}
        box = ctk.CTkFrame(self)
        box.pack(fill="x", padx=16, pady=4)
        box.grid_columnconfigure(1, weight=1)
        for row, (mode, label) in enumerate(title_romanizer.MODES.items()):
            ctk.CTkRadioButton(box, text=label, variable=self.mode_var, value=mode, width=170).grid(
                row=row, column=0, padx=10, pady=6, sticky="w")
            lbl = ctk.CTkLabel(box, text=previews[mode], anchor="w", justify="left",
                               wraplength=320, text_color="gray80")
            lbl.grid(row=row, column=1, padx=(0, 10), pady=6, sticky="w")
            self._preview_labels[mode] = lbl

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(12, 14))
        ctk.CTkButton(btns, text="✅ Áp dụng", command=self._ok).pack(side="right", padx=(6, 0))
        ctk.CTkButton(btns, text="Bỏ qua", fg_color="gray30", hover_color="gray25",
                      command=self._cancel).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        if translator is not None and not translator.cached(title):
            def work():
                res = translator.translate(title)
                try:
                    self.after(0, lambda: self._set_preview("translate", res))
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()

        self.after(50, self._grab)

    def _grab(self):
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    def _set_preview(self, mode, text):
        lbl = self._preview_labels.get(mode)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=text or "—")

    def _ok(self):
        self.result = self.mode_var.get()
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


def ask_title_mode(master, title: str, translator=None, current: str = ""):
    """Show the dialog modally; returns the chosen mode or None if skipped."""
    dlg = TitleModeDialog(master, title, translator, current)
    master.wait_window(dlg)
    return dlg.result
