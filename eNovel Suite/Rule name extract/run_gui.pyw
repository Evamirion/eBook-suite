from __future__ import annotations

import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

try:
    from gui import launch_gui
    if __name__ == "__main__":
        launch_gui()
except Exception:
    import traceback
    err = traceback.format_exc()
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("Rule Name Extract - Lỗi khởi động", err)
    except Exception:
        pass
    sys.exit(1)
