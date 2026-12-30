"""Only launched when the user clicks the native directory button."""
import json
import os
import sys
import tkinter as tk
from tkinter import filedialog
from pathlib import Path

def choose():
    app = tk.Tk()
    try:
        app.withdraw()
        app.attributes("-topmost", True)
        app.update_idletasks()
        folder = Path.home() / "Documents"
        return filedialog.askdirectory(title="选择模型或历史结果所在的文件夹 · 只读",
                initialdir=str(folder if folder.is_dir() else Path.home()), parent=app, mustexist=True)
    finally:
        app.destroy()

if __name__ == "__main__":
    print(json.dumps(choose() or "", ensure_ascii=True))
