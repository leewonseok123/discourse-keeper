"""What differs between Windows and other systems."""

from __future__ import annotations

import ctypes
import json
import locale
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

WINDOWS = os.name == "nt"


def version() -> str:
    return "Windows " + ".".join(map(str, sys.getwindowsversion()[:3])) if WINDOWS else sys.platform


def language() -> str:
    """"ko" on a Korean system, otherwise "en"."""
    if WINDOWS:
        return "ko" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x12 else "en"
    return "ko" if (os.environ.get("LANG") or locale.getlocale()[0] or "").lower().startswith("ko") else "en"


def is_dark() -> bool:
    if not WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def prepare_window() -> None:
    """Sharp letters on every screen, and an own place in the taskbar instead of Python's."""
    if WINDOWS:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ForumKeeper")
        except (OSError, AttributeError):
            pass


def dark_title(window: int, dark: bool) -> None:
    if WINDOWS and dark:
        ctypes.windll.user32.GetParent.restype = ctypes.c_void_p
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(ctypes.windll.user32.GetParent(ctypes.c_void_p(window))), 20, ctypes.byref(ctypes.c_int(1)), 4)


def stay_awake(on: bool) -> None:
    """Keeps the PC from going to sleep while something is being saved. The screen may still switch off."""
    if WINDOWS:
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000001 if on else 0x80000000))


def open_page(path: Path) -> None:
    webbrowser.open(path.resolve().as_uri())


def open_folder(path: Path) -> None:
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


CAN_RECYCLE = WINDOWS


def recycle(folder: Path) -> bool:
    """Moves a folder to the Recycle Bin. Windows itself asks when it is too big for that."""
    class Operation(ctypes.Structure):
        _fields_ = [("window", ctypes.c_void_p), ("what", ctypes.c_uint), ("source", ctypes.c_wchar_p), ("target", ctypes.c_wchar_p), ("flags", ctypes.c_ushort),
                    ("aborted", ctypes.c_int), ("names", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]
    delete, undo, quiet, warn = 3, 0x40, 0x10 | 0x400, 0x4000
    operation = Operation(None, delete, f"{folder.resolve()}\0", None, undo | quiet | warn, 0, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation)) == 0 and not folder.exists()


def desktop() -> Path | None:
    if not WINDOWS:
        return None
    path = ctypes.create_unicode_buffer(300)
    return Path(path.value) if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, path) == 0 and path.value else None


def make_shortcut(name: str, page: Path) -> None:
    """An icon on the desktop that opens a page in the browser."""
    (desktop() / f"{name}.url").write_text(f"[InternetShortcut]\nURL={page.resolve().as_uri()}\n", encoding="ascii")


def tell(title: str, text: str) -> None:
    """A message for when there is no window of our own."""
    if WINDOWS:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    else:
        print(f"{title}: {text}", file=sys.stderr)


def only_one(title: str, name: str = "ForumKeeperIsOpen", patience: float = 10.0, busy: str = "") -> bool:
    """False if the program is already open. Then its window comes to the front."""
    if not WINDOWS:
        return True
    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
    kernel32.CreateMutexW.argtypes, kernel32.CreateMutexW.restype = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p], ctypes.c_void_p
    kernel32.CloseHandle.argtypes, kernel32.CloseHandle.restype = [ctypes.c_void_p], ctypes.c_int
    user32.FindWindowW.argtypes, user32.FindWindowW.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
    user32.IsIconic.argtypes, user32.IsIconic.restype = [ctypes.c_void_p], ctypes.c_int
    user32.ShowWindow.argtypes, user32.ShowWindow.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_int
    user32.SetForegroundWindow.argtypes, user32.SetForegroundWindow.restype = [ctypes.c_void_p], ctypes.c_int
    end = time.monotonic() + patience
    while True:
        only_one.keep = kernel32.CreateMutexW(None, False, name)
        if ctypes.get_last_error() != 183:          # nobody else has the name
            return True
        kernel32.CloseHandle(only_one.keep)         # or we would keep the name alive ourselves
        # The other one may not have made its window yet, or be about to end.
        window = user32.FindWindowW("TkTopLevel", title)
        if window:
            if user32.IsIconic(window):
                user32.ShowWindow(window, 9)
            user32.SetForegroundWindow(window)
        if window or time.monotonic() >= end:
            if busy and not window:         # or the double click would seem to do nothing
                tell(title, busy)
            return False
        time.sleep(0.1)


class Settings(dict):
    def __init__(self, path: Path | None = None):
        self.path = path or (Path(os.environ.get("APPDATA") or Path.home()) / "Forum Keeper" if WINDOWS else Path.home() / ".config" / "forum-keeper") / "settings.json"
        try:
            super().__init__(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            super().__init__()

    def save(self) -> None:
        from .files import write
        write(self.path, json.dumps(self, ensure_ascii=False, indent=1))
