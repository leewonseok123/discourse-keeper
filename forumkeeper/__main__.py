"""Opens the window."""

import sys
import traceback
from pathlib import Path

from . import system


def main() -> None:
    language = system.language()
    try:
        import tkinter
    except ImportError:
        sys.exit("Forum Keeper needs Tk for its window. On Debian and Ubuntu: sudo apt install python3-tk")
    from .texts import Say
    from .window import NAME, Window
    try:
        system.prepare_window()
        if not system.only_one(NAME, busy=Say(language)("still_closing")):
            return
        from .keeper import Keeper
        from .saved import Library
        settings = system.Settings()
        if not settings.get("folder"):
            settings["folder"] = str(Window.first_folder(language == "ko"))
            settings.save()
        keeper = Keeper(Library(Path(settings["folder"]), *map(Path, settings.get("earlier", []))))
        Window(keeper, settings, language, system.is_dark()).run()
    except Exception as e:
        system.tell(NAME, f"{Say(language)('cannot_start')}\n\n{''.join(traceback.format_exception(e))[-1500:]}")
        sys.exit(1)


if __name__ == "__main__":
    main()
