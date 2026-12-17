"""
Chapter list widget: search/filter + per-chapter checkboxes.

Built on ttk.Treeview so it stays fast with thousands of chapters.
  - Click a row        -> toggle its checkbox
  - Shift + click      -> tick/untick the whole range since the last click
  - Space              -> toggle the highlighted rows
"""
import tkinter as tk
from tkinter import ttk
import customtkinter as ctk

CHECKED, UNCHECKED = "☑", "☐"


class ChapterList(ctk.CTkFrame):
    def __init__(self, master, on_change=None, **kwargs):
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self._chapters = []          # list[ChapterInfo]
        self._checked: set[int] = set()
        self._downloaded: set[int] = set()
        self._last_clicked = None
        self._build()

    # ───────────────────────── UI ─────────────────────────

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, padx=10, pady=(8, 4), sticky="ew")
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="📋 Danh sách chương:", font=("", 13, "bold")).grid(row=0, column=0, sticky="w")
        self.count_label = ctk.CTkLabel(head, text="0 chương", text_color="gray")
        self.count_label.grid(row=0, column=2, sticky="e")

        tools = ctk.CTkFrame(self, fg_color="transparent")
        tools.grid(row=1, column=0, padx=10, pady=(0, 4), sticky="ew")
        tools.grid_columnconfigure(0, weight=1)
        self.search_entry = ctk.CTkEntry(tools, placeholder_text="🔎 Tìm chương (tên hoặc số)...")
        self.search_entry.grid(row=0, column=0, sticky="ew")
        self.search_entry.bind("<KeyRelease>", lambda _e: self._refresh())
        ctk.CTkButton(tools, text="Chọn tất cả", width=90, command=self.check_all_visible).grid(row=0, column=1, padx=(6, 0))
        ctk.CTkButton(tools, text="Bỏ chọn", width=70, fg_color="gray30", hover_color="gray25",
                      command=self.uncheck_all_visible).grid(row=0, column=2, padx=(6, 0))
        ctk.CTkButton(tools, text="Chưa tải", width=70, fg_color="gray30", hover_color="gray25",
                      command=self.check_not_downloaded).grid(row=0, column=3, padx=(6, 0))

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("EG.Treeview", background="#1d1e1e", fieldbackground="#1d1e1e",
                        foreground="#dce4ee", rowheight=26, borderwidth=0, font=("Segoe UI", 10))
        style.map("EG.Treeview", background=[("selected", "#1f538d")], foreground=[("selected", "white")])
        style.configure("EG.Treeview.Heading", background="#2b2b2b", foreground="#dce4ee",
                        relief="flat", font=("Segoe UI", 10, "bold"))
        style.map("EG.Treeview.Heading", background=[("active", "#3a3a3a")])
        style.layout("EG.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        box = ctk.CTkFrame(self, fg_color="#1d1e1e")
        box.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="nsew")
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(0, weight=1)

        self.tree = ttk.Treeview(box, columns=("chk", "no", "title", "state"), show="headings",
                                 style="EG.Treeview", selectmode="extended")
        self.tree.heading("chk", text="✔")
        self.tree.heading("no", text="#")
        self.tree.heading("title", text="Tên chương", anchor="w")
        self.tree.heading("state", text="Đã tải")
        self.tree.column("chk", width=34, stretch=False, anchor="center")
        self.tree.column("no", width=52, stretch=False, anchor="e")
        self.tree.column("title", width=300, stretch=True, anchor="w")
        self.tree.column("state", width=70, stretch=False, anchor="center")
        self.tree.tag_configure("done", foreground="#7fbf7f")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)

        sb = ctk.CTkScrollbar(box, command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)

        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)

    # ───────────────────────── data ─────────────────────────

    def set_chapters(self, chapters, downloaded_urls=None, check_all=True):
        self._chapters = list(chapters)
        downloaded_urls = downloaded_urls or set()
        self._downloaded = {i for i, c in enumerate(self._chapters) if c.url in downloaded_urls}
        self._checked = set(range(len(self._chapters))) if check_all else set()
        self._last_clicked = None
        self.set_search("")

    def set_search(self, text: str):
        self.search_entry.delete(0, "end")
        if text:
            self.search_entry.insert(0, text)
        self._refresh()

    def _query(self) -> str:
        # CTkEntry returns "" while the placeholder is shown
        return self.search_entry.get().strip().lower()

    def clear(self):
        self.set_chapters([])

    def selected_chapters(self):
        return [self._chapters[i] for i in sorted(self._checked)]

    def check_range(self, start: int, end: int):
        """Tick chapters by their 1-based position (chapter.index)."""
        self._checked = {i for i, c in enumerate(self._chapters) if start <= c.index <= end}
        self._refresh()

    def check_all_visible(self):
        self._checked |= set(self._visible())
        self._refresh()

    def uncheck_all_visible(self):
        self._checked -= set(self._visible())
        self._refresh()

    def check_not_downloaded(self):
        self._checked = set(range(len(self._chapters))) - self._downloaded
        self._refresh()

    # ───────────────────────── internals ─────────────────────────

    def _visible(self):
        q = self._query()
        if not q:
            return list(range(len(self._chapters)))
        return [i for i, c in enumerate(self._chapters)
                if q in (c.title or "").lower() or q == str(c.index)]

    def _row_values(self, i):
        c = self._chapters[i]
        return (CHECKED if i in self._checked else UNCHECKED, c.index,
                c.title or f"Chương {c.index}", "✓" if i in self._downloaded else "")

    def _refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i in self._visible():
            self.tree.insert("", "end", iid=str(i), values=self._row_values(i),
                             tags=("done",) if i in self._downloaded else ())
        self._update_count()

    def _update_row(self, i):
        if self.tree.exists(str(i)):
            self.tree.item(str(i), values=self._row_values(i))

    def _update_count(self):
        total = len(self._chapters)
        txt = f"Đã chọn {len(self._checked)}/{total} chương"
        if self._downloaded:
            txt += f"  •  đã tải {len(self._downloaded)}"
        self.count_label.configure(text=txt)
        if self.on_change:
            self.on_change(len(self._checked), total)

    def _toggle(self, i, value=None):
        on = (i not in self._checked) if value is None else value
        (self._checked.add if on else self._checked.discard)(i)
        self._update_row(i)

    def _on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        i = int(row)
        if event.state & 0x0001 and self._last_clicked is not None:  # Shift
            visible = self._visible()
            if self._last_clicked in visible and i in visible:
                a, b = sorted((visible.index(self._last_clicked), visible.index(i)))
                value = self._last_clicked in self._checked
                for j in visible[a:b + 1]:
                    self._toggle(j, value)
        else:
            self._toggle(i)
        self._last_clicked = i
        self._update_count()

    def _on_space(self, _event):
        for row in self.tree.selection():
            self._toggle(int(row))
        self._update_count()
        return "break"
