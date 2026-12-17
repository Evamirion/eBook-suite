from __future__ import annotations

import os

for _env_k in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "BLIS_NUM_THREADS",
):
    os.environ.setdefault(_env_k, "1")

import json
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk


def _get_worddata_root() -> Path:
    app_dir = Path(__file__).resolve().parent
    shared = app_dir.parent / "WordData"
    if shared.is_dir():
        return app_dir.parent
    return app_dir

from core.extractor import extract_text
from core.rule_engine import (
    IRREGULAR_RULE_LABEL,
    append_entries_to_dict_file,
    build_extracted_from_raw,
    collect_input_files,
    detect_text_lang,
    export_markdown,
    export_names_from_rows,
    export_names_txt,
    parse_markdown_table,
    save_markdown_rows,
    parse_dict_file_entries,
    parse_existing_names,
    save_dict_file_entries,
    parse_ignore_words,
    parse_rule_file,
    scan_single_file_raw,
    translate_names_google,
    translate_single_text,
)

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")




class DictFileEditorWindow(ctk.CTkToplevel):
    """Cửa sổ xem & chỉnh sửa trực tiếp các file quy tắc / từ điển trong Cài đặt ngay trên app."""

    def __init__(
        self,
        master: ctk.CTk,
        file_path: Path,
        title_label: str = "Chỉnh sửa tệp cấu hình",
        initial_font_size: int = 12,
        on_font_size_changed_cb=None,
        on_saved_cb=None,
    ) -> None:
        super().__init__(master)
        self.title(f"{title_label} - {file_path.name}")
        self.geometry("1040x680")
        self.minsize(820, 520)

        self._file_path: Path = file_path
        self._title_label: str = title_label
        self._font_size: int = max(9, min(24, int(initial_font_size or 12)))
        self._on_font_size_changed_cb = on_font_size_changed_cb
        self._on_saved_cb = on_saved_cb

        self._header_comments: list[str] = []
        self._all_rows: list[dict[str, str]] = []
        self._filtered_indices: list[int] = []
        self._selected_real_idx: int | None = None
        self._current_mode: str = "table"

        self._build_ui()
        self.after(40, self.lift)
        self.after(50, self.focus_force)
        self._load_file()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Thanh công cụ trên cùng
        top_bar = ctk.CTkFrame(self)
        top_bar.grid(row=0, column=0, padx=10, pady=(10, 6), sticky="ew")
        top_bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(top_bar, text="Tệp đang sửa:", font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, padx=(10, 6), pady=(8, 4), sticky="w"
        )
        self.path_var = ctk.StringVar(value=str(self._file_path))
        ctk.CTkEntry(top_bar, textvariable=self.path_var, state="readonly").grid(
            row=0, column=1, columnspan=3, padx=(0, 10), pady=(8, 4), sticky="ew"
        )

        # Hàng 2: Tìm kiếm + Chuyển chế độ Bảng / Văn bản + Cỡ chữ
        ctk.CTkLabel(top_bar, text="Tìm kiếm:").grid(row=1, column=0, padx=(10, 6), pady=(0, 8), sticky="w")
        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_tree())
        self.search_entry = ctk.CTkEntry(
            top_bar,
            textvariable=self.search_var,
            placeholder_text="Lọc nhanh theo Cụm gốc / Quy tắc hoặc Nghĩa / Mẫu dịch...",
        )
        self.search_entry.grid(row=1, column=1, padx=(0, 12), pady=(0, 8), sticky="ew")

        self.mode_switch = ctk.CTkSegmentedButton(
            top_bar,
            values=["Chế độ Bảng", "Văn bản thô (.md)"],
            command=self._on_mode_switched,
        )
        self.mode_switch.set("Chế độ Bảng")
        self.mode_switch.grid(row=1, column=2, padx=(0, 12), pady=(0, 8))

        font_box = ctk.CTkFrame(top_bar, fg_color="transparent")
        font_box.grid(row=1, column=3, padx=(0, 10), pady=(0, 8), sticky="e")
        ctk.CTkLabel(font_box, text="Cỡ chữ:").pack(side="left", padx=(0, 4))
        ctk.CTkButton(font_box, text="A-", width=34, height=28, command=lambda: self._change_font_size(-1)).pack(
            side="left", padx=(0, 3)
        )
        self.font_size_label = ctk.CTkLabel(font_box, text=f"{self._font_size}pt", width=38)
        self.font_size_label.pack(side="left")
        ctk.CTkButton(font_box, text="A+", width=34, height=28, command=lambda: self._change_font_size(1)).pack(
            side="left", padx=(3, 0)
        )

        # Khu vực trung tâm: chứa cả Table View và Raw Text View (chuyển đổi mượt)
        self.center_container = ctk.CTkFrame(self, fg_color="transparent")
        self.center_container.grid(row=1, column=0, padx=10, pady=4, sticky="nsew")
        self.center_container.grid_columnconfigure(0, weight=1)
        self.center_container.grid_rowconfigure(0, weight=1)

        # 1. Khung chế độ Bảng
        self.table_frame = ctk.CTkFrame(self.center_container)
        self.table_frame.grid(row=0, column=0, sticky="nsew")
        self.table_frame.grid_columnconfigure(0, weight=1)
        self.table_frame.grid_rowconfigure(0, weight=1)

        self._style = ttk.Style(self)
        try:
            self._style.theme_use("clam")
        except Exception:
            pass

        self.tree = ttk.Treeview(
            self.table_frame,
            columns=("idx", "key", "value"),
            show="headings",
            style="DictEditor.Treeview",
            selectmode="extended",
        )
        self.tree.heading("idx", text="#")
        self.tree.heading("key", text="Cụm gốc / Mẫu quy tắc")
        self.tree.heading("value", text="Nghĩa / Phiên âm / Mẫu dịch")
        self.tree.column("idx", width=65, anchor="e", stretch=False)
        self.tree.column("key", width=360, anchor="w")
        self.tree.column("value", width=480, anchor="w")

        y_scroll = ctk.CTkScrollbar(self.table_frame, orientation="vertical", command=self.tree.yview)
        x_scroll = ctk.CTkScrollbar(self.table_frame, orientation="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        self.tree.bind("<<TreeviewSelect>>", self._on_row_selected)
        self.tree.bind("<Delete>", lambda _e: self._delete_selected_rows())
        self.tree.bind("<Button-3>", self._show_tree_context_menu)
        self.tree.bind("<Button-2>", self._show_tree_context_menu)

        # 2. Khung chế độ Văn bản thô (.md)
        self.raw_frame = ctk.CTkFrame(self.center_container)
        self.raw_frame.grid(row=0, column=0, sticky="nsew")
        self.raw_frame.grid_columnconfigure(0, weight=1)
        self.raw_frame.grid_rowconfigure(0, weight=1)

        self.raw_textbox = ctk.CTkTextbox(
            self.raw_frame,
            wrap="none",
            font=ctk.CTkFont(family="Consolas", size=self._font_size + 1),
        )
        self.raw_textbox.grid(row=0, column=0, padx=6, pady=6, sticky="nsew")
        self.raw_frame.grid_remove()

        # Khung chỉnh sửa nhanh dòng đang chọn (dùng trong chế độ Bảng)
        self.edit_frame = ctk.CTkFrame(self)
        self.edit_frame.grid(row=2, column=0, padx=10, pady=(4, 4), sticky="ew")
        self.edit_frame.grid_columnconfigure(1, weight=1)
        self.edit_frame.grid_columnconfigure(3, weight=2)

        ctk.CTkLabel(self.edit_frame, text="Cụm gốc / Quy tắc:").grid(
            row=0, column=0, padx=(10, 6), pady=8, sticky="w"
        )
        self.edit_key_var = ctk.StringVar()
        ctk.CTkEntry(self.edit_frame, textvariable=self.edit_key_var).grid(
            row=0, column=1, padx=(0, 12), pady=8, sticky="ew"
        )

        ctk.CTkLabel(self.edit_frame, text="Giá trị / Nghĩa:").grid(
            row=0, column=2, padx=(0, 6), pady=8, sticky="w"
        )
        self.edit_val_var = ctk.StringVar()
        val_ent = ctk.CTkEntry(self.edit_frame, textvariable=self.edit_val_var)
        val_ent.grid(row=0, column=3, padx=(0, 12), pady=8, sticky="ew")
        val_ent.bind("<Return>", lambda _e: self._apply_row_edit())

        act_box = ctk.CTkFrame(self.edit_frame, fg_color="transparent")
        act_box.grid(row=0, column=4, padx=(0, 10), pady=8)
        ctk.CTkButton(act_box, text="Cập nhật dòng", width=110, command=self._apply_row_edit).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(act_box, text="+ Thêm mới", width=95, command=self._add_new_row).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(
            act_box,
            text="Xóa dòng",
            width=85,
            fg_color="#b91c1c",
            hover_color="#991b1b",
            command=self._delete_selected_rows,
        ).pack(side="left")

        # Thanh nút dưới cùng
        bottom_bar = ctk.CTkFrame(self, fg_color="transparent")
        bottom_bar.grid(row=3, column=0, padx=10, pady=(4, 10), sticky="ew")
        bottom_bar.grid_columnconfigure(0, weight=1)

        self.status_var = ctk.StringVar(value="Sẵn sàng chỉnh sửa.")
        ctk.CTkLabel(bottom_bar, textvariable=self.status_var, text_color="gray", anchor="w").grid(
            row=0, column=0, sticky="w"
        )

        ctk.CTkButton(
            bottom_bar,
            text="Lọc trùng lặp",
            width=120,
            height=34,
            fg_color="gray40",
            hover_color="gray30",
            command=self._deduplicate_rows,
        ).grid(row=0, column=1, padx=(6, 6))

        ctk.CTkButton(
            bottom_bar,
            text="Tải lại từ đĩa",
            width=120,
            height=34,
            fg_color="gray40",
            hover_color="gray30",
            command=self._load_file,
        ).grid(row=0, column=2, padx=(0, 6))

        ctk.CTkButton(
            bottom_bar,
            text="Lưu thay đổi",
            width=165,
            height=36,
            fg_color="#15803d",
            hover_color="#166534",
            command=self._save_changes,
        ).grid(row=0, column=3)

        self.bind("<Control-s>", lambda _e: self._save_changes())
        self.bind("<Control-plus>", lambda _e: self._change_font_size(1))
        self.bind("<Control-equal>", lambda _e: self._change_font_size(1))
        self.bind("<Control-minus>", lambda _e: self._change_font_size(-1))

        self._apply_tree_style()

    def _apply_tree_style(self) -> None:
        is_dark = ctk.get_appearance_mode().lower() == "dark"
        bg_col = "#242424" if is_dark else "#ffffff"
        fg_col = "#f0f0f0" if is_dark else "#111111"
        head_bg = "#333333" if is_dark else "#e5e7eb"
        sel_bg = "#1f6aa5"

        row_h = max(26, int(self._font_size * 1.8) + 6)
        self._style.configure(
            "DictEditor.Treeview",
            background=bg_col,
            foreground=fg_col,
            fieldbackground=bg_col,
            rowheight=row_h,
            font=("Segoe UI", self._font_size),
            borderwidth=0,
        )
        self._style.configure(
            "DictEditor.Treeview.Heading",
            background=head_bg,
            foreground=fg_col,
            font=("Segoe UI", max(10, self._font_size), "bold"),
            relief="flat",
        )
        self._style.map("DictEditor.Treeview", background=[("selected", sel_bg)], foreground=[("selected", "#ffffff")])
        self.raw_textbox.configure(font=ctk.CTkFont(family="Consolas", size=self._font_size + 1))

    def _change_font_size(self, delta: int) -> None:
        new_size = max(9, min(24, self._font_size + delta))
        if new_size == self._font_size:
            return
        self._font_size = new_size
        self.font_size_label.configure(text=f"{self._font_size}pt")
        if self._on_font_size_changed_cb:
            self._on_font_size_changed_cb(self._font_size)
        self._apply_tree_style()

    def _load_file(self) -> None:
        try:
            if not self._file_path.exists():
                self._file_path.parent.mkdir(parents=True, exist_ok=True)
                self._file_path.write_text("", encoding="utf-8")
            headers, rows = parse_dict_file_entries(self._file_path)
            self._header_comments = headers
            self._all_rows = rows
            self._selected_real_idx = None
            self.edit_key_var.set("")
            self.edit_val_var.set("")

            raw_txt = self._file_path.read_text(encoding="utf-8-sig", errors="replace")
            self.raw_textbox.delete("1.0", "end")
            self.raw_textbox.insert("1.0", raw_txt)

            self._refresh_tree()
            self.status_var.set(f"Đã nạp {len(rows):,} mục từ {self._file_path.name}")
        except Exception as err:
            messagebox.showerror("Lỗi đọc tệp", str(err), parent=self)

    def _sync_table_to_raw_text(self) -> None:
        out_lines: list[str] = list(self._header_comments)
        if out_lines and out_lines[-1].strip() != "":
            out_lines.append("")
        for r in self._all_rows:
            k = r.get("key", "").strip()
            v = r.get("value", "").strip()
            if not k:
                continue
            out_lines.append(f"{k}={v}" if v else k)
        self.raw_textbox.delete("1.0", "end")
        self.raw_textbox.insert("1.0", "\n".join(out_lines) + ("\n" if out_lines else ""))

    def _sync_raw_text_to_table(self) -> None:
        raw_lines = self.raw_textbox.get("1.0", "end-1c").splitlines()
        headers: list[str] = []
        rows: list[dict[str, str]] = []
        seen_entry = False
        for line in raw_lines:
            st = line.strip()
            if not st or st.startswith("#") or st.startswith("//"):
                if not seen_entry:
                    headers.append(line)
                continue
            seen_entry = True
            if "=" in st:
                k, v = st.split("=", 1)
                rows.append({"key": k.strip(), "value": v.strip()})
            else:
                rows.append({"key": st, "value": ""})
        self._header_comments = headers
        self._all_rows = rows
        self._refresh_tree()

    def _on_mode_switched(self, selected_mode: str) -> None:
        if selected_mode == "Văn bản thô (.md)" and self._current_mode != "raw":
            self._sync_table_to_raw_text()
            self.table_frame.grid_remove()
            self.edit_frame.grid_remove()
            self.raw_frame.grid()
            self._current_mode = "raw"
            self.status_var.set(f"Đang ở chế độ Văn bản thô ({self._file_path.name})")
        elif selected_mode == "Chế độ Bảng" and self._current_mode != "table":
            self._sync_raw_text_to_table()
            self.raw_frame.grid_remove()
            self.table_frame.grid()
            self.edit_frame.grid()
            self._current_mode = "table"

    def _refresh_tree(self) -> None:
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        q = self.search_var.get().strip().lower()
        self._filtered_indices = []
        # Giới hạn hiển thị tối đa 5.000 dòng đầu khớp bộ lọc trên Treeview để file lớn (như Phiên âm 22.000 dòng) mở tức thì
        display_cap = 5000
        shown = 0

        for idx, r in enumerate(self._all_rows):
            k = r.get("key", "")
            v = r.get("value", "")
            if q and (q not in k.lower() and q not in v.lower()):
                continue
            self._filtered_indices.append(idx)
            if shown < display_cap:
                self.tree.insert("", "end", iid=str(idx), values=(idx + 1, k, v))
                shown += 1

        total_match = len(self._filtered_indices)
        if total_match > display_cap:
            self.status_var.set(
                f"Hiển thị {display_cap:,} / {total_match:,} mục khớp (tổng {len(self._all_rows):,}) — gõ vào ô Tìm kiếm để lọc chính xác."
            )
        else:
            self.status_var.set(f"Hiển thị {total_match:,} / {len(self._all_rows):,} mục")

    def _set_category_for_selected(self, new_cat: str) -> None:
        sel = self.tree.selection()
        target_indices: list[int] = []
        if sel:
            target_indices = [int(iid) for iid in sel if 0 <= int(iid) < len(self._all_rows)]
        elif self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            target_indices = [self._selected_real_idx]
        if not target_indices:
            return

        for idx in target_indices:
            self._all_rows[idx]["category"] = new_cat
            iid = str(idx)
            if self.tree.exists(iid):
                vals, _ = self._row_display_values(self._all_rows[idx])
                self.tree.item(iid, values=vals)

        if self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            self.edit_cat_var.set(self._all_rows[self._selected_real_idx].get("category", new_cat))
        self.status_var.set(f"Đã đổi phân loại {len(target_indices)} dòng sang '{new_cat}'.")

    def _copy_selected_terms(self, mode: str = "pair") -> None:
        sel = self.tree.selection()
        if not sel:
            return
        lines: list[str] = []
        for iid in sel:
            idx = int(iid)
            if 0 <= idx < len(self._all_rows):
                r = self._all_rows[idx]
                t = r.get("term", "").strip()
                tr = r.get("translation", "").strip()
                if mode == "term":
                    lines.append(t)
                elif mode == "trans":
                    lines.append(tr)
                else:
                    lines.append(f"{t}={tr}")
        if lines:
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
            self.status_var.set(f"Đã sao chép {len(lines)} mục vào bộ nhớ tạm.")

    def _show_tree_context_menu(self, event) -> None:
        row_iid = self.tree.identify_row(event.y)
        if not row_iid:
            return

        current_sel = self.tree.selection()
        if row_iid not in current_sel:
            self.tree.selection_set(row_iid)
            self.tree.focus(row_iid)
        self._on_row_selected()

        sel_count = len(self.tree.selection())
        suffix_lbl = f" ({sel_count} dòng)" if sel_count > 1 else ""

        is_dark = ctk.get_appearance_mode().lower() == "dark"
        bg_c = "#2b2b2b" if is_dark else "#ffffff"
        fg_c = "#f3f4f6" if is_dark else "#111827"
        act_bg = "#1f6aa5"

        menu = tk.Menu(
            self,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )

        # 1. Submenu Đổi phân loại nhanh (hỗ trợ cả chọn 1 dòng hoặc nhiều dòng cùng lúc)
        cat_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )
        for cat_name in ("Tên người", "Địa danh", "Kỹ năng", "Vật phẩm", "Môn phái"):
            cat_menu.add_command(
                label=cat_name,
                command=lambda c=cat_name: self._set_category_for_selected(c),
            )
        menu.add_cascade(label=f"Đổi phân loại{suffix_lbl}", menu=cat_menu)

        menu.add_separator()

        # 2. Chuyển sang Phiên âm & Dịch tự động
        menu.add_command(
            label=f"Dùng phiên âm Hán Việt{suffix_lbl}",
            command=self._use_phien_am_for_selected,
        )
        menu.add_command(
            label=f"Dịch bằng Google Translate{suffix_lbl}",
            command=lambda: self._translate_selected_row("google"),
        )
        menu.add_command(
            label=f"Dịch bằng Bing Translator{suffix_lbl}",
            command=lambda: self._translate_selected_row("bing"),
        )

        menu.add_separator()

        # 3. Thêm nhanh vào các file từ điển / quy tắc
        menu.add_command(
            label="+ Thêm vào quy tắc (từ ví dụ)...",
            command=self._open_add_rule_from_selected,
            state="normal" if sel_count == 1 else "disabled",
        )
        menu.add_command(
            label=f"+ Thêm vào Name có sẵn{suffix_lbl}",
            command=self._add_selected_to_existing_names,
        )
        menu.add_command(
            label=f"+ Thêm vào VietPhrase{suffix_lbl}",
            command=self._add_selected_to_vietphrase,
        )
        menu.add_command(
            label=f"+ Thêm vào ignore_words{suffix_lbl}",
            command=self._add_selected_to_ignore_words,
        )

        menu.add_separator()

        # 4. Sao chép & Xóa dòng
        copy_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )
        copy_menu.add_command(label="Sao chép Cụm gốc=Bản dịch", command=lambda: self._copy_selected_terms("pair"))
        copy_menu.add_command(label="Sao chép Cụm gốc", command=lambda: self._copy_selected_terms("term"))
        copy_menu.add_command(label="Sao chép Bản dịch", command=lambda: self._copy_selected_terms("trans"))
        menu.add_cascade(label=f"Sao chép{suffix_lbl}", menu=copy_menu)

        menu.add_command(
            label=f"Xóa dòng{suffix_lbl}",
            command=self._delete_selected_rows,
        )

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_row_selected(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        real_idx = int(sel[0])
        if 0 <= real_idx < len(self._all_rows):
            self._selected_real_idx = real_idx
            r = self._all_rows[real_idx]
            self.edit_key_var.set(r.get("key", ""))
            self.edit_val_var.set(r.get("value", ""))

    def _apply_row_edit(self) -> None:
        if self._selected_real_idx is None or not (0 <= self._selected_real_idx < len(self._all_rows)):
            return
        nk = self.edit_key_var.get().strip()
        nv = self.edit_val_var.get().strip()
        if not nk:
            messagebox.showwarning("Thiếu dữ liệu", "Cụm gốc / Quy tắc không được để trống.", parent=self)
            return
        self._all_rows[self._selected_real_idx] = {"key": nk, "value": nv}
        iid = str(self._selected_real_idx)
        if self.tree.exists(iid):
            self.tree.item(iid, values=(self._selected_real_idx + 1, nk, nv))
        self.status_var.set(f"Đã cập nhật dòng #{self._selected_real_idx + 1}: {nk}={nv}")

    def _add_new_row(self) -> None:
        nk = self.edit_key_var.get().strip()
        nv = self.edit_val_var.get().strip()
        if not nk:
            messagebox.showwarning("Thiếu dữ liệu", "Nhập Cụm gốc / Quy tắc trước khi thêm mới.", parent=self)
            return
        self._all_rows.insert(0, {"key": nk, "value": nv})
        self._refresh_tree()
        self.status_var.set(f"Đã thêm mới lên đầu danh sách: {nk}={nv}")

    def _delete_selected_rows(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        to_remove = sorted({int(iid) for iid in sel}, reverse=True)
        for idx in to_remove:
            if 0 <= idx < len(self._all_rows):
                self._all_rows.pop(idx)
        self._selected_real_idx = None
        self.edit_key_var.set("")
        self.edit_val_var.set("")
        self._refresh_tree()
        self.status_var.set(f"Đã xóa {len(to_remove)} dòng.")

    def _deduplicate_rows(self) -> None:
        if self._current_mode == "raw":
            self._sync_raw_text_to_table()
        seen: set[str] = set()
        unique_rows: list[dict[str, str]] = []
        removed = 0
        for r in self._all_rows:
            k = r.get("key", "").strip()
            if not k:
                continue
            if k in seen:
                removed += 1
                continue
            seen.add(k)
            unique_rows.append(r)
        self._all_rows = unique_rows
        if self._current_mode == "raw":
            self._sync_table_to_raw_text()
        else:
            self._refresh_tree()
        self.status_var.set(f"Đã lọc bỏ {removed:,} mục trùng lặp. Còn lại {len(self._all_rows):,} mục.")

    def _save_changes(self) -> None:
        try:
            if self._current_mode == "raw":
                raw_content = self.raw_textbox.get("1.0", "end-1c")
                self._file_path.parent.mkdir(parents=True, exist_ok=True)
                self._file_path.write_text(raw_content + ("\n" if raw_content and not raw_content.endswith("\n") else ""), encoding="utf-8")
                self._sync_raw_text_to_table()
            else:
                save_dict_file_entries(self._file_path, self._header_comments, self._all_rows)
                self._sync_table_to_raw_text()

            self.status_var.set(f"Đã lưu {len(self._all_rows):,} mục vào {self._file_path.name}")
            if self._on_saved_cb:
                self._on_saved_cb(self._file_path, len(self._all_rows))
            messagebox.showinfo(
                "Đã lưu tệp",
                f"Đã lưu {len(self._all_rows):,} mục trực tiếp vào:\n{self._file_path}",
                parent=self,
            )
        except Exception as err:
            messagebox.showerror("Lỗi lưu tệp", str(err), parent=self)


class AddRuleFromSampleDialog(ctk.CTkToplevel):
    """Hộp thoại chọn & chỉnh sửa cụm từ cột 'Ví dụ trong truyện' để thêm nhanh vào file quy tắc."""

    def __init__(
        self,
        master: ctk.CTkToplevel,
        term: str,
        phien_am: str,
        translation: str,
        samples_raw: str,
        category: str,
        rule_files_map: dict[str, Path | None],
        default_lang: str = "zh",
        on_rule_saved_cb=None,
    ) -> None:
        super().__init__(master)
        self.title("Thêm vào file quy tắc từ Ví dụ trong truyện")
        self.geometry("760x500")
        self.minsize(660, 440)
        self.transient(master)
        self.grab_set()

        self._term = term.strip()
        self._phien_am = phien_am.strip()
        self._translation = translation.strip()
        self._rule_files_map = rule_files_map
        self._on_rule_saved_cb = on_rule_saved_cb

        # Tách danh sách ví dụ trong cột 'Ví dụ trong truyện' (bỏ phần phiên âm trong ngoặc đơn)
        self._sample_phrases: list[str] = []
        for raw_part in samples_raw.split(","):
            cleaned = raw_part.strip()
            if not cleaned:
                continue
            # Bỏ phần giải thích "(Hán Việt)" ở cuối nếu có
            if " (" in cleaned and cleaned.endswith(")"):
                cleaned = cleaned.rsplit(" (", 1)[0].strip()
            if cleaned and cleaned not in self._sample_phrases:
                self._sample_phrases.append(cleaned)

        cat_to_tag = {
            "Tên người": "<ne>",
            "Địa danh": "<location>",
            "Kỹ năng": "<skill>",
            "Vật phẩm": "<item>",
            "Môn phái": "<sect>",
        }
        self._default_tag = cat_to_tag.get(category, "<ne>")
        self._default_lang = default_lang if default_lang in ("zh", "ja", "ko") else "zh"

        self._build_ui()
        self.after(40, self.lift)
        self.after(50, self.focus_force)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Hàng 1: Thông tin cụm gốc & chọn file quy tắc ngôn ngữ đích
        top_f = ctk.CTkFrame(self)
        top_f.grid(row=0, column=0, padx=12, pady=(12, 6), sticky="ew")
        top_f.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            top_f,
            text=f"Cụm gốc đang chọn:  {self._term}   ({self._translation or self._phien_am})",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, padx=10, pady=(8, 6), sticky="w")

        ctk.CTkLabel(top_f, text="File quy tắc ngôn ngữ:").grid(row=1, column=0, padx=10, pady=(0, 8), sticky="w")
        lang_labels = {
            "zh": "Tiếng Trung (rule_name_zh.txt / .md)",
            "ja": "Tiếng Nhật (rule_name_ja.txt / .md)",
            "ko": "Tiếng Hàn (rule_name_ko.txt / .md)",
        }
        self._label_to_lang = {v: k for k, v in lang_labels.items()}
        self.lang_choice_var = ctk.StringVar(value=lang_labels.get(self._default_lang, lang_labels["zh"]))
        ctk.CTkOptionMenu(
            top_f,
            variable=self.lang_choice_var,
            values=list(lang_labels.values()),
            width=250,
            command=lambda _v: self._update_target_label(),
        ).grid(row=1, column=1, padx=(0, 8), pady=(0, 8), sticky="w")

        ctk.CTkLabel(top_f, text="Thẻ phân loại:").grid(row=1, column=2, padx=(6, 4), pady=(0, 8), sticky="e")
        self.tag_var = ctk.StringVar(value=self._default_tag)
        ctk.CTkOptionMenu(
            top_f,
            variable=self.tag_var,
            values=["<ne>", "<location>", "<skill>", "<item>", "<sect>"],
            width=120,
            command=lambda _v: self._on_sample_picked(),
        ).grid(row=1, column=3, padx=(0, 10), pady=(0, 8), sticky="e")

        self.target_path_var = ctk.StringVar()
        ctk.CTkLabel(top_f, textvariable=self.target_path_var, text_color="gray", anchor="w").grid(
            row=2, column=0, columnspan=4, padx=10, pady=(0, 8), sticky="ew"
        )
        self._update_target_label()

        # Hàng 2: Danh sách cụm ví dụ trong truyện để click chọn nhanh
        mid_f = ctk.CTkFrame(self)
        mid_f.grid(row=1, column=0, padx=12, pady=4, sticky="nsew")
        mid_f.grid_columnconfigure(0, weight=1)
        mid_f.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            mid_f,
            text="Chọn cụm trong cột 'Ví dụ trong truyện' (hoặc sửa trực tiếp mẫu quy tắc bên dưới):",
            anchor="w",
        ).grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")

        scroll = ctk.CTkScrollableFrame(mid_f, height=130)
        scroll.grid(row=1, column=0, padx=10, pady=(0, 8), sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        self.sample_var = ctk.StringVar(value=self._sample_phrases[0] if self._sample_phrases else "")
        if self._sample_phrases:
            for idx_s, sp in enumerate(self._sample_phrases):
                rb = ctk.CTkRadioButton(
                    scroll,
                    text=sp,
                    variable=self.sample_var,
                    value=sp,
                    command=self._on_sample_picked,
                )
                rb.grid(row=idx_s, column=0, padx=6, pady=3, sticky="w")
        else:
            ctk.CTkLabel(
                scroll,
                text="(Dòng này chưa có ví dụ trong truyện — bạn có thể nhập mẫu quy tắc thủ công bên dưới)",
                text_color="gray",
            ).grid(row=0, column=0, padx=6, pady=6, sticky="w")

        # Hàng 3: Ô chỉnh sửa Mẫu quy tắc & Mẫu dịch tiếng Việt
        edit_f = ctk.CTkFrame(self)
        edit_f.grid(row=2, column=0, padx=12, pady=(4, 6), sticky="ew")
        edit_f.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(edit_f, text="Mẫu quy tắc (Gốc):").grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")
        self.rule_lhs_var = ctk.StringVar()
        ctk.CTkEntry(edit_f, textvariable=self.rule_lhs_var).grid(
            row=0, column=1, padx=(0, 10), pady=(8, 4), sticky="ew"
        )

        ctk.CTkLabel(edit_f, text="Mẫu dịch (Việt):").grid(row=1, column=0, padx=10, pady=(4, 8), sticky="w")
        self.rule_rhs_var = ctk.StringVar()
        ctk.CTkEntry(
            edit_f,
            textvariable=self.rule_rhs_var,
            placeholder_text="VD: {0} tiên sinh  hoặc  thành {0}",
        ).grid(row=1, column=1, padx=(0, 10), pady=(4, 8), sticky="ew")

        # Hàng 4: Nút lưu / đóng
        btn_f = ctk.CTkFrame(self, fg_color="transparent")
        btn_f.grid(row=3, column=0, padx=12, pady=(4, 12), sticky="ew")
        btn_f.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(btn_f, text="Đóng", width=100, fg_color="gray40", hover_color="gray30", command=self.destroy).grid(
            row=0, column=1, padx=(0, 8)
        )
        ctk.CTkButton(
            btn_f,
            text="Lưu vào file quy tắc",
            width=185,
            height=34,
            fg_color="#15803d",
            hover_color="#166534",
            command=self._save_rule,
        ).grid(row=0, column=2)

        self._on_sample_picked()

    def _current_lang_code(self) -> str:
        return self._label_to_lang.get(self.lang_choice_var.get(), "zh")

    def _update_target_label(self) -> None:
        lc = self._current_lang_code()
        p = self._rule_files_map.get(lc)
        self.target_path_var.set(f"Tệp đích: {p}" if p else "Tệp đích: (Chưa cấu hình — sẽ hỏi nơi lưu)")

    def _on_sample_picked(self) -> None:
        sp = self.sample_var.get().strip()
        tag = self.tag_var.get().strip() or "<ne>"
        if sp and self._term and self._term in sp:
            lhs = sp.replace(self._term, tag, 1)
        elif sp:
            lhs = sp
        else:
            lhs = f"{tag}"
        self.rule_lhs_var.set(lhs)

        # Tự gợi ý mẫu dịch tiếng Việt tương ứng với phần hậu tố/tiền tố còn lại
        affix = lhs.replace(tag, "").strip()
        if affix:
            try:
                affix_vi = translate_single_text(affix, provider="google", source_lang=self._current_lang_code()).lower()
            except Exception:
                affix_vi = affix
            if lhs.startswith(tag):
                self.rule_rhs_var.set(f"{{0}} {affix_vi}".strip())
            elif lhs.endswith(tag):
                self.rule_rhs_var.set(f"{affix_vi} {{0}}".strip())
            else:
                self.rule_rhs_var.set(f"{{0}} {affix_vi}".strip())
        else:
            self.rule_rhs_var.set("{0}")

    def _save_rule(self) -> None:
        lhs = self.rule_lhs_var.get().strip()
        rhs = self.rule_rhs_var.get().strip()
        if not lhs or "=" in lhs:
            messagebox.showwarning("Mẫu quy tắc chưa hợp lệ", "Vui lòng nhập mẫu quy tắc hợp lệ (không chứa dấu '=').", parent=self)
            return
        if not any(tg in lhs for tg in ("<ne>", "<location>", "<skill>", "<item>", "<sect>")):
            messagebox.showwarning(
                "Thiếu thẻ phân loại",
                "Mẫu quy tắc cần chứa một thẻ như <ne>, <location>, <skill>, <item> hoặc <sect>.",
                parent=self,
            )
            return
        if not rhs:
            rhs = "{0}"

        lc = self._current_lang_code()
        target = self._rule_files_map.get(lc)
        if not target or not target.exists():
            base_dir = _get_worddata_root() / "WordData"
            base_dir.mkdir(parents=True, exist_ok=True)
            cand_txt = base_dir / f"rule_name_{lc}.txt"
            cand_md = base_dir / f"rule_name_{lc}.md"
            if cand_txt.exists():
                target = cand_txt
            elif cand_md.exists():
                target = cand_md
            else:
                picked = filedialog.asksaveasfilename(
                    parent=self,
                    title=f"Chọn hoặc tạo file quy tắc ({lc})",
                    initialdir=str(base_dir),
                    initialfile=f"rule_name_{lc}.txt",
                    defaultextension=".txt",
                    filetypes=[("Text / Markdown", "*.txt *.md"), ("Tất cả file", "*.*")],
                )
                if not picked:
                    return
                target = Path(picked)
            self._rule_files_map[lc] = target
            self._update_target_label()

        added, updated = append_entries_to_dict_file(target, [(lhs, rhs)], update_existing=True)
        if self._on_rule_saved_cb:
            self._on_rule_saved_cb(lc, target, lhs, rhs, added, updated)
        messagebox.showinfo(
            "Đã lưu quy tắc",
            f"Đã ghi quy tắc:\n{lhs}={rhs}\n\nvào tệp:\n{target}",
            parent=self,
        )
        self.destroy()


class MarkdownEditorWindow(ctk.CTkToplevel):
    """Cửa sổ xem, lọc, chỉnh sửa bảng *_Names.md (hỗ trợ cỡ chữ & xuống dòng) và xuất ra *_Names.txt."""

    def __init__(
        self,
        master: ctk.CTk,
        md_path: Path | None = None,
        txt_path: Path | None = None,
        existing_names_path: Path | None = None,
        vietphrase_path: Path | None = None,
        ignore_words_path: Path | None = None,
        rule_files_map: dict[str, Path | None] | None = None,
        default_lang: str = "zh",
        on_exported_cb=None,
        on_dict_updated_cb=None,
        initial_font_size: int = 12,
        on_font_size_changed_cb=None,
    ) -> None:
        super().__init__(master)
        self.title("Xem & Chỉnh sửa bảng Name (.md) -> Xuất *_Names.txt")
        self.geometry("1220x740")
        self.minsize(960, 580)

        self._md_path: Path | None = md_path
        self._txt_path: Path | None = txt_path
        self._existing_names_path: Path | None = existing_names_path
        self._vietphrase_path: Path | None = vietphrase_path
        self._ignore_words_path: Path | None = ignore_words_path
        self._rule_files_map: dict[str, Path | None] = rule_files_map or {}
        self._default_lang: str = default_lang or "zh"
        self._on_exported_cb = on_exported_cb
        self._on_dict_updated_cb = on_dict_updated_cb
        self._on_font_size_changed_cb = on_font_size_changed_cb
        self._font_size: int = max(9, min(24, int(initial_font_size or 12)))
        self._header_lines: list[str] = []
        self._all_rows: list[dict[str, str]] = []
        self._filtered_indices: list[int] = []
        self._selected_real_idx: int | None = None

        self._build_ui()
        self.after(50, self.lift)
        self.after(60, self.focus_force)

        if self._md_path and self._md_path.exists():
            self.load_md_file(self._md_path, self._txt_path)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Thanh công cụ trên cùng: đường dẫn file, tìm kiếm, lọc phân loại, chỉnh cỡ chữ
        top_bar = ctk.CTkFrame(self)
        top_bar.grid(row=0, column=0, padx=10, pady=(10, 6), sticky="ew")
        top_bar.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(top_bar, text="Mở file .md...", width=115, command=self._browse_md).grid(
            row=0, column=0, padx=(10, 6), pady=(8, 4)
        )
        self.md_label_var = ctk.StringVar(value="Chưa mở file .md nào")
        ctk.CTkEntry(top_bar, textvariable=self.md_label_var, state="readonly").grid(
            row=0, column=1, columnspan=5, padx=(0, 10), pady=(8, 4), sticky="ew"
        )

        ctk.CTkLabel(top_bar, text="Tìm kiếm:").grid(row=1, column=0, padx=(10, 6), pady=(0, 8), sticky="w")
        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_tree())
        ctk.CTkEntry(
            top_bar,
            textvariable=self.search_var,
            placeholder_text="Lọc theo cụm gốc, phiên âm, bản dịch hoặc ví dụ...",
        ).grid(row=1, column=1, padx=(0, 12), pady=(0, 8), sticky="ew")

        ctk.CTkLabel(top_bar, text="Phân loại:").grid(row=1, column=2, padx=(0, 6), pady=(0, 8), sticky="w")
        self.cat_filter_var = ctk.StringVar(value="Tất cả")
        ctk.CTkOptionMenu(
            top_bar,
            variable=self.cat_filter_var,
            values=["Tất cả", "Tên người", "Địa danh", "Kỹ năng", "Vật phẩm", "Môn phái"],
            width=135,
            command=lambda _v: self._refresh_tree(),
        ).grid(row=1, column=3, padx=(0, 12), pady=(0, 8))

        # Cụm điều chỉnh kích cỡ font chữ & bật/tắt xuống dòng
        font_box = ctk.CTkFrame(top_bar, fg_color="transparent")
        font_box.grid(row=1, column=4, columnspan=2, padx=(0, 10), pady=(0, 8), sticky="e")

        self.chk_wrap_lines = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            font_box,
            text="Xuống dòng quy tắc / ví dụ",
            variable=self.chk_wrap_lines,
            command=self._refresh_tree,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkLabel(font_box, text="Cỡ chữ:").pack(side="left", padx=(0, 4))
        ctk.CTkButton(font_box, text="A-", width=34, height=28, command=lambda: self._change_font_size(-1)).pack(
            side="left", padx=(0, 3)
        )
        self.font_size_label = ctk.CTkLabel(font_box, text=f"{self._font_size}pt", width=38)
        self.font_size_label.pack(side="left")
        ctk.CTkButton(font_box, text="A+", width=34, height=28, command=lambda: self._change_font_size(1)).pack(
            side="left", padx=(3, 0)
        )

        # Khu vực bảng dữ liệu Treeview
        table_frame = ctk.CTkFrame(self)
        table_frame.grid(row=1, column=0, padx=10, pady=4, sticky="nsew")
        table_frame.grid_columnconfigure(0, weight=1)
        table_frame.grid_rowconfigure(0, weight=1)

        self._style = ttk.Style(self)
        try:
            self._style.theme_use("clam")
        except Exception:
            pass

        cols = ("term", "phien_am", "translation", "rules", "samples", "category", "count")
        self.tree = ttk.Treeview(
            table_frame,
            columns=cols,
            show="headings",
            style="MdEditor.Treeview",
            selectmode="extended",
        )

        headers = {
            "term": ("Cụm từ", 130, "w"),
            "phien_am": ("Phiên âm", 145, "w"),
            "translation": ("Bản dịch (Xuất ra .txt)", 190, "w"),
            "rules": ("Quy tắc khớp", 175, "w"),
            "samples": ("Ví dụ trong truyện", 330, "w"),
            "category": ("Phân loại", 105, "center"),
            "count": ("Số lần", 70, "e"),
        }
        for c_id, (c_title, c_w, c_anchor) in headers.items():
            self.tree.heading(c_id, text=c_title)
            self.tree.column(c_id, width=c_w, anchor=c_anchor)  # type: ignore[arg-type]

        y_scroll = ctk.CTkScrollbar(table_frame, orientation="vertical", command=self.tree.yview)
        x_scroll = ctk.CTkScrollbar(table_frame, orientation="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        self.tree.bind("<<TreeviewSelect>>", self._on_row_selected)
        self.tree.bind("<Delete>", lambda _e: self._delete_selected_rows())
        self.tree.bind("<Button-3>", self._show_tree_context_menu)
        self.tree.bind("<Button-2>", self._show_tree_context_menu)
        self.bind("<Control-plus>", lambda _e: self._change_font_size(1))
        self.bind("<Control-equal>", lambda _e: self._change_font_size(1))
        self.bind("<Control-minus>", lambda _e: self._change_font_size(-1))

        # Khung chỉnh sửa nhanh dòng đang chọn
        edit_frame = ctk.CTkFrame(self)
        edit_frame.grid(row=2, column=0, padx=10, pady=(4, 4), sticky="ew")
        edit_frame.grid_columnconfigure(1, weight=1)
        edit_frame.grid_columnconfigure(3, weight=2)

        ctk.CTkLabel(edit_frame, text="Cụm gốc:").grid(row=0, column=0, padx=(10, 6), pady=8, sticky="w")
        self.edit_term_var = ctk.StringVar()
        ctk.CTkEntry(edit_frame, textvariable=self.edit_term_var, width=150).grid(
            row=0, column=1, padx=(0, 12), pady=8, sticky="ew"
        )

        ctk.CTkLabel(edit_frame, text="Bản dịch:").grid(row=0, column=2, padx=(0, 6), pady=8, sticky="w")
        self.edit_trans_var = ctk.StringVar()
        trans_entry = ctk.CTkEntry(edit_frame, textvariable=self.edit_trans_var)
        trans_entry.grid(row=0, column=3, padx=(0, 12), pady=8, sticky="ew")
        trans_entry.bind("<Return>", lambda _e: self._apply_row_edit())

        ctk.CTkLabel(edit_frame, text="Phân loại:").grid(row=0, column=4, padx=(0, 6), pady=8, sticky="w")
        self.edit_cat_var = ctk.StringVar(value="Tên người")
        ctk.CTkOptionMenu(
            edit_frame,
            variable=self.edit_cat_var,
            values=["Tên người", "Địa danh", "Kỹ năng", "Vật phẩm", "Môn phái"],
            width=125,
        ).grid(row=0, column=5, padx=(0, 10), pady=8)

        act_row = ctk.CTkFrame(edit_frame, fg_color="transparent")
        act_row.grid(row=0, column=6, padx=(0, 10), pady=(8, 4))
        ctk.CTkButton(act_row, text="Cập nhật dòng", width=110, command=self._apply_row_edit).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(
            act_row,
            text="Dùng phiên âm",
            width=105,
            fg_color="gray40",
            hover_color="gray30",
            command=self._use_phien_am_for_selected,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(act_row, text="+ Thêm mới", width=90, command=self._add_new_row).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            act_row,
            text="Xóa dòng",
            width=85,
            fg_color="#b91c1c",
            hover_color="#991b1b",
            command=self._delete_selected_rows,
        ).pack(side="left")

        dict_row = ctk.CTkFrame(edit_frame, fg_color="transparent")
        dict_row.grid(row=1, column=0, columnspan=7, padx=10, pady=(0, 8), sticky="ew")
        dict_row.grid_columnconfigure(2, weight=1)

        ctk.CTkButton(
            dict_row,
            text="Google Translate",
            width=135,
            height=30,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=lambda: self._translate_selected_row("google"),
        ).grid(row=0, column=0, padx=(0, 6))

        ctk.CTkButton(
            dict_row,
            text="Bing Translator",
            width=130,
            height=30,
            fg_color="#0d9488",
            hover_color="#0f766e",
            command=lambda: self._translate_selected_row("bing"),
        ).grid(row=0, column=1, padx=(0, 12))

        ctk.CTkLabel(
            dict_row,
            text="Dịch dòng chọn hoặc chuyển nhanh vào từ điển / quy tắc:",
            text_color="gray",
            anchor="w",
        ).grid(row=0, column=2, sticky="w")

        ctk.CTkButton(
            dict_row,
            text="+ Thêm vào quy tắc",
            width=155,
            height=30,
            fg_color="#6d28d9",
            hover_color="#5b21b6",
            command=self._open_add_rule_from_selected,
        ).grid(row=0, column=3, padx=(8, 6))

        ctk.CTkButton(
            dict_row,
            text="+ Thêm vào Name",
            width=135,
            height=30,
            fg_color="#0369a1",
            hover_color="#075985",
            command=self._add_selected_to_existing_names,
        ).grid(row=0, column=4, padx=(0, 5))

        ctk.CTkButton(
            dict_row,
            text="+ Thêm vào VietPhrase",
            width=165,
            height=30,
            fg_color="#047857",
            hover_color="#065f46",
            command=self._add_selected_to_vietphrase,
        ).grid(row=0, column=5, padx=(0, 5))

        ctk.CTkButton(
            dict_row,
            text="+ Thêm vào ignore_words",
            width=170,
            height=30,
            fg_color="#b45309",
            hover_color="#92400e",
            command=self._add_selected_to_ignore_words,
        ).grid(row=0, column=6)

        # Thanh nút lưu & xuất dưới cùng
        bottom_bar = ctk.CTkFrame(self, fg_color="transparent")
        bottom_bar.grid(row=3, column=0, padx=10, pady=(4, 10), sticky="ew")
        bottom_bar.grid_columnconfigure(0, weight=1)

        self.status_var = ctk.StringVar(value="Sẵn sàng chỉnh sửa.")
        ctk.CTkLabel(bottom_bar, textvariable=self.status_var, text_color="gray", anchor="w").grid(
            row=0, column=0, sticky="w"
        )

        ctk.CTkButton(bottom_bar, text="Lưu thay đổi (.md)", width=155, height=36, command=self._save_md_only).grid(
            row=0, column=1, padx=(8, 8)
        )
        ctk.CTkButton(
            bottom_bar,
            text="Xuất *_Names.txt",
            width=185,
            height=36,
            fg_color="#15803d",
            hover_color="#166534",
            command=self._save_and_export_txt,
        ).grid(row=0, column=2)

        self._apply_tree_style(max_lines=1)

    def _format_multiline_cell(self, raw_val: str) -> str:
        """Tách các mục phân cách bởi dấu phẩy thành từng dòng riêng để dễ đọc trong bảng."""
        if not raw_val or not self.chk_wrap_lines.get():
            return raw_val
        parts = [p.strip() for p in raw_val.split(",") if p.strip()]
        if len(parts) <= 1:
            return raw_val
        return "\n".join(parts)

    def _apply_tree_style(self, max_lines: int = 1) -> None:
        is_dark = ctk.get_appearance_mode().lower() == "dark"
        bg_col = "#242424" if is_dark else "#ffffff"
        fg_col = "#f0f0f0" if is_dark else "#111111"
        head_bg = "#333333" if is_dark else "#e5e7eb"
        sel_bg = "#1f6aa5"

        line_px = int(self._font_size * 1.65) + 6
        eff_lines = max(1, min(5, max_lines)) if self.chk_wrap_lines.get() else 1
        row_h = max(28, eff_lines * line_px + 6)

        self._style.configure(
            "MdEditor.Treeview",
            background=bg_col,
            foreground=fg_col,
            fieldbackground=bg_col,
            rowheight=row_h,
            font=("Segoe UI", self._font_size),
            borderwidth=0,
        )
        self._style.configure(
            "MdEditor.Treeview.Heading",
            background=head_bg,
            foreground=fg_col,
            font=("Segoe UI", max(10, self._font_size), "bold"),
            relief="flat",
        )
        self._style.map("MdEditor.Treeview", background=[("selected", sel_bg)], foreground=[("selected", "#ffffff")])

    def _change_font_size(self, delta: int) -> None:
        new_size = max(9, min(24, self._font_size + delta))
        if new_size == self._font_size:
            return
        self._font_size = new_size
        self.font_size_label.configure(text=f"{self._font_size}pt")
        if self._on_font_size_changed_cb:
            self._on_font_size_changed_cb(self._font_size)
        self._refresh_tree()

    def _browse_md(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Chọn file bảng kiểm tra .md",
            filetypes=[("Markdown Table", "*.md"), ("Tất cả file", "*.*")],
        )
        if path:
            p = Path(path)
            self.load_md_file(p, p.with_suffix(".txt"))

    def load_md_file(self, md_path: Path, txt_path: Path | None = None) -> None:
        try:
            headers, rows = parse_markdown_table(md_path)
            self._md_path = md_path
            self._txt_path = txt_path or md_path.with_suffix(".txt")
            self._header_lines = headers
            self._all_rows = rows
            self._selected_real_idx = None
            self.md_label_var.set(str(md_path))
            self._refresh_tree()
            self.status_var.set(f"Đã nạp {len(rows):,} mục từ {md_path.name}")
        except Exception as err:
            messagebox.showerror("Lỗi đọc file .md", str(err), parent=self)

    def _row_display_values(self, r: dict[str, str]) -> tuple[tuple[str, ...], int]:
        rules_disp = self._format_multiline_cell(r.get("rules", ""))
        samples_disp = self._format_multiline_cell(r.get("samples", ""))
        max_ln = max(rules_disp.count("\n") + 1, samples_disp.count("\n") + 1)
        vals = (
            r.get("term", ""),
            r.get("phien_am", ""),
            r.get("translation", ""),
            rules_disp,
            samples_disp,
            r.get("category", ""),
            r.get("count", ""),
        )
        return vals, max_ln

    def _refresh_tree(self) -> None:
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        q = self.search_var.get().strip().lower()
        cat_f = self.cat_filter_var.get()
        self._filtered_indices = []
        peak_lines = 1

        for idx, r in enumerate(self._all_rows):
            if cat_f != "Tất cả" and r.get("category", "") != cat_f:
                continue
            if q:
                hay = " ".join(
                    [
                        r.get("term", ""),
                        r.get("phien_am", ""),
                        r.get("translation", ""),
                        r.get("samples", ""),
                    ]
                ).lower()
                if q not in hay:
                    continue
            self._filtered_indices.append(idx)
            vals, row_lines = self._row_display_values(r)
            if row_lines > peak_lines:
                peak_lines = row_lines
            self.tree.insert("", "end", iid=str(idx), values=vals)

        self._apply_tree_style(max_lines=peak_lines)
        self.status_var.set(f"Hiển thị {len(self._filtered_indices):,} / {len(self._all_rows):,} mục")

    def _set_category_for_selected(self, new_cat: str) -> None:
        sel = self.tree.selection()
        target_indices: list[int] = []
        if sel:
            target_indices = [int(iid) for iid in sel if 0 <= int(iid) < len(self._all_rows)]
        elif self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            target_indices = [self._selected_real_idx]
        if not target_indices:
            return

        for idx in target_indices:
            self._all_rows[idx]["category"] = new_cat
            iid = str(idx)
            if self.tree.exists(iid):
                vals, _ = self._row_display_values(self._all_rows[idx])
                self.tree.item(iid, values=vals)

        if self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            self.edit_cat_var.set(self._all_rows[self._selected_real_idx].get("category", new_cat))
        self.status_var.set(f"Đã đổi phân loại {len(target_indices)} dòng sang '{new_cat}'.")

    def _copy_selected_terms(self, mode: str = "pair") -> None:
        sel = self.tree.selection()
        if not sel:
            return
        lines: list[str] = []
        for iid in sel:
            idx = int(iid)
            if 0 <= idx < len(self._all_rows):
                r = self._all_rows[idx]
                t = r.get("term", "").strip()
                tr = r.get("translation", "").strip()
                if mode == "term":
                    lines.append(t)
                elif mode == "trans":
                    lines.append(tr)
                else:
                    lines.append(f"{t}={tr}")
        if lines:
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
            self.status_var.set(f"Đã sao chép {len(lines)} mục vào bộ nhớ tạm.")

    def _show_tree_context_menu(self, event) -> None:
        row_iid = self.tree.identify_row(event.y)
        if not row_iid:
            return

        current_sel = self.tree.selection()
        if row_iid not in current_sel:
            self.tree.selection_set(row_iid)
            self.tree.focus(row_iid)
        self._on_row_selected()

        sel_count = len(self.tree.selection())
        suffix_lbl = f" ({sel_count} dòng)" if sel_count > 1 else ""

        is_dark = ctk.get_appearance_mode().lower() == "dark"
        bg_c = "#2b2b2b" if is_dark else "#ffffff"
        fg_c = "#f3f4f6" if is_dark else "#111827"
        act_bg = "#1f6aa5"

        menu = tk.Menu(
            self,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )

        # 1. Submenu Đổi phân loại nhanh (hỗ trợ cả chọn 1 dòng hoặc nhiều dòng cùng lúc)
        cat_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )
        for cat_name in ("Tên người", "Địa danh", "Kỹ năng", "Vật phẩm", "Môn phái"):
            cat_menu.add_command(
                label=cat_name,
                command=lambda c=cat_name: self._set_category_for_selected(c),
            )
        menu.add_cascade(label=f"Đổi phân loại{suffix_lbl}", menu=cat_menu)

        menu.add_separator()

        # 2. Chuyển sang Phiên âm & Dịch tự động
        menu.add_command(
            label=f"Dùng phiên âm Hán Việt{suffix_lbl}",
            command=self._use_phien_am_for_selected,
        )
        menu.add_command(
            label=f"Dịch bằng Google Translate{suffix_lbl}",
            command=lambda: self._translate_selected_row("google"),
        )
        menu.add_command(
            label=f"Dịch bằng Bing Translator{suffix_lbl}",
            command=lambda: self._translate_selected_row("bing"),
        )

        menu.add_separator()

        # 3. Thêm nhanh vào các file từ điển / quy tắc
        menu.add_command(
            label="+ Thêm vào quy tắc (từ ví dụ)...",
            command=self._open_add_rule_from_selected,
            state="normal" if sel_count == 1 else "disabled",
        )
        menu.add_command(
            label=f"+ Thêm vào Name có sẵn{suffix_lbl}",
            command=self._add_selected_to_existing_names,
        )
        menu.add_command(
            label=f"+ Thêm vào VietPhrase{suffix_lbl}",
            command=self._add_selected_to_vietphrase,
        )
        menu.add_command(
            label=f"+ Thêm vào ignore_words{suffix_lbl}",
            command=self._add_selected_to_ignore_words,
        )

        menu.add_separator()

        # 4. Sao chép & Xóa dòng
        copy_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=bg_c,
            fg=fg_c,
            activebackground=act_bg,
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        )
        copy_menu.add_command(label="Sao chép Cụm gốc=Bản dịch", command=lambda: self._copy_selected_terms("pair"))
        copy_menu.add_command(label="Sao chép Cụm gốc", command=lambda: self._copy_selected_terms("term"))
        copy_menu.add_command(label="Sao chép Bản dịch", command=lambda: self._copy_selected_terms("trans"))
        menu.add_cascade(label=f"Sao chép{suffix_lbl}", menu=copy_menu)

        menu.add_command(
            label=f"Xóa dòng{suffix_lbl}",
            command=self._delete_selected_rows,
        )

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_row_selected(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        real_idx = int(sel[0])
        if 0 <= real_idx < len(self._all_rows):
            self._selected_real_idx = real_idx
            r = self._all_rows[real_idx]
            self.edit_term_var.set(r.get("term", ""))
            self.edit_trans_var.set(r.get("translation", ""))
            self.edit_cat_var.set(r.get("category", "Tên người") or "Tên người")

    def _apply_row_edit(self) -> None:
        if self._selected_real_idx is None or not (0 <= self._selected_real_idx < len(self._all_rows)):
            return
        new_term = self.edit_term_var.get().strip()
        new_trans = self.edit_trans_var.get().strip()
        new_cat = self.edit_cat_var.get().strip()
        if not new_term:
            messagebox.showwarning("Thiếu dữ liệu", "Cụm gốc không được để trống.", parent=self)
            return
        row = self._all_rows[self._selected_real_idx]
        row["term"] = new_term
        row["translation"] = new_trans
        row["category"] = new_cat
        iid = str(self._selected_real_idx)
        if self.tree.exists(iid):
            vals, _ = self._row_display_values(row)
            self.tree.item(iid, values=vals)
        self.status_var.set(f"Đã cập nhật: {new_term} = {new_trans}")

    def _use_phien_am_for_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        updated = 0
        for iid in sel:
            idx = int(iid)
            if 0 <= idx < len(self._all_rows):
                pa = self._all_rows[idx].get("phien_am", "").strip()
                if pa:
                    self._all_rows[idx]["translation"] = pa
                    updated += 1
        self._refresh_tree()
        if self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            self.edit_trans_var.set(self._all_rows[self._selected_real_idx].get("translation", ""))
        self.status_var.set(f"Đã chuyển {updated} mục sang Phiên âm Hán Việt.")

    def _add_new_row(self) -> None:
        new_term = self.edit_term_var.get().strip()
        new_trans = self.edit_trans_var.get().strip()
        new_cat = self.edit_cat_var.get().strip() or "Tên người"
        if not new_term:
            messagebox.showwarning("Thiếu dữ liệu", "Nhập Cụm gốc và Bản dịch trước khi thêm mới.", parent=self)
            return
        self._all_rows.insert(
            0,
            {
                "term": new_term,
                "phien_am": "",
                "translation": new_trans,
                "rules": "`thủ công`",
                "samples": "",
                "category": new_cat,
                "count": "1",
            },
        )
        self._refresh_tree()
        self.status_var.set(f"Đã thêm mới: {new_term} = {new_trans}")

    def _translate_selected_row(self, provider: str) -> None:
        sel = self.tree.selection()
        target_indices: list[int] = []
        if sel:
            target_indices = [int(iid) for iid in sel if 0 <= int(iid) < len(self._all_rows)]
        elif self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
            target_indices = [self._selected_real_idx]

        if not target_indices and not self.edit_term_var.get().strip():
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn ít nhất 1 dòng trong bảng để dịch.", parent=self)
            return

        label = "Google Translate" if provider == "google" else "Bing Translator"
        self.status_var.set(f"Đang dịch {max(1, len(target_indices))} dòng qua {label}...")

        def _worker_tr() -> None:
            try:
                if not target_indices:
                    term = self.edit_term_var.get().strip()
                    tr = translate_single_text(term, provider=provider, source_lang=self._default_lang)
                    self.after(0, lambda: self.edit_trans_var.set(tr))
                    self.after(0, lambda: self.status_var.set(f"[{label}] {term} -> {tr}"))
                    return

                updated_cnt = 0
                for idx in target_indices:
                    row = self._all_rows[idx]
                    term = row.get("term", "").strip()
                    if not term:
                        continue
                    tr = translate_single_text(term, provider=provider, source_lang=self._default_lang)
                    if tr:
                        row["translation"] = tr
                        updated_cnt += 1

                def _apply_ui() -> None:
                    for idx in target_indices:
                        iid = str(idx)
                        if self.tree.exists(iid):
                            vals, _ = self._row_display_values(self._all_rows[idx])
                            self.tree.item(iid, values=vals)
                    if self._selected_real_idx is not None and 0 <= self._selected_real_idx < len(self._all_rows):
                        self.edit_trans_var.set(self._all_rows[self._selected_real_idx].get("translation", ""))
                    self.status_var.set(f"Đã dịch xong {updated_cnt} dòng bằng {label}.")

                self.after(0, _apply_ui)
            except Exception as err:
                self.after(0, lambda: self.status_var.set(f"Lỗi {label}: {err}"))
                self.after(0, lambda: messagebox.showerror(f"Lỗi {label}", str(err), parent=self))

        threading.Thread(target=_worker_tr, daemon=True).start()

    def _open_add_rule_from_selected(self) -> None:
        sel = self.tree.selection()
        idx: int | None = None
        if sel:
            idx = int(sel[0])
        elif self._selected_real_idx is not None:
            idx = self._selected_real_idx

        if idx is None or not (0 <= idx < len(self._all_rows)):
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng chọn 1 dòng trong bảng (có cột 'Ví dụ trong truyện') trước khi thêm vào quy tắc.",
                parent=self,
            )
            return

        row = self._all_rows[idx]
        term = row.get("term", "").strip()
        if not term:
            return

        def _on_rule_saved(lc: str, target_path: Path, lhs: str, rhs: str, added: int, updated: int) -> None:
            self._rule_files_map[lc] = target_path
            self.status_var.set(f"Đã lưu quy tắc '{lhs}={rhs}' vào {target_path.name}")
            if self._on_dict_updated_cb:
                self._on_dict_updated_cb(f"rule_{lc}", target_path, added, updated)

        AddRuleFromSampleDialog(
            self,
            term=term,
            phien_am=row.get("phien_am", ""),
            translation=row.get("translation", ""),
            samples_raw=row.get("samples", ""),
            category=row.get("category", "Tên người"),
            rule_files_map=self._rule_files_map,
            default_lang=self._default_lang,
            on_rule_saved_cb=_on_rule_saved,
        )

    def _collect_selected_entries(self, prefer_phien_am: bool = False) -> list[tuple[int, str, str]]:
        """Lấy danh sách (index, term, value) từ các dòng đang chọn trên bảng."""
        sel = self.tree.selection()
        items: list[tuple[int, str, str]] = []
        if sel:
            for iid in sel:
                idx = int(iid)
                if 0 <= idx < len(self._all_rows):
                    r = self._all_rows[idx]
                    term = r.get("term", "").strip()
                    pa = r.get("phien_am", "").strip()
                    tr = r.get("translation", "").strip()
                    val = (pa or tr) if prefer_phien_am else (tr or pa)
                    if term:
                        items.append((idx, term, val))
        elif self.edit_term_var.get().strip():
            term = self.edit_term_var.get().strip()
            val = self.edit_trans_var.get().strip()
            items.append((-1, term, val))
        return items

    def _resolve_target_dict_path(self, current_path: Path | None, default_rel: str, title: str) -> Path | None:
        if current_path and current_path.exists():
            return current_path
        base_dir = _get_worddata_root()
        cand = base_dir / default_rel
        if cand.exists():
            return cand
        picked = filedialog.asksaveasfilename(
            parent=self,
            title=title,
            initialdir=str(cand.parent if cand.parent.exists() else base_dir),
            initialfile=cand.name,
            defaultextension=".txt",
            filetypes=[("Text / Markdown", "*.txt *.md"), ("Tất cả file", "*.*")],
        )
        return Path(picked) if picked else None

    def _add_selected_to_existing_names(self) -> None:
        selected = self._collect_selected_entries(prefer_phien_am=False)
        if not selected:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn ít nhất 1 dòng trong bảng trước.", parent=self)
            return

        target = self._resolve_target_dict_path(
            self._existing_names_path,
            "WordData/Names.txt",
            "Chọn file Name có sẵn (Names.txt)",
        )
        if not target:
            return
        self._existing_names_path = target

        pairs = [(term, val) for _, term, val in selected]
        added, updated = append_entries_to_dict_file(target, pairs, update_existing=True)
        self.status_var.set(f"Đã thêm {added} mới, cập nhật {updated} mục vào {target.name}")
        if self._on_dict_updated_cb:
            self._on_dict_updated_cb("existing", target, added, updated)
        messagebox.showinfo(
            "Đã thêm vào Name có sẵn",
            f"Đã ghi vào tệp:\n{target}\n\n- Thêm mới: {added} mục\n- Cập nhật: {updated} mục",
            parent=self,
        )

    def _add_selected_to_vietphrase(self) -> None:
        selected = self._collect_selected_entries(prefer_phien_am=False)
        if not selected:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn ít nhất 1 dòng trong bảng trước.", parent=self)
            return

        target = self._resolve_target_dict_path(
            self._vietphrase_path,
            "WordData/Vietphrase.txt",
            "Chọn file VietPhrase (Vietphrase.txt)",
        )
        if not target:
            return
        self._vietphrase_path = target

        pairs = [(term, val) for _, term, val in selected]
        added, updated = append_entries_to_dict_file(target, pairs, update_existing=True)
        self.status_var.set(f"Đã thêm {added} mới, cập nhật {updated} mục vào {target.name}")
        if self._on_dict_updated_cb:
            self._on_dict_updated_cb("vietphrase", target, added, updated)
        messagebox.showinfo(
            "Đã thêm vào VietPhrase",
            f"Đã ghi vào tệp:\n{target}\n\n- Thêm mới: {added} mục\n- Cập nhật: {updated} mục",
            parent=self,
        )

    def _add_selected_to_ignore_words(self) -> None:
        selected = self._collect_selected_entries(prefer_phien_am=True)
        if not selected:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn ít nhất 1 dòng trong bảng trước.", parent=self)
            return

        target = self._resolve_target_dict_path(
            self._ignore_words_path,
            "WordData/ignore_words.txt",
            "Chọn file từ bỏ qua (ignore_words.txt)",
        )
        if not target:
            return
        self._ignore_words_path = target

        pairs = [(term, val) for _, term, val in selected]
        added, updated = append_entries_to_dict_file(target, pairs, update_existing=True)

        # Tự động loại bỏ các cụm vừa đưa vào ignore_words khỏi bảng .md đang mở để bảng sạch ngay
        to_remove = sorted({idx for idx, _, _ in selected if idx >= 0}, reverse=True)
        for idx in to_remove:
            if 0 <= idx < len(self._all_rows):
                self._all_rows.pop(idx)
        self._selected_real_idx = None
        self.edit_term_var.set("")
        self.edit_trans_var.set("")
        self._refresh_tree()

        self.status_var.set(
            f"Đã thêm {added} mới ({updated} cập nhật) vào {target.name} và xóa {len(to_remove)} dòng khỏi bảng."
        )
        if self._on_dict_updated_cb:
            self._on_dict_updated_cb("ignore", target, added, updated)
        messagebox.showinfo(
            "Đã thêm vào ignore_words",
            f"Đã lưu vào tệp từ bỏ qua:\n{target}\n\n"
            f"- Thêm mới: {added} mục\n"
            f"- Cập nhật: {updated} mục\n"
            f"- Đã gỡ {len(to_remove)} dòng khỏi bảng .md hiện tại.",
            parent=self,
        )

    def _delete_selected_rows(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        to_remove = sorted({int(iid) for iid in sel}, reverse=True)
        for idx in to_remove:
            if 0 <= idx < len(self._all_rows):
                self._all_rows.pop(idx)
        self._selected_real_idx = None
        self.edit_term_var.set("")
        self.edit_trans_var.set("")
        self._refresh_tree()
        self.status_var.set(f"Đã xóa {len(to_remove)} dòng khỏi danh sách.")

    def _save_md_only(self) -> bool:
        if not self._md_path:
            path = filedialog.asksaveasfilename(
                parent=self,
                title="Lưu file Markdown",
                defaultextension=".md",
                filetypes=[("Markdown Table", "*.md")],
            )
            if not path:
                return False
            self._md_path = Path(path)
            self.md_label_var.set(str(self._md_path))
        save_markdown_rows(self._md_path, self._header_lines, self._all_rows)
        self.status_var.set(f"Đã lưu thay đổi vào {self._md_path.name}")
        return True

    def _save_and_export_txt(self) -> None:
        if self._md_path:
            save_markdown_rows(self._md_path, self._header_lines, self._all_rows)

        target_txt = self._txt_path or (self._md_path.with_suffix(".txt") if self._md_path else None)
        if not target_txt:
            path = filedialog.asksaveasfilename(
                parent=self,
                title="Xuất file *_Names.txt",
                defaultextension=".txt",
                filetypes=[("Names TXT", "*.txt")],
            )
            if not path:
                return
            target_txt = Path(path)

        saved_txt = export_names_from_rows(self._all_rows, target_txt)
        self._txt_path = saved_txt
        self.status_var.set(f"Đã lưu .md và xuất {len(self._all_rows):,} Name ra {saved_txt.name}")
        if self._on_exported_cb:
            self._on_exported_cb(saved_txt, self._md_path)
        messagebox.showinfo(
            "Xuất thành công",
            f"Đã cập nhật bảng .md và xuất {len(self._all_rows):,} Name sang:\n{saved_txt}",
            parent=self,
        )


class RuleNameApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Rule Name Extractor - Trích xuất Name theo quy tắc <ne>")
        self.geometry("1020x710")
        self.minsize(900, 600)

        self._is_running = False
        self._auto_out_txt = ""
        self._last_txt: Path | None = None
        self._last_md: Path | None = None
        self._config_path = Path(__file__).resolve().parent / "app_settings.json"
        self._md_font_size: int = 12

        self._build_ui()
        self._load_settings_and_defaults()

    def _default_cpu_workers(self) -> int:
        cpu_cnt = os.cpu_count() or 4
        return max(2, min(4, cpu_cnt // 4 if cpu_cnt >= 8 else 2))

    def _default_worddata_candidates(self) -> dict[str, list[str]]:
        return {
            "ko_rule": [
                "WordData/rule_name_ko.txt",
                "WordData/korea.txt",
                "WordData/rule_name_ko.txt",
                "WordData/korea.md",
                "rule_name_ko.txt",
                "rule_name_ko.md",
            ],
            "zh_rule": [
                "WordData/rule_name_zh.txt",
                "WordData/chinese.txt",
                "WordData/rule_name_zh.txt",
                "WordData/chinese.md",
                "rule_name_zh.txt",
                "rule_name_zh.md",
                "rule name.txt",
            ],
            "ja_rule": [
                "WordData/rule_name_ja.txt",
                "WordData/japanese.txt",
                "WordData/rule_name_ja.txt",
                "WordData/japanese.md",
                "rule_name_ja.txt",
                "rule_name_ja.md",
            ],
            "pa_file": [
                "WordData/ChinesePhienAmWords.txt",
                "WordData/ChinesePhienAmWords.txt",
                "ChinesePhienAmWords.txt",
                "ChinesePhienAmWords.md",
            ],
            "ignore_file": [
                "WordData/ignore_words.txt",
                "WordData/ignore_words.txt",
                "ignore_words.txt",
                "ignore_words.md",
            ],
            "existing_file": [
                "WordData/Names.txt",
                "WordData/Names.txt",
                "Names.txt",
                "Names.md",
            ],
            "vietphrase_file": [
                "WordData/Vietphrase.txt",
                "WordData/VietPhrase.txt",
                "WordData/Vietphrase.md",
                "WordData/Vietphrase.txt",
                "Vietphrase.txt",
                "VietPhrase.txt",
                "Vietphrase.md",
                "VietPhrase.md",
            ],
        }

    def _find_default_file(self, key: str) -> str:
        base_dir = _get_worddata_root()
        for rel in self._default_worddata_candidates().get(key, []):
            cand = base_dir / rel
            if cand.exists() and cand.is_file():
                return str(cand.resolve()).replace("\\", "/")
        return ""

    def _load_settings_and_defaults(self) -> None:
        saved: dict[str, str] = {}
        if self._config_path.exists():
            try:
                saved = json.loads(self._config_path.read_text(encoding="utf-8"))
            except Exception:
                saved = {}

        def _pick_existing(saved_key: str) -> str:
            raw_val = saved.get(saved_key, "").strip().strip('"').strip("'")
            if raw_val:
                resolved = self._resolve_any_path(raw_val)
                if resolved:
                    rp = Path(resolved)
                    if rp.exists() and rp.is_file():
                        return str(rp.resolve()).replace("\\", "/")
            return self._find_default_file(saved_key)

        self.ko_rule_var.set(_pick_existing("ko_rule"))
        self.zh_rule_var.set(_pick_existing("zh_rule"))
        self.ja_rule_var.set(_pick_existing("ja_rule"))
        self.pa_file_var.set(_pick_existing("pa_file"))
        self.ignore_file_var.set(_pick_existing("ignore_file"))
        self.existing_names_var.set(_pick_existing("existing_file"))
        self.vietphrase_var.set(_pick_existing("vietphrase_file"))
        default_workers = str(self._default_cpu_workers())
        saved_w = str(saved.get("cpu_workers", "")).strip()
        if saved_w.isdigit() and int(saved_w) >= 1:
            self.workers_var.set(saved_w)
        else:
            self.workers_var.set(default_workers)
        saved_fs = str(saved.get("md_font_size", "")).strip()
        if saved_fs.isdigit() and 9 <= int(saved_fs) <= 24:
            self._md_font_size = int(saved_fs)

        saved_delay = str(saved.get("trans_delay", "")).strip()
        if saved_delay:
            try:
                if float(saved_delay) >= 0:
                    self.trans_delay_var.set(saved_delay)
            except ValueError:
                pass

        saved_bs = str(saved.get("trans_batch_size", "")).strip()
        if saved_bs.isdigit() and 1 <= int(saved_bs) <= 100:
            self.trans_batch_var.set(saved_bs)

        saved_extra_names = saved.get("extra_names_file", "").strip().strip('"').strip("'")
        if saved_extra_names:
            resolved_en = self._resolve_any_path(saved_extra_names)
            if resolved_en and Path(resolved_en).exists():
                self.extra_names_var.set(str(Path(resolved_en).resolve()).replace("\\", "/"))
                self._refresh_extra_names_btn()

        self._save_settings()

    def _save_settings(self) -> None:
        data = {
            "ko_rule": self.ko_rule_var.get().strip(),
            "zh_rule": self.zh_rule_var.get().strip(),
            "ja_rule": self.ja_rule_var.get().strip(),
            "pa_file": self.pa_file_var.get().strip(),
            "ignore_file": self.ignore_file_var.get().strip(),
            "existing_file": self.existing_names_var.get().strip(),
            "vietphrase_file": self.vietphrase_var.get().strip(),
            "cpu_workers": self.workers_var.get().strip(),
            "md_font_size": str(self._md_font_size),
            "trans_delay": self.trans_delay_var.get().strip(),
            "trans_batch_size": self.trans_batch_var.get().strip(),
            "extra_names_file": self.extra_names_var.get().strip(),
        }
        try:
            self._config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.tabview = ctk.CTkTabview(self)
        self.tabview.grid(row=0, column=0, padx=12, pady=(6, 10), sticky="nsew")

        self.tab_extract = self.tabview.add("Trích xuất Name")
        self.tab_settings = self.tabview.add("Cài đặt")

        self._build_extract_tab()
        self._build_settings_tab()

    def _build_extract_tab(self) -> None:
        t = self.tab_extract
        t.grid_columnconfigure(0, weight=1)
        # Hàng 4 (log_box) giãn nở lấp đầy toàn bộ khoảng trống còn lại, không để hở khoảng trắng ở giữa
        t.grid_rowconfigure(4, weight=1)

        # 1. Khung nguồn & xuất file
        io_frame = ctk.CTkFrame(t)
        io_frame.grid(row=0, column=0, padx=6, pady=(6, 4), sticky="ew")
        io_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(io_frame, text="Truyện / Thư mục:").grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")
        self.input_var = ctk.StringVar()
        ctk.CTkEntry(
            io_frame,
            textvariable=self.input_var,
            placeholder_text="Chọn file truyện (.txt, .epub, .html, .md) hoặc chọn cả thư mục",
        ).grid(row=0, column=1, padx=6, pady=(8, 4), sticky="ew")

        src_btns = ctk.CTkFrame(io_frame, fg_color="transparent")
        src_btns.grid(row=0, column=2, padx=10, pady=(8, 4))
        ctk.CTkButton(src_btns, text="Chọn file...", width=74, command=self._browse_input_file).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(src_btns, text="Chọn thư mục", width=92, command=self._browse_input_dir).pack(side="left")

        # Hàng checkbox: Quét cả thư mục con + Tất cả các file là tập con trong cùng 1 bộ nằm cạnh nhau
        sub_row = ctk.CTkFrame(io_frame, fg_color="transparent")
        sub_row.grid(row=1, column=1, columnspan=2, padx=6, pady=(0, 4), sticky="w")
        self.chk_subfolders = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            sub_row,
            text="Quét cả thư mục con (khi chọn thư mục)",
            variable=self.chk_subfolders,
        ).pack(side="left", padx=(0, 18))

        self.chk_same_corpus = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            sub_row,
            text="Tất cả các file là tập con trong cùng 1 bộ (tính tổng số lần khớp)",
            variable=self.chk_same_corpus,
        ).pack(side="left")

        ctk.CTkLabel(io_frame, text="Xuất file:").grid(row=2, column=0, padx=10, pady=(0, 8), sticky="w")
        self.out_txt_var = ctk.StringVar()
        ctk.CTkEntry(
            io_frame,
            textvariable=self.out_txt_var,
            placeholder_text="Tự động lưu cạnh file/thư mục nguồn (kèm bản .md chi tiết)",
        ).grid(row=2, column=1, padx=6, pady=(0, 8), sticky="ew")
        ctk.CTkButton(io_frame, text="Lưu tại...", width=170, command=self._browse_output).grid(
            row=2, column=2, padx=10, pady=(0, 8)
        )

        # 2. Khung tham số chia 2 cột Trái / Phải tách biệt rõ ràng từng nhóm tính năng
        opt_container = ctk.CTkFrame(t, fg_color="transparent")
        opt_container.grid(row=1, column=0, padx=6, pady=4, sticky="ew")
        opt_container.grid_columnconfigure(0, weight=1, uniform="opt_cols")
        opt_container.grid_columnconfigure(1, weight=1, uniform="opt_cols")

        # --- CỘT TRÁI: NHÓM QUÉT & LỌC QUY TẮC ---
        left_panel = ctk.CTkFrame(opt_container)
        left_panel.grid(row=0, column=0, padx=(0, 5), pady=0, sticky="nsew")
        left_panel.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            left_panel,
            text="1. THÔNG SỐ QUÉT & LỌC TỪ",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, columnspan=2, padx=10, pady=(8, 4), sticky="w")

        l_row1 = ctk.CTkFrame(left_panel, fg_color="transparent")
        l_row1.grid(row=1, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        ctk.CTkLabel(l_row1, text="Độ dài cụm:").pack(side="left")
        self.min_len_var = ctk.StringVar(value="2")
        ctk.CTkEntry(l_row1, textvariable=self.min_len_var, width=42).pack(side="left", padx=(5, 5))
        ctk.CTkLabel(l_row1, text="đến:").pack(side="left")
        self.max_len_var = ctk.StringVar(value="5")
        ctk.CTkEntry(l_row1, textvariable=self.max_len_var, width=42).pack(side="left", padx=(5, 14))

        ctk.CTkLabel(l_row1, text="Ngôn ngữ:").pack(side="left")
        self.lang_var = ctk.StringVar(value="Tự động nhận diện")
        ctk.CTkOptionMenu(
            l_row1,
            variable=self.lang_var,
            values=["Tự động nhận diện", "Tiếng Trung", "Tiếng Nhật", "Tiếng Hàn"],
            width=148,
            command=self._on_lang_changed,
        ).pack(side="left", padx=(6, 0))

        l_row2 = ctk.CTkFrame(left_panel, fg_color="transparent")
        l_row2.grid(row=2, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        ctk.CTkLabel(l_row2, text="Số lần quy tắc:").pack(side="left")
        self.min_count_var = ctk.StringVar(value="2")
        ctk.CTkEntry(l_row2, textvariable=self.min_count_var, width=46).pack(side="left", padx=(5, 14))

        ctk.CTkLabel(l_row2, text="Số lần từ bất quy tắc:").pack(side="left")
        self.min_irregular_var = ctk.StringVar(value="5")
        ctk.CTkEntry(l_row2, textvariable=self.min_irregular_var, width=46).pack(side="left", padx=(5, 0))

        l_row3 = ctk.CTkFrame(left_panel, fg_color="transparent")
        l_row3.grid(row=3, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        self.chk_single_char = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            l_row3,
            text="Gồm hậu tố 1 chữ (<ne>上, <ne>兄...)",
            variable=self.chk_single_char,
        ).pack(side="left")

        l_row4 = ctk.CTkFrame(left_panel, fg_color="transparent")
        l_row4.grid(row=4, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        self.chk_use_nlp = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            l_row4,
            text="Tách từ spaCy / GiNZA",
            variable=self.chk_use_nlp,
        ).pack(side="left", padx=(0, 14))

        self.chk_irregular = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            l_row4,
            text="Lấy thêm từ lặp bất quy tắc",
            variable=self.chk_irregular,
        ).pack(side="left")

        l_row5 = ctk.CTkFrame(left_panel, fg_color="transparent")
        l_row5.grid(row=5, column=0, columnspan=2, padx=10, pady=(2, 9), sticky="ew")
        l_row5.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(l_row5, text="Bỏ qua thêm:").grid(row=0, column=0, sticky="w")
        self.stop_chars_var = ctk.StringVar()
        ctk.CTkEntry(
            l_row5,
            textvariable=self.stop_chars_var,
            placeholder_text="VD: 這個=Giá cá, 那个, 各位",
        ).grid(row=0, column=1, padx=(6, 6), sticky="ew")

        self.extra_names_var = ctk.StringVar()
        self.extra_names_btn = ctk.CTkButton(
            l_row5,
            text="Name phụ...",
            width=105,
            fg_color="#0369a1",
            hover_color="#075985",
            command=self._browse_extra_names_file,
        )
        self.extra_names_btn.grid(row=0, column=2, padx=(0, 3))

        self.clear_extra_names_btn = ctk.CTkButton(
            l_row5,
            text="×",
            width=26,
            fg_color="gray40",
            hover_color="gray30",
            command=self._clear_extra_names_file,
        )
        self.clear_extra_names_btn.grid(row=0, column=3)
        self.clear_extra_names_btn.grid_remove()

        # --- CỘT PHẢI: NHÓM DỊCH THUẬT & HIỆU NĂNG CPU ---
        right_panel = ctk.CTkFrame(opt_container)
        right_panel.grid(row=0, column=1, padx=(5, 0), pady=0, sticky="nsew")
        right_panel.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            right_panel,
            text="2. DỊCH TÊN & HIỆU NĂNG CPU",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, columnspan=2, padx=10, pady=(8, 4), sticky="w")

        r_row1 = ctk.CTkFrame(right_panel, fg_color="transparent")
        r_row1.grid(row=1, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        self.chk_translate = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            r_row1,
            text="Dịch qua:",
            variable=self.chk_translate,
        ).pack(side="left", padx=(0, 8))

        self.trans_mode_var = ctk.StringVar(value="dichngay.com (Việt)")
        self.trans_menu = ctk.CTkOptionMenu(
            r_row1,
            variable=self.trans_mode_var,
            values=[
                "dichngay.com (Việt)",
                "dichngay.com (Hán Việt)",
                "Google Translate",
                "Chỉ lấy Phiên âm (Trung)",
            ],
            width=210,
        )
        self.trans_menu.pack(side="left")

        r_row2 = ctk.CTkFrame(right_panel, fg_color="transparent")
        r_row2.grid(row=2, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="ew")

        ctk.CTkLabel(r_row2, text="Dãn cách dịch (giây):").pack(side="left")
        self.trans_delay_var = ctk.StringVar(value="2.5")
        delay_ent = ctk.CTkEntry(r_row2, textvariable=self.trans_delay_var, width=52)
        delay_ent.pack(side="left", padx=(6, 14))
        delay_ent.bind("<FocusOut>", lambda _e: self._save_settings())

        ctk.CTkLabel(r_row2, text="Số cụm / lượt:").pack(side="left")
        self.trans_batch_var = ctk.StringVar(value="25")
        batch_ent = ctk.CTkEntry(r_row2, textvariable=self.trans_batch_var, width=48)
        batch_ent.pack(side="left", padx=(6, 0))
        batch_ent.bind("<FocusOut>", lambda _e: self._save_settings())

        ctk.CTkLabel(
            right_panel,
            text="Chống lỗi 503: Tăng dãn cách lên 2.5 - 4.0s hoặc tăng Số cụm/lượt lên 25 - 35.",
            text_color="gray",
            anchor="w",
        ).grid(row=3, column=0, columnspan=2, padx=10, pady=(0, 6), sticky="ew")

        r_row4 = ctk.CTkFrame(right_panel, fg_color="transparent")
        r_row4.grid(row=4, column=0, columnspan=2, padx=10, pady=(2, 9), sticky="ew")

        max_cpu = os.cpu_count() or 4
        ctk.CTkLabel(r_row4, text=f"Số luồng CPU (tối đa {max_cpu}):").pack(side="left")
        self.workers_var = ctk.StringVar(value=str(self._default_cpu_workers()))
        worker_choices = [
            str(v)
            for v in sorted({1, 2, 4, 6, 8, 10, 12, 16, max_cpu} if max_cpu >= 4 else {1, max_cpu})
            if v <= max_cpu
        ]
        self.workers_combo = ctk.CTkComboBox(
            r_row4,
            variable=self.workers_var,
            values=worker_choices,
            width=72,
        )
        self.workers_combo.pack(side="left", padx=(8, 0))

        # 3. Nút điều khiển
        btn_frame = ctk.CTkFrame(t, fg_color="transparent")
        btn_frame.grid(row=2, column=0, padx=6, pady=4, sticky="ew")
        btn_frame.grid_columnconfigure(0, weight=1)

        self.run_btn = ctk.CTkButton(btn_frame, text="Quét & Xuất Name", height=38, command=self._start_job)
        self.run_btn.grid(row=0, column=0, padx=(0, 6), sticky="ew")

        self.open_txt_btn = ctk.CTkButton(
            btn_frame,
            text="Mở Names.txt",
            height=38,
            width=125,
            state="disabled",
            command=lambda: self._open_file(self._last_txt),
        )
        self.open_txt_btn.grid(row=0, column=1, padx=(0, 6))

        self.open_md_btn = ctk.CTkButton(
            btn_frame,
            text="Xem & Sửa .md",
            height=38,
            width=130,
            command=self._open_md_editor,
        )
        self.open_md_btn.grid(row=0, column=2, padx=(0, 6))

        self.open_dir_btn = ctk.CTkButton(
            btn_frame,
            text="Mở thư mục",
            height=38,
            width=120,
            state="disabled",
            command=self._open_output_dir,
        )
        self.open_dir_btn.grid(row=0, column=3)

        # 4. Thanh tiến trình & Nhật ký
        self.progress = ctk.CTkProgressBar(t, mode="indeterminate")
        self.progress.grid(row=3, column=0, padx=6, pady=(2, 4), sticky="ew")
        self.progress.grid_remove()

        self.log_box = ctk.CTkTextbox(t, state="disabled", wrap="word")
        self.log_box.grid(row=4, column=0, padx=6, pady=(2, 6), sticky="nsew")

    def _build_settings_tab(self) -> None:
        s = self.tab_settings
        s.grid_columnconfigure(0, weight=1)
        s.grid_rowconfigure(1, weight=1)

        cfg_frame = ctk.CTkFrame(s)
        cfg_frame.grid(row=0, column=0, padx=6, pady=(6, 6), sticky="ew")
        cfg_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            cfg_frame,
            text="CẤU HÌNH FILE QUY TẮC & TỪ ĐIỂN (*.MD)",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, padx=12, pady=(10, 6), sticky="w")

        def _bind_auto_save(entry_widget: ctk.CTkEntry) -> None:
            entry_widget.bind("<FocusOut>", lambda _e: self._save_settings())
            entry_widget.bind("<Return>", lambda _e: self._save_settings())

        def _add_setting_row(
            row_idx: int,
            label_text: str,
            var: ctk.StringVar,
            placeholder: str,
            browse_title: str,
            fallback_key: str,
            default_rel_md: str,
            pad_y=(5, 5),
        ) -> None:
            ctk.CTkLabel(cfg_frame, text=label_text).grid(row=row_idx, column=0, padx=12, pady=pad_y, sticky="w")
            ent = ctk.CTkEntry(cfg_frame, textvariable=var, placeholder_text=placeholder)
            ent.grid(row=row_idx, column=1, padx=6, pady=pad_y, sticky="ew")
            _bind_auto_save(ent)

            btn_box = ctk.CTkFrame(cfg_frame, fg_color="transparent")
            btn_box.grid(row=row_idx, column=2, padx=12, pady=pad_y)
            ctk.CTkButton(
                btn_box,
                text="Chọn...",
                width=74,
                command=lambda: self._browse_setting_file(
                    var,
                    browse_title,
                    filetypes=[("Text / Markdown", "*.txt *.md"), ("Tất cả file", "*.*")],
                ),
            ).pack(side="left", padx=(0, 5))
            ctk.CTkButton(
                btn_box,
                text="Edit",
                width=66,
                fg_color="#374151",
                hover_color="#1f2937",
                command=lambda: self._edit_setting_file(var, fallback_key, default_rel_md),
            ).pack(side="left")

        self.ko_rule_var = ctk.StringVar()
        _add_setting_row(
            1,
            "File quy tắc tiếng Hàn:",
            self.ko_rule_var,
            "Mặc định: WordData/rule_name_ko.txt",
            "Chọn file quy tắc tiếng Hàn",
            "ko_rule",
            "WordData/rule_name_ko.txt",
        )

        self.zh_rule_var = ctk.StringVar()
        _add_setting_row(
            2,
            "File quy tắc tiếng Trung:",
            self.zh_rule_var,
            "Mặc định: WordData/rule_name_zh.txt",
            "Chọn file quy tắc tiếng Trung",
            "zh_rule",
            "WordData/rule_name_zh.txt",
        )

        self.ja_rule_var = ctk.StringVar()
        _add_setting_row(
            3,
            "File quy tắc tiếng Nhật:",
            self.ja_rule_var,
            "Mặc định: WordData/rule_name_ja.txt",
            "Chọn file quy tắc tiếng Nhật",
            "ja_rule",
            "WordData/rule_name_ja.txt",
        )

        self.pa_file_var = ctk.StringVar()
        _add_setting_row(
            4,
            "File phiên âm:",
            self.pa_file_var,
            "Mặc định: WordData/ChinesePhienAmWords.txt",
            "Chọn file từ điển phiên âm",
            "pa_file",
            "WordData/ChinesePhienAmWords.txt",
        )

        self.ignore_file_var = ctk.StringVar()
        _add_setting_row(
            5,
            "File từ bỏ qua:",
            self.ignore_file_var,
            "Mặc định: WordData/ignore_words.txt",
            "Chọn file từ bỏ qua quy tắc",
            "ignore_file",
            "WordData/ignore_words.txt",
        )

        self.existing_names_var = ctk.StringVar()
        _add_setting_row(
            6,
            "File tên đã có:",
            self.existing_names_var,
            "Mặc định: WordData/Names.txt",
            "Chọn file danh sách tên đã có",
            "existing_file",
            "WordData/Names.txt",
        )

        self.vietphrase_var = ctk.StringVar()
        _add_setting_row(
            7,
            "File VietPhrase:",
            self.vietphrase_var,
            "Mặc định: WordData/Vietphrase.txt",
            "Chọn file từ điển VietPhrase",
            "vietphrase_file",
            "WordData/Vietphrase.txt",
            pad_y=(5, 10),
        )

        ctk.CTkLabel(
            s,
            text="Lưu ý: Các tệp cấu hình mặc định dùng *.txt (và hỗ trợ *.md). Bấm 'Edit' bên cạnh từng dòng để mở sửa trực tiếp.",
            text_color="gray",
            anchor="w",
        ).grid(row=1, column=0, padx=10, pady=(2, 0), sticky="nw")

        bottom_settings = ctk.CTkFrame(s, fg_color="transparent")
        bottom_settings.grid(row=2, column=0, padx=6, pady=(6, 6), sticky="ew")
        bottom_settings.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(
            bottom_settings,
            text="Cấu hình mặc định",
            width=190,
            height=36,
            fg_color="#1f6aa5",
            hover_color="#144870",
            command=self._reset_worddata_defaults,
        ).grid(row=0, column=1, sticky="e")

    def _on_lang_changed(self, selected_lang: str) -> None:
        if selected_lang in ("Tiếng Nhật", "Tiếng Hàn"):
            self.trans_menu.configure(
                values=["dichngay.com (Việt)", "Google Translate"]
            )
            if self.trans_mode_var.get() not in ("dichngay.com (Việt)", "Google Translate"):
                self.trans_mode_var.set("Google Translate")
        else:
            self.trans_menu.configure(
                values=[
                    "dichngay.com (Việt)",
                    "dichngay.com (Hán Việt)",
                    "Google Translate",
                    "Chỉ lấy Phiên âm (Trung)",
                ]
            )

    def _browse_setting_file(
        self,
        target_var: ctk.StringVar,
        title: str,
        filetypes: list[tuple[str, str]] | None = None,
    ) -> None:
        path = filedialog.askopenfilename(
            title=title,
            filetypes=filetypes or [("Text file", "*.txt"), ("Tất cả file", "*.*")],
        )
        if path:
            target_var.set(path)
            self._save_settings()

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"

        def _append() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            line_count = int(self.log_box.index("end-1c").split(".")[0])
            if line_count > 350:
                self.log_box.delete("1.0", f"{line_count - 350}.0")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _append)

    def _suggest_output_for_input(self, src_path: Path) -> str:
        if src_path.is_dir():
            return str(src_path / f"{src_path.name}_Names.txt")
        return str(src_path.with_name(f"{src_path.stem}_Names.txt"))

    def _browse_input_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Chọn file truyện",
            filetypes=[
                ("Tài liệu hỗ trợ", "*.txt *.epub *.html *.htm *.md"),
                ("Tất cả file", "*.*"),
            ],
        )
        if path:
            self.input_var.set(path)
            suggested = self._suggest_output_for_input(Path(path))
            cur = self.out_txt_var.get().strip()
            if not cur or cur == self._auto_out_txt or cur.endswith("_Names.txt"):
                self.out_txt_var.set(suggested)
                self._auto_out_txt = suggested

    def _browse_input_dir(self) -> None:
        folder = filedialog.askdirectory(title="Chọn thư mục chứa file truyện")
        if folder:
            self.input_var.set(folder)
            suggested = self._suggest_output_for_input(Path(folder))
            cur = self.out_txt_var.get().strip()
            if not cur or cur == self._auto_out_txt or cur.endswith("_Names.txt"):
                self.out_txt_var.set(suggested)
                self._auto_out_txt = suggested

    def _refresh_extra_names_btn(self) -> None:
        raw_p = self.extra_names_var.get().strip()
        if raw_p and Path(raw_p).exists():
            fname = Path(raw_p).name
            short_lbl = fname if len(fname) <= 14 else (fname[:11] + "...")
            self.extra_names_btn.configure(text=short_lbl, fg_color="#15803d", hover_color="#166534")
            self.clear_extra_names_btn.grid()
        else:
            self.extra_names_btn.configure(text="Name phụ...", fg_color="#0369a1", hover_color="#075985")
            self.clear_extra_names_btn.grid_remove()

    def _browse_extra_names_file(self) -> None:
        init_dir = None
        cur = self.extra_names_var.get().strip()
        if cur and Path(cur).parent.exists():
            init_dir = str(Path(cur).parent)
        elif self.input_var.get().strip():
            inp = Path(self.input_var.get().strip())
            init_dir = str(inp if inp.is_dir() else inp.parent)

        path = filedialog.askopenfilename(
            title="Chọn file Name phụ đã có (bỏ qua khi quét)",
            initialdir=init_dir,
            filetypes=[("Names / Từ điển", "*.txt *.md"), ("Tất cả file", "*.*")],
        )
        if path:
            norm = str(Path(path).resolve()).replace("\\", "/")
            self.extra_names_var.set(norm)
            self._refresh_extra_names_btn()
            self._save_settings()
            self._log(f"Đã chọn file Name phụ: {Path(norm).name}")

    def _clear_extra_names_file(self) -> None:
        self.extra_names_var.set("")
        self._refresh_extra_names_btn()
        self._save_settings()
        self._log("Đã bỏ chọn file Name phụ.")

    def _open_in_app_dict_editor(self, target_path: Path, title_label: str) -> None:
        def _on_font_changed(new_fs: int) -> None:
            self._md_font_size = new_fs
            self._save_settings()

        def _on_saved(saved_p: Path, count: int) -> None:
            self._log(f"Đã lưu trực tiếp trên app ({count:,} mục): {saved_p.name}")

        DictFileEditorWindow(
            self,
            file_path=target_path,
            title_label=title_label,
            initial_font_size=self._md_font_size,
            on_font_size_changed_cb=_on_font_changed,
            on_saved_cb=_on_saved,
        )

    def _edit_setting_file(self, var: ctk.StringVar, fallback_key: str, default_rel_md: str) -> None:
        resolved = self._resolve_setting_var(var, fallback_key)
        if resolved and Path(resolved).exists():
            p = Path(resolved)
        else:
            p = _get_worddata_root() / default_rel_md
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists():
                p.write_text("", encoding="utf-8")
        var.set(str(p.resolve()).replace("\\", "/"))
        self._save_settings()

        title_map = {
            "ko_rule": "Sửa quy tắc tiếng Hàn",
            "zh_rule": "Sửa quy tắc tiếng Trung",
            "ja_rule": "Sửa quy tắc tiếng Nhật",
            "pa_file": "Sửa từ điển phiên âm",
            "ignore_file": "Sửa danh sách từ bỏ qua",
            "existing_file": "Sửa danh sách tên đã có",
            "vietphrase_file": "Sửa từ điển VietPhrase",
        }
        self._open_in_app_dict_editor(p, title_map.get(fallback_key, "Chỉnh sửa tệp cấu hình"))

    def _reset_worddata_defaults(self) -> None:
        """Đặt lại nhanh toàn bộ 7 đường dẫn file quy tắc & từ điển về mặc định gốc trong WordData (*.txt)."""
        base_dir = _get_worddata_root()
        mapping_vars = {
            "ko_rule": (self.ko_rule_var, "WordData/rule_name_ko.txt"),
            "zh_rule": (self.zh_rule_var, "WordData/rule_name_zh.txt"),
            "ja_rule": (self.ja_rule_var, "WordData/rule_name_ja.txt"),
            "pa_file": (self.pa_file_var, "WordData/ChinesePhienAmWords.txt"),
            "ignore_file": (self.ignore_file_var, "WordData/ignore_words.txt"),
            "existing_file": (self.existing_names_var, "WordData/Names.txt"),
            "vietphrase_file": (self.vietphrase_var, "WordData/Vietphrase.txt"),
        }
        restored_count = 0
        missing_items: list[str] = []

        for key, (var, fallback_rel) in mapping_vars.items():
            found = self._find_default_file(key)
            if found:
                var.set(found)
                restored_count += 1
            else:
                var.set(str((base_dir / fallback_rel).resolve()).replace("\\", "/"))
                missing_items.append(fallback_rel)

        self._save_settings()
        self._log(f"Đã nạp cấu hình mặc định WordData ({restored_count}/7 tệp).")
        if missing_items:
            missing_str = "\n- ".join(missing_items)
            messagebox.showwarning(
                "Đã đặt về đường dẫn mặc định",
                f"Đã đặt lại toàn bộ đường dẫn về WordData/, nhưng chưa tìm thấy các tệp sau:\n- {missing_str}",
            )
        else:
            messagebox.showinfo(
                "Cấu hình mặc định",
                "Đã nạp lại toàn bộ 7 tệp cấu hình mặc định trong thư mục WordData (*.txt).",
            )

    def _edit_ignore_file(self) -> None:
        self._edit_setting_file(self.ignore_file_var, "ignore_file", "WordData/ignore_words.txt")

    def _browse_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Lưu file Names.txt",
            defaultextension=".txt",
            filetypes=[("Names TXT", "*.txt")],
        )
        if path:
            self.out_txt_var.set(path)
            self._auto_out_txt = ""

    def _open_file(self, fpath: Path | None) -> None:
        if fpath and fpath.exists():
            if os.name == "nt":
                os.startfile(fpath)  # type: ignore[attr-defined]
            else:
                import subprocess

                subprocess.Popen(["xdg-open", str(fpath)])

    def _open_md_editor(self) -> None:
        md_target = self._last_md
        txt_target = self._last_txt
        if not md_target or not md_target.exists():
            cur_out = self.out_txt_var.get().strip()
            if cur_out:
                cand_md = Path(cur_out).with_suffix(".md")
                if cand_md.exists():
                    md_target = cand_md
                    txt_target = Path(cur_out)

        def _on_exported(saved_txt: Path, saved_md: Path | None) -> None:
            self._last_txt = saved_txt
            if saved_md:
                self._last_md = saved_md
            self.open_txt_btn.configure(state="normal")
            self.open_dir_btn.configure(state="normal")
            self._log(f"Đã cập nhật từ trình sửa .md -> {saved_txt}")

        def _on_font_changed(new_fs: int) -> None:
            self._md_font_size = new_fs
            self._save_settings()

        ex_path_str = self._resolve_setting_var(self.existing_names_var, "existing_file")
        vp_path_str = self._resolve_setting_var(self.vietphrase_var, "vietphrase_file")
        ig_path_str = self._resolve_setting_var(self.ignore_file_var, "ignore_file")
        ex_path_obj = Path(ex_path_str) if ex_path_str else None
        vp_path_obj = Path(vp_path_str) if vp_path_str else None
        ig_path_obj = Path(ig_path_str) if ig_path_str else None

        ko_r_str = self._resolve_setting_var(self.ko_rule_var, "ko_rule")
        zh_r_str = self._resolve_setting_var(self.zh_rule_var, "zh_rule")
        ja_r_str = self._resolve_setting_var(self.ja_rule_var, "ja_rule")
        rule_files_map: dict[str, Path | None] = {
            "ko": Path(ko_r_str) if ko_r_str else None,
            "zh": Path(zh_r_str) if zh_r_str else None,
            "ja": Path(ja_r_str) if ja_r_str else None,
        }
        lang_map_gui = {"Tiếng Trung": "zh", "Tiếng Nhật": "ja", "Tiếng Hàn": "ko"}
        def_lang = lang_map_gui.get(self.lang_var.get(), "zh")

        def _on_dict_updated(kind: str, dict_path: Path, added: int, updated: int) -> None:
            norm = str(dict_path.resolve()).replace("\\", "/")
            if kind == "existing":
                self.existing_names_var.set(norm)
            elif kind == "vietphrase":
                self.vietphrase_var.set(norm)
            elif kind == "ignore":
                self.ignore_file_var.set(norm)
            elif kind == "rule_zh":
                self.zh_rule_var.set(norm)
            elif kind == "rule_ja":
                self.ja_rule_var.set(norm)
            elif kind == "rule_ko":
                self.ko_rule_var.set(norm)
            self._save_settings()
            self._log(f"Đã cập nhật {dict_path.name}: +{added} mới, {updated} cập nhật.")

        win = MarkdownEditorWindow(
            self,
            md_path=md_target,
            txt_path=txt_target,
            existing_names_path=ex_path_obj,
            vietphrase_path=vp_path_obj,
            ignore_words_path=ig_path_obj,
            rule_files_map=rule_files_map,
            default_lang=def_lang,
            on_exported_cb=_on_exported,
            on_dict_updated_cb=_on_dict_updated,
            initial_font_size=self._md_font_size,
            on_font_size_changed_cb=_on_font_changed,
        )
        if not md_target or not md_target.exists():
            win._browse_md()

    def _open_output_dir(self) -> None:
        target_dir: Path | None = None
        if self._last_txt and self._last_txt.exists():
            target_dir = self._last_txt.parent
        elif self.out_txt_var.get().strip():
            target_dir = Path(self.out_txt_var.get().strip()).parent
        if target_dir and target_dir.exists():
            self._open_file(target_dir)

    def _resolve_any_path(self, raw_path: str, fallback_key: str | None = None) -> str:
        cleaned = raw_path.strip().strip('"').strip("'")
        if cleaned:
            p = Path(cleaned)
            if p.exists() and p.is_file():
                return str(p.resolve())
            base_dir = Path(__file__).resolve().parent
            p_app = base_dir / cleaned
            if p_app.exists() and p_app.is_file():
                return str(p_app.resolve())
        if fallback_key:
            fb = self._find_default_file(fallback_key)
            if fb:
                return fb
        return cleaned

    def _resolve_setting_var(self, var: ctk.StringVar, fallback_key: str) -> str:
        resolved = self._resolve_any_path(var.get(), fallback_key=fallback_key)
        if resolved and resolved.replace("\\", "/") != var.get().strip():
            var.set(resolved.replace("\\", "/"))
            self._save_settings()
        return resolved

    def _get_rule_for_lang(self, lang_code: str) -> str:
        if lang_code == "ko":
            return self._resolve_setting_var(self.ko_rule_var, "ko_rule")
        if lang_code == "ja":
            return self._resolve_setting_var(self.ja_rule_var, "ja_rule")
        return self._resolve_setting_var(self.zh_rule_var, "zh_rule")

    def _start_job(self) -> None:
        if self._is_running:
            return
        in_path = self.input_var.get().strip()
        if not in_path:
            messagebox.showwarning("Thiếu nguồn", "Vui lòng chọn file truyện hoặc thư mục trước.")
            return

        lang_label = self.lang_var.get()
        lang_code_map = {
            "Tự động nhận diện": "auto",
            "Tiếng Trung": "zh",
            "Tiếng Nhật": "ja",
            "Tiếng Hàn": "ko",
        }
        lang_code = lang_code_map.get(lang_label, "auto")

        if lang_code != "auto":
            rule_path = self._get_rule_for_lang(lang_code)
            if not rule_path:
                messagebox.showwarning(
                    "Thiếu file quy tắc",
                    f"Vui lòng vào tab 'Cài đặt' để chọn file quy tắc cho {lang_label}.",
                )
                self.tabview.set("Cài đặt")
                return

        try:
            min_len = int(self.min_len_var.get().strip() or "2")
            max_len = int(self.max_len_var.get().strip() or "5")
            min_count = int(self.min_count_var.get().strip() or "2")
            min_irregular = int(self.min_irregular_var.get().strip() or "5")
            cpu_workers = int(self.workers_var.get().strip() or str(self._default_cpu_workers()))
            trans_delay = float(self.trans_delay_var.get().strip() or "2.5")
            trans_batch = int(self.trans_batch_var.get().strip() or "25")
            if (
                min_len < 1
                or max_len < min_len
                or min_count < 1
                or min_irregular < 1
                or cpu_workers < 1
                or trans_delay < 0
                or trans_batch < 1
            ):
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "Lỗi thông số",
                "Kiểm tra lại thông số: độ dài >= 1, số lần >= 1, số luồng >= 1, dãn cách dịch >= 0 giây và số cụm/lượt >= 1.",
            )
            return

        self._save_settings()
        src_obj = Path(in_path)
        out_txt = self.out_txt_var.get().strip() or self._suggest_output_for_input(src_obj)
        self.out_txt_var.set(out_txt)
        out_md = str(Path(out_txt).with_suffix(".md"))

        self._is_running = True
        self.run_btn.configure(state="disabled")
        self.open_txt_btn.configure(state="disabled")
        self.open_dir_btn.configure(state="disabled")
        self.progress.grid()
        self.progress.start()

        threading.Thread(
            target=self._worker,
            args=(
                in_path,
                out_txt,
                out_md,
                min_len,
                max_len,
                min_count,
                min_irregular,
                self.chk_subfolders.get(),
                self.chk_same_corpus.get(),
                self.chk_single_char.get(),
                self.chk_use_nlp.get(),
                self.chk_irregular.get(),
                cpu_workers,
                self.chk_translate.get(),
                self.trans_mode_var.get(),
                trans_delay,
                trans_batch,
                self._resolve_setting_var(self.pa_file_var, "pa_file"),
                self._resolve_setting_var(self.ignore_file_var, "ignore_file"),
                self._resolve_setting_var(self.existing_names_var, "existing_file"),
                self._resolve_setting_var(self.vietphrase_var, "vietphrase_file"),
                self.extra_names_var.get().strip(),
                lang_code,
                self.stop_chars_var.get().strip(),
            ),
            daemon=True,
        ).start()

    def _worker(
        self,
        in_path: str,
        out_txt: str,
        out_md: str,
        min_len: int,
        max_len: int,
        min_count: int,
        min_irregular: int,
        include_subfolders: bool,
        same_corpus: bool,
        include_single: bool,
        use_nlp_seg: bool,
        include_irregular: bool,
        cpu_workers: int,
        do_translate: bool,
        trans_mode: str,
        trans_delay: float,
        trans_batch: int,
        pa_file: str,
        ignore_file: str,
        existing_input: str,
        vietphrase_input: str,
        extra_names_input: str,
        lang_code: str,
        extra_stops: str,
    ) -> None:
        try:
            files = collect_input_files(in_path, include_subfolders=include_subfolders)
            if not files:
                raise RuntimeError("Không tìm thấy file truyện hợp lệ (.txt, .epub, .html, .md) trong nguồn.")
            self._log(f"1/4 Tìm thấy {len(files):,} file cần xử lý.")

            ignore_list = parse_ignore_words(ignore_file, extra_stops)
            if ignore_list:
                self._log(f"-> Đã nạp {len(ignore_list):,} cụm từ bỏ qua quy tắc.")
            existing_set = parse_existing_names(
                existing_input if existing_input and Path(existing_input).exists() else None,
                "" if (existing_input and Path(existing_input).exists()) else existing_input,
            )
            vp_set = parse_existing_names(
                vietphrase_input if vietphrase_input and Path(vietphrase_input).exists() else None,
                "" if (vietphrase_input and Path(vietphrase_input).exists()) else vietphrase_input,
            )
            extra_names_set = parse_existing_names(
                extra_names_input if extra_names_input and Path(extra_names_input).exists() else None,
                "" if (extra_names_input and Path(extra_names_input).exists()) else extra_names_input,
            )
            combined_skip_set = existing_set | vp_set | extra_names_set
            if combined_skip_set:
                extra_msg = f", Name phụ: {len(extra_names_set):,}" if extra_names_set else ""
                self._log(
                    f"-> Bỏ qua {len(combined_skip_set):,} mục đã có (Names: {len(existing_set):,}, VietPhrase: {len(vp_set):,}{extra_msg})."
                )

            rules_cache: dict[str, list] = {}
            used_rule_files: list[str] = []
            detected_langs: Counter[str] = Counter()

            def _rules_for(eff_l: str):
                if eff_l not in rules_cache:
                    rp = self._get_rule_for_lang(eff_l)
                    if not rp or not Path(rp).exists():
                        lang_names = {"zh": "Tiếng Trung", "ja": "Tiếng Nhật", "ko": "Tiếng Hàn"}
                        raise RuntimeError(
                            f"Không tìm thấy file quy tắc cho {lang_names.get(eff_l, eff_l)} ({rp or 'trống'}). Hãy kiểm tra tab 'Cài đặt'."
                        )
                    self._log(f"2/4 Nạp file quy tắc [{eff_l}]: {Path(rp).name}...")
                    rules_cache[eff_l] = parse_rule_file(rp, include_single_char_rules=include_single)
                    used_rule_files.append(Path(rp).name)
                    self._log(f"-> Đã nạp {len(rules_cache[eff_l]):,} quy tắc.")
                return rules_cache[eff_l]

            total_counts: Counter[str] = Counter()
            total_cats: dict[str, Counter[str]] = defaultdict(Counter)
            total_rules: dict[str, list[str]] = defaultdict(list)
            total_samples: dict[str, list[str]] = defaultdict(list)

            eff_workers = max(1, min(cpu_workers, len(files))) if len(files) > 1 else max(1, cpu_workers)
            self._log(
                f"3/4 Đang quét với {eff_workers} luồng CPU (độ dài {min_len}..{max_len}, ngưỡng >= {min_count} lần, tổng bộ: {'BẬT' if same_corpus else 'TỪNG FILE'})..."
            )

            def _merge_file_result(
                f_cnt: Counter[str],
                f_cat: dict[str, Counter[str]],
                f_rul: dict[str, list[str]],
                f_smp: dict[str, list[str]],
            ) -> None:
                for term, cnt in f_cnt.items():
                    r_list = f_rul[term]
                    is_irr = bool(r_list) and all(r == IRREGULAR_RULE_LABEL for r in r_list)
                    req_c = min_irregular if is_irr else min_count
                    if same_corpus:
                        total_counts[term] += cnt
                    else:
                        if cnt >= req_c:
                            total_counts[term] += cnt
                    total_cats[term].update(f_cat[term])
                    for r_pat in r_list:
                        if len(total_rules[term]) < 5 and r_pat not in total_rules[term]:
                            total_rules[term].append(r_pat)
                    for sp_txt in f_smp[term]:
                        if len(total_samples[term]) < 4 and sp_txt not in total_samples[term]:
                            total_samples[term].append(sp_txt)

            if len(files) == 1 or eff_workers <= 1:
                for idx_f, f_item in enumerate(files, 1):
                    f_text = extract_text(f_item)
                    eff_lang = detect_text_lang(f_text) if lang_code == "auto" else lang_code
                    detected_langs[eff_lang] += 1
                    f_rules = _rules_for(eff_lang)
                    self._log(f"  [{idx_f}/{len(files)}] Đang quét ({eff_lang}): {f_item.name}...")

                    f_cnt, f_cat, f_rul, f_smp = scan_single_file_raw(
                        f_text,
                        f_rules,
                        min_len=min_len,
                        max_len=max_len,
                        custom_stop_chars=extra_stops,
                        ignore_words=ignore_list,
                        existing_names=combined_skip_set,
                        lang=eff_lang,
                        use_nlp_segmentation=use_nlp_seg,
                        include_irregular_repeats=include_irregular,
                        min_irregular_hint=2 if same_corpus else min_irregular,
                        workers=eff_workers if len(files) == 1 else 1,
                        progress_cb=self._log if idx_f == 1 else None,
                    )
                    _merge_file_result(f_cnt, f_cat, f_rul, f_smp)
            else:
                # Bước 3a: Đọc & nhận diện ngôn ngữ song song qua ThreadPoolExecutor
                def _read_and_detect(fp: Path) -> tuple[Path, str, str]:
                    txt = extract_text(fp)
                    el = detect_text_lang(txt) if lang_code == "auto" else lang_code
                    return fp, txt, el

                extracted_items: list[tuple[Path, str, str]] = []
                with ThreadPoolExecutor(max_workers=eff_workers) as read_pool:
                    read_futs = [read_pool.submit(_read_and_detect, fp) for fp in files]
                    for fut in as_completed(read_futs):
                        fp, txt, el = fut.result()
                        detected_langs[el] += 1
                        extracted_items.append((fp, txt, el))

                # Nạp trước rule & model NLP trên luồng điều phối trước khi chạy đa luồng
                for el in detected_langs.keys():
                    _rules_for(el)
                    if use_nlp_seg:
                        from core.nlp_tokenizer import get_nlp_engine_status

                        ok_nlp, eng_info = get_nlp_engine_status(el)
                        if ok_nlp:
                            self._log(f"  [NLP Hướng B] Đã nạp sẵn {eng_info} ({el}) cho {eff_workers} luồng.")

                # Bước 3b: Quét song song toàn bộ file trên eff_workers luồng CPU
                def _scan_one_worker(item_tuple: tuple[Path, str, str]):
                    fp, txt, el = item_tuple
                    f_rules = rules_cache[el]
                    res = scan_single_file_raw(
                        txt,
                        f_rules,
                        min_len=min_len,
                        max_len=max_len,
                        custom_stop_chars=extra_stops,
                        ignore_words=ignore_list,
                        existing_names=combined_skip_set,
                        lang=el,
                        use_nlp_segmentation=use_nlp_seg,
                        include_irregular_repeats=include_irregular,
                        min_irregular_hint=2 if same_corpus else min_irregular,
                        workers=1,
                        progress_cb=None,
                    )
                    return fp.name, el, res

                completed_cnt = 0
                total_f = len(extracted_items)
                log_step = max(1, total_f // 20)
                with ThreadPoolExecutor(max_workers=eff_workers) as scan_pool:
                    scan_futs = [scan_pool.submit(_scan_one_worker, it) for it in extracted_items]
                    for fut in as_completed(scan_futs):
                        fname, el, (f_cnt, f_cat, f_rul, f_smp) = fut.result()
                        _merge_file_result(f_cnt, f_cat, f_rul, f_smp)
                        completed_cnt += 1
                        if completed_cnt == 1 or completed_cnt == total_f or completed_cnt % log_step == 0:
                            self._log(f"  [{completed_cnt}/{total_f}] Đã quét xong ({el}): {fname}")

            items = build_extracted_from_raw(
                total_counts,
                total_cats,
                total_rules,
                total_samples,
                min_count=min_count if same_corpus else 1,
                min_irregular_count=min_irregular if same_corpus else 1,
            )
            self._log(f"-> Tổng hợp được {len(items):,} Name đạt ngưỡng.")

            primary_lang = (
                detected_langs.most_common(1)[0][0]
                if detected_langs
                else ("zh" if lang_code == "auto" else lang_code)
            )

            if items:
                prov_map = {
                    "dichngay.com (Việt)": "dichngay_vi",
                    "dichngay.com (Hán Việt)": "dichngay_hv",
                    "Google Translate": "google",
                    "Chỉ lấy Phiên âm (Trung)": "phien_am_only",
                }
                prov_key = prov_map.get(trans_mode, "dichngay_vi") if do_translate else "phien_am_only"
                if prov_key == "phien_am_only" and primary_lang != "zh":
                    self._log(
                        f"-> Nguồn là [{primary_lang}], chế độ 'Chỉ lấy Phiên âm' chỉ áp dụng cho tiếng Trung nên giữ nguyên từ gốc."
                    )
                else:
                    self._log(f"-> Đang xử lý dịch [{primary_lang}] ({trans_mode})...")
                translate_names_google(
                    items,
                    batch_size=trans_batch,
                    delay_sec=trans_delay,
                    provider=prov_key,
                    phien_am_dict_path=pa_file or None,
                    source_lang=primary_lang,
                    progress_cb=self._log,
                )

            self._log("4/4 Đang xuất file kết quả...")
            rule_summary_label = ", ".join(dict.fromkeys(used_rule_files)) or "rule"
            saved_txt = export_names_txt(items, out_txt)
            saved_md = export_markdown(
                items,
                out_md,
                in_path,
                rule_summary_label,
                phien_am_dict_path=pa_file or None,
                source_lang=primary_lang,
            )
            self._last_txt = saved_txt
            self._last_md = saved_md

            self._log("HOÀN TẤT! Đã lưu:")
            self._log(f"  - File Names chuẩn VietPhrase: {saved_txt}")
            self._log(f"  - Bảng kiểm tra chi tiết:     {saved_md}")
            self.after(0, lambda: self.open_txt_btn.configure(state="normal"))
            self.after(0, lambda: self.open_md_btn.configure(state="normal"))
            self.after(0, lambda: self.open_dir_btn.configure(state="normal"))
        except Exception as exc:
            self._log(f"LỖI: {exc}")
            self.after(0, lambda: messagebox.showerror("Lỗi xử lý", str(exc)))
        finally:
            self._is_running = False
            self.after(0, self.progress.stop)
            self.after(0, self.progress.grid_remove)
            self.after(0, lambda: self.run_btn.configure(state="normal"))


def launch_gui() -> None:
    app = RuleNameApp()
    app.mainloop()
