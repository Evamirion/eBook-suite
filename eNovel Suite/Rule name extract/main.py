from __future__ import annotations

import os

# Giới hạn số luồng nội bộ của OpenMP/MKL/OpenBLAS/PyTorch về 1 để tránh nhân bội luồng & tràn RAM
for _env_k in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "BLIS_NUM_THREADS",
):
    os.environ.setdefault(_env_k, "1")

import argparse
import sys
from pathlib import Path

from core.extractor import extract_text
from core.rule_engine import (
    export_markdown,
    export_names_txt,
    extract_names_by_rules,
    parse_ignore_words,
    parse_rule_file,
    translate_names_google,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Trích xuất Name tiếng Trung theo quy tắc <ne>")
    parser.add_argument("-i", "--input", help="File truyện (.txt, .epub, .html, .md)")
    parser.add_argument("-r", "--rules", default="rule name.txt", help="File quy tắc rule name.txt")
    parser.add_argument("--ignore", default="ignore_words.txt", help="File cụm từ bỏ qua quy tắc")
    parser.add_argument("-o", "--output", help="File Names.txt đầu ra")
    parser.add_argument("--min-len", type=int, default=2, help="Độ dài tối thiểu cụm <ne> (mặc định: 2)")
    parser.add_argument("--max-len", type=int, default=5, help="Độ dài tối đa cụm <ne> (mặc định: 5)")
    parser.add_argument("--min-count", type=int, default=2, help="Số lần khớp tối thiểu (mặc định: 2)")
    parser.add_argument("--include-single", action="store_true", help="Bao gồm quy tắc hậu tố 1 chữ")
    parser.add_argument("--no-translate", action="store_true", help="Bỏ qua dịch gợi ý")

    args = parser.parse_args()
    if not args.input:
        from gui import launch_gui

        launch_gui()
        return

    rules = parse_rule_file(args.rules, include_single_char_rules=args.include_single)
    ignore_list = parse_ignore_words(args.ignore)
    text = extract_text(args.input)
    items = extract_names_by_rules(
        text,
        rules,
        min_len=args.min_len,
        max_len=args.max_len,
        min_count=args.min_count,
        ignore_words=ignore_list,
        progress_cb=print,
    )
    if not args.no_translate:
        translate_names_google(items, progress_cb=print)

    out_txt = args.output or str(Path(args.input).with_name(f"{Path(args.input).stem}_Names.txt"))
    out_md = str(Path(out_txt).with_suffix(".md"))
    export_names_txt(items, out_txt)
    export_markdown(items, out_md, args.input, args.rules)
    print(f"Hoàn tất! Đã lưu {len(items)} Name tại: {out_txt}")


if __name__ == "__main__":
    main()
