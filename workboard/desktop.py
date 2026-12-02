"""Operations performed in the signed-in user's desktop session."""

import os
import subprocess
import sys
import threading
from pathlib import Path


class DesktopError(Exception):
    pass


def open_native(path: Path) -> None:
    if not path.exists():
        raise DesktopError(f"该位置已不可用，请刷新文件清单：{path}")
    extension = path.suffix.lower()
    mac_bundle = sys.platform == "darwin" and path.is_dir() and extension in {".app", ".workflow"}
    if mac_bundle or (path.is_file() and extension in {
        ".exe", ".com", ".cmd", ".bat", ".ps1", ".vbs", ".vbe", ".js", ".jse",
        ".msi", ".lnk", ".url", ".scf", ".hta", ".scr", ".desktop", ".command",
        ".sh", ".app", ".workflow", ".wsh", ".wsf",
    }):
        raise DesktopError("此文件可能执行程序，请打开所在文件夹后自行处理。")
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
            return
        opener = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
        proc = subprocess.Popen(
            [opener, str(path)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            status = proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            # Some Linux desktop handlers live until the document closes.
            threading.Thread(target=proc.wait, daemon=True).start()
            return
        if status:
            raise DesktopError(f"系统未能打开该位置，请检查默认应用或文件权限：{path}")
    except OSError as exc:
        raise DesktopError(f"无法调用系统默认应用：{exc}") from exc


def pick_directory() -> str | None:
    if sys.platform == "darwin":
        command = ["/usr/bin/osascript", "-e",
                   'POSIX path of (choose folder with prompt "选择工作台目录")']
    else:
        # Tk must run on the main thread of its own desktop process.
        code = (
            "import tkinter as tk; from tkinter import filedialog; "
            "root=tk.Tk(); root.withdraw(); root.attributes('-topmost',True); "
            "print(filedialog.askdirectory(title='选择工作台目录')); root.destroy()"
        )
        command = [sys.executable, "-X", "utf8", "-c", code]
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DesktopError("目录选择器未能打开，可以直接输入本机目录的绝对路径。") from exc
    if result.returncode:
        if sys.platform == "darwin" and "-128" in result.stderr:
            return None
        raise DesktopError("当前桌面无法使用目录选择器，可以直接输入本机目录的绝对路径。")
    return result.stdout.strip() or None
