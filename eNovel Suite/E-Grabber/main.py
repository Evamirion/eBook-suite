"""
E-Grabber - Novel & Manga Downloader
Main entry point.
"""
import sys
import os
import traceback

# Ensure the app directory is in path
APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

# When started with pythonw.exe (no console window) stdout/stderr are None.
# Send all output and uncaught errors to data/egrabber.log instead.
if sys.stdout is None or sys.stderr is None:
    os.makedirs(os.path.join(APP_DIR, "data"), exist_ok=True)
    _log = open(os.path.join(APP_DIR, "data", "egrabber.log"), "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

from app.gui.main_window import MainWindow


def main():
    app = MainWindow(app_dir=APP_DIR)

    def report_callback_exception(exc, val, tb):
        traceback.print_exception(exc, val, tb)
        try:
            from tkinter import messagebox
            messagebox.showerror("Lỗi", f"{exc.__name__}: {val}\n\nChi tiết: data/egrabber.log")
        except Exception:
            pass

    app.report_callback_exception = report_callback_exception
    app.mainloop()


if __name__ == "__main__":
    main()
