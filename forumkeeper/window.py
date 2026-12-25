"""The window. It only shows what the Keeper does, and looks at it five times a second."""

from __future__ import annotations

import re
import sys
import threading
import tkinter as tk
import traceback
from concurrent import futures
from pathlib import Path
from tkinter import filedialog, messagebox
from tkinter import font as tkfont

from . import __version__, pages, system
from .forum import Problem
from .keeper import FORUMS, Found, Keeper, Search
from .links import Link
from .saved import Library, Saved
from .texts import Say

NAME = "Forum Keeper"
LIGHT = dict(bg="#F6F8F7", card="#FFFFFF", text="#16201F", muted="#566462", line="#D5DEDC", accent="#0B6E63", hover="#095A51", soft="#E4F0ED", on="#FFFFFF", bad="#A3341F")
DARK = dict(bg="#151A19", card="#1E2524", text="#E8EEEC", muted="#9AA8A5", line="#3A4543", accent="#2FA091", hover="#3BB3A3", soft="#26332F", on="#08110F", bad="#F0907A")


class Style:
    def __init__(self, root: tk.Tk, dark: bool, korean: bool):
        self.colors = DARK if dark else LIGHT
        self._scale, self._fonts = root.winfo_fpixels("1i") / 96, {}
        self._usual = ("Malgun Gothic" if korean else "Segoe UI") if system.WINDOWS else tkfont.nametofont("TkDefaultFont").actual("family")

    def px(self, n: float) -> int:
        return round(n * self._scale)

    def font(self, text: str, size: float = 14, bold: bool = False) -> tkfont.Font:
        # Windows would show Korean letters inside Segoe UI in an old bitmap-like font.
        family = "Malgun Gothic" if system.WINDOWS and re.search("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]", text) else self._usual
        key = family, size, bold
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(family=family, size=-self.px(size), weight="bold" if bold else "normal")
        return self._fonts[key]


class Text(tk.Label):
    """A text that wraps at the width it gets."""

    def __init__(self, parent, style: Style, text="", size=14, bold=False, color="text"):
        self.look = style, size, bold
        # width=1: if the width it asks for followed the wrapping, Tk could go round and round while the window is not on the screen.
        super().__init__(parent, bg=parent["bg"], fg=style.colors[color], anchor="w", justify="left", bd=0, padx=0, pady=0, width=1)
        self.say(text)
        self.bind("<Configure>", lambda e: self.configure(wraplength=e.width))

    def say(self, text: str, color: str = "") -> None:
        style, size, bold = self.look
        if color:
            self.configure(fg=style.colors[color])
        if text != self["text"]:
            self.configure(text=text, font=style.font(text, size, bold))


class Button(tk.Frame):
    """A flat button. The frame around it is its border, and shows where the keyboard is."""

    def __init__(self, parent, style: Style, text: str, command, kind="plain"):
        c, px = style.colors, style.px
        back, front, over = {"main": (c["accent"], c["on"], c["hover"]), "soft": (c["soft"], c["accent"], c["line"]), "plain": (c["card"], c["text"], c["soft"]), "link": (parent["bg"], c["accent"], parent["bg"])}[kind]
        border = c["line"] if kind == "plain" else back
        super().__init__(parent, bg=border, padx=max(1, px(1)), pady=max(1, px(1)))
        self.text, self.press = text, command
        inner = tk.Button(self, text=text, command=command, bg=back, fg=front, activebackground=over, activeforeground=front, relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                          font=style.font(text, 13 if kind == "link" else 14, kind == "main"), padx=px({"main": 18, "link": 1}.get(kind, 12)), pady=px({"main": 6, "link": 0}.get(kind, 4)))
        inner.pack(fill="both", expand=True)
        inner.bind("<Enter>", lambda e: inner.configure(bg=over))
        inner.bind("<Leave>", lambda e: inner.configure(bg=back))
        inner.bind("<FocusIn>", lambda e: self.configure(bg=c["text"]))
        inner.bind("<FocusOut>", lambda e: self.configure(bg=border))
        inner.bind("<Return>", lambda e: inner.invoke())


class Check(tk.Frame):
    """A box to tick. The one that Tk draws stays tiny on sharp screens."""

    def __init__(self, parent, style: Style, on: bool):
        super().__init__(parent, bg=parent["bg"], cursor="hand2")
        self.style, self.on = style, on
        n = style.px(18)
        self.box = tk.Canvas(self, width=n, height=n, bg=parent["bg"], bd=0, takefocus=1, highlightthickness=style.px(1), highlightbackground=parent["bg"], highlightcolor=style.colors["text"])
        self.box.pack(side="left", padx=(0, style.px(8)), anchor="n")
        self.text = Text(self, style, size=13)
        self.text.pack(side="left", fill="x", expand=True)
        for w in (self, self.box, self.text):
            w.bind("<Button-1>", self._turn)
        self.box.bind("<space>", self._turn)
        self._draw()

    def _turn(self, event=None) -> None:
        self.on = not self.on
        self._draw()

    def _draw(self) -> None:
        c, px = self.style.colors, self.style.px
        self.box.delete("all")
        self.box.create_rectangle(px(2), px(2), px(17), px(17), fill=c["accent"] if self.on else c["card"], outline=c["accent"] if self.on else c["muted"], width=max(1, px(1)))
        if self.on:
            self.box.create_line(px(5.5), px(10), px(8.5), px(13), px(13.5), px(6), fill=c["on"], width=px(2))


class Scroller(tk.Frame):
    """Holds more than fits into the window."""

    def __init__(self, parent, style: Style):
        super().__init__(parent, bg=parent["bg"])
        self.view = tk.Canvas(self, bg=parent["bg"], bd=0, highlightthickness=0)
        self.bar = tk.Canvas(self.winfo_toplevel(), bg=parent["bg"], bd=0, highlightthickness=0, width=style.px(10))
        self.inside = tk.Frame(self.view, bg=parent["bg"])
        self.view.pack(fill="both", expand=True)
        self.bar.place(in_=self, relx=1, y=0, x=style.px(10), relheight=1)         # in the margin of the window
        self._item, self._color = self.view.create_window(0, 0, window=self.inside, anchor="nw"), style.colors["line"]
        self._parts = (0.0, 1.0)
        self.view.configure(yscrollcommand=self._moved, yscrollincrement=style.px(20))
        self.view.bind("<Configure>", lambda e: self.view.itemconfigure(self._item, width=e.width))
        self.inside.bind("<Configure>", lambda e: self.view.configure(scrollregion=(0, 0, e.width, max(e.height, 1))))
        for event in ("<Button-1>", "<B1-Motion>"):
            self.bar.bind(event, lambda e: self.view.yview_moveto(e.y / max(1, self.bar.winfo_height()) - (self._parts[1] - self._parts[0]) / 2))
        top = self.winfo_toplevel()
        top.bind("<MouseWheel>", lambda e: self._wheel(-e.delta / 120 if system.WINDOWS else -e.delta))
        top.bind("<Button-4>", lambda e: self._wheel(-1))
        top.bind("<Button-5>", lambda e: self._wheel(1))
        self.inside.bind_all("<FocusIn>", self._show, add=True)

    def _wheel(self, steps: float) -> None:
        if self._parts != (0.0, 1.0):
            self.view.yview_scroll(round(steps * 3) or (1 if steps > 0 else -1), "units")

    def _moved(self, first, last) -> None:
        self._parts = float(first), float(last)
        self.bar.delete("all")
        if self._parts != (0.0, 1.0):
            width, height = self.bar.winfo_width(), self.bar.winfo_height()
            self.bar.create_rectangle(width * 0.3, self._parts[0] * height, width, self._parts[1] * height, fill=self._color, width=0)

    def _show(self, event) -> None:
        """With the Tab key one can get to a button that is out of sight."""
        if isinstance(event.widget, tk.Widget) and str(event.widget).startswith(f"{self.inside}."):
            top, height = event.widget.winfo_rooty() - self.inside.winfo_rooty(), max(1, self.inside.winfo_height())
            if not self._parts[0] * height <= top <= self._parts[1] * height - event.widget.winfo_height():
                self.view.yview_moveto((top - self.view.winfo_height() / 2) / height)


class Window:
    def __init__(self, keeper: Keeper, settings: system.Settings, language: str, dark: bool = False):
        self.keeper, self.settings, self.say = keeper, settings, Say(language)
        self.search: Search | None = None
        self.cards: dict[int, Card] = {}
        self.rows: dict[Path, Row] = {}
        self.answered = False                   # whether the search has said all it had to say
        self.closing = False
        self.beside = futures.ThreadPoolExecutor(thread_name_prefix="window")
        self.busy: dict[tuple, futures.Future] = {}         # what a button started and is not done yet
        self.adding = threading.Lock()          # two new things must not get the same folder
        self.repeating: set[tuple] = set()      # faults of the clock that were shown already
        self.root = root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = self._crash
        self.style = style = Style(root, dark, self.say.korean)
        c, px, say = style.colors, style.px, self.say
        root.title(NAME)
        root.configure(bg=c["bg"])
        if system.WINDOWS:
            root.iconbitmap(default=str(pages.LOOK / "icon.ico"))
        else:
            root.iconphoto(True, tk.PhotoImage(file=str(pages.LOOK / "icon.png")))
        width, height = min(px(780), root.winfo_screenwidth()), min(px(700), root.winfo_screenheight() - px(90))
        root.geometry(f"{width}x{height}+{(root.winfo_screenwidth() - width) // 2}+{max(0, (root.winfo_screenheight() - height) // 2 - px(30))}")
        root.minsize(min(px(520), width), min(px(420), height))
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.body = body = tk.Frame(root, bg=c["bg"], padx=px(28), pady=px(20))
        body.pack(fill="both", expand=True)
        Text(body, style, say("title"), 22, True).pack(fill="x")
        Text(body, style, say("ask"), 14).pack(fill="x", pady=(px(14), px(6)))
        line = tk.Frame(body, bg=c["bg"])
        line.pack(fill="x")
        Button(line, style, say("find"), self.find, "main").pack(side="right", fill="y")
        Button(line, style, say("paste"), self.paste).pack(side="right", fill="y", padx=px(8))
        around = tk.Frame(line, bg=c["card"], highlightthickness=max(1, px(1.5)), highlightbackground=c["muted"], highlightcolor=c["accent"])
        around.pack(side="left", fill="both", expand=True)
        self.field = tk.Entry(around, font=style.font("가" if say.korean else "a", 15), bg=c["card"], fg=c["text"], insertbackground=c["text"], selectbackground=c["accent"], selectforeground=c["on"], relief="flat", bd=0)
        self.field.pack(fill="both", expand=True, padx=px(10), pady=px(8))
        self.field.bind("<Return>", lambda e: self.find())
        self.field.bind("<<Paste>>", self._paste_here)
        self.field.bind("<Button-3>", self._field_menu)
        self.field.focus_set()
        Text(body, style, say("example"), 12.5, color="muted").pack(fill="x", pady=(px(6), 0))

        foot = tk.Frame(body, bg=c["bg"])
        foot.pack(side="bottom", fill="x", pady=(px(12), 0))
        Button(foot, style, say("open_folder"), self.open_folder, "link").pack(side="left")
        Button(foot, style, say("change_folder"), self.change_folder, "link").pack(side="left", padx=px(10))
        self.icon = Button(foot, style, say("icon"), self.make_icon, "link")
        if system.desktop() and not (system.desktop() / f"{say('shortcut')}.url").exists():
            self.icon.pack(side="right")
        self.where = Text(foot, style, size=12.5, color="muted")
        self.where.pack(side="left", fill="x", expand=True)
        self.where.bind("<Configure>", lambda e: self._fit_folder(), add=True)

        self.scroller = Scroller(body, style)
        self.scroller.pack(fill="both", expand=True, pady=(px(14), 0))
        self.results = tk.Frame(self.scroller.inside, bg=c["bg"])
        self.results.pack(fill="x")
        self.message = Text(self.results, style, color="text")
        self.note = Text(self.results, style, size=12.5, color="muted")         # under the cards
        self.heading = Text(self.scroller.inside, style, say("saved"), 15, True)
        self.list = tk.Frame(self.scroller.inside, bg=c["card"], highlightthickness=max(1, px(1)), highlightbackground=c["line"])
        self._show_folder()
        self.tick()
        root.update_idletasks()
        system.dark_title(root.winfo_id(), dark)
        root.deiconify()

    def run(self) -> None:
        self.root.mainloop()

    def aside(self, key: tuple, work, then=lambda result: None) -> None:
        """Work that may have to wait for the saving thread runs beside the window, which would freeze otherwise. Asked for again meanwhile, it is not done twice."""
        if key not in self.busy:
            self.busy[key] = self.beside.submit(work)
            self.root.after(10, self._then, key, then)

    def _then(self, key: tuple, then) -> None:
        if not self.busy[key].done():
            self.root.after(50, self._then, key, then)
            return
        result = self.busy.pop(key).result()            # what went wrong is raised here, and shown like any other fault
        if not self.closing:
            then(result)

    # Looking for something

    def paste(self) -> None:
        text = self._clipboard()
        if text:
            self.field.delete(0, "end")
            self.field.insert(0, text)
            self.field.focus_set()
            if "://" in text:           # anything else could be a password that was copied last
                self.find()

    def _clipboard(self) -> str:
        try:
            return " ".join(self.root.clipboard_get()[:50_000].split())
        except tk.TclError:             # empty, or a picture
            return ""

    def _paste_here(self, event) -> str:
        if self.field.selection_present():
            self.field.delete("sel.first", "sel.last")
        self.field.insert("insert", self._clipboard())
        return "break"

    def _field_menu(self, event) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        for name, does in (("cut", "<<Cut>>"), ("copy", "<<Copy>>"), ("paste", "<<Paste>>")):
            menu.add_command(label=self.say(name), command=lambda does=does: self.field.event_generate(does))
        self.field.focus_set()
        menu.tk_popup(event.x_root, event.y_root)

    def find(self, text: str = "") -> None:
        if text:
            self.field.delete(0, "end")
            self.field.insert(0, text)
        self.forget_search()
        if self.field.get().strip():
            self.search, self.answered = self.keeper.search(self.field.get()), False
            self._show_search()
            self.scroller.view.yview_moveto(0)

    def forget_search(self) -> None:
        if self.search:
            self.search.cancel()
        self.search = None
        for card in self.cards.values():
            card.destroy()
        self.cards.clear()
        for text in (self.message, self.note):
            text.say("")
            text.pack_forget()
        self.results.configure(height=1)            # Tk would keep the room that the last card took

    def _show_search(self) -> None:
        s = self.search
        if not s:
            return
        for found in list(s.found):
            if id(found) not in self.cards:
                self.cards[id(found)] = Card(self, found)
        for key in [k for k, card in self.cards.items() if card.found not in s.found]:
            self.cards.pop(key).destroy()
        for card in self.cards.values():
            card.update()
        if not self.answered:
            text = self._why(s) if not s.running else "" if s.found else self.say("looking_n", topics=self.say.topics(s.known)) if s.known else self.say("looking")
            self.message.say(text)
            if text:
                self.message.pack(fill="x", pady=(0, self.style.px(14)))
            else:
                self.message.pack_forget()
            self.answered = not s.running
            unknown = [forum for forum, problem in s.problems if problem == Problem.NO_SUCH_PERSON]
            if self.answered and s.found and unknown:
                self.note.say(self.say("nobody_on", forums=", ".join(unknown)))
                self.note.pack(fill="x", pady=(0, self.style.px(14)))

    def _why(self, s: Search) -> str:
        """What there is to say after a search: why nothing was found, or what is missing."""
        say, lines = self.say, []
        if s.crash:
            raise s.crash
        if s.what is None:
            return say("not_understood")
        if isinstance(s.what, Link) and s.what.kind == "forum":
            return say("whole_forum")
        unknown = [forum for forum, problem in s.problems if problem == Problem.NO_SUCH_PERSON]
        if unknown and not s.found:
            lines.append(say("nobody", name=s.what, forums=", ".join(unknown)) if isinstance(s.what, str) else say("hidden", name=s.what.name))
        lines += [say.problem(problem, forum) for forum, problem in s.problems if problem != Problem.NO_SUCH_PERSON]
        if s.left_out:
            lines.append(say("left_out", links=say.links(s.left_out)))
        return "\n\n".join(lines)

    def save(self, found: Found, title: str, replies: bool) -> None:
        def add():
            with self.adding:
                return self.keeper.save(found, title, replies)

        def added(saved):
            if self.search and found in self.search.found:          # not after something else was looked for
                self.search.found.remove(found)
                if not self.search.found:
                    self.forget_search()
                    self.field.delete(0, "end")
            self._show_list()
            if row := self.rows.get(saved.folder):
                row.shown = None                # an update can be quicker than we look
            self.scroller.view.yview_moveto(0)
        self.aside(("save", found.link), add, added)

    # What is saved

    def _show_list(self) -> None:
        everything = list(self.keeper.library.all)          # it may change meanwhile
        if everything != [row.saved for row in self.rows.values()]:
            old = self.rows
            self.rows = {s.folder: old[s.folder] if s.folder in old and old[s.folder].saved is s else Row(self, s) for s in everything}
            for row in old.values():
                if row not in self.rows.values():
                    row.destroy()
            for n, row in enumerate(self.rows.values()):
                row.pack_forget()
                row.pack(fill="x")
                row.line.pack_forget()
                if n:
                    row.line.pack(fill="x", padx=self.style.px(18), before=row.inner)
            if everything:
                self.heading.pack(fill="x", pady=(0, self.style.px(8)))
                self.list.pack(fill="x")
            else:
                self.heading.pack_forget()
                self.list.pack_forget()
        for row in self.rows.values():
            row.update()

    def tick(self) -> None:
        if self.closing:                        # the saved things are being closed
            return
        self.root.after(200, self.tick)         # first, so that the window goes on behind a message
        try:
            self._show_search()
            self._show_list()
        except Exception as e:
            where = traceback.extract_tb(e.__traceback__)[-1]
            if (key := (type(e), where.filename, where.lineno)) not in self.repeating:        # else it would be shown five times a second
                self.repeating.add(key)
                self.root.report_callback_exception(type(e), e, e.__traceback__)

    def open(self, saved: Saved) -> None:
        def write():
            if self.keeper.state(saved) != "done" or not (saved.folder / "index.html").exists():
                pages.write_index(saved)
        if self._is_there(saved.folder):
            self.aside(("open", saved.folder), write, lambda _: system.open_page(saved.folder / "index.html"))

    def recycle(self, saved: Saved) -> None:
        key = ("recycle", saved.folder)

        def removed(gone):
            if not gone:
                messagebox.showerror(NAME, self.say("not_recycled"), parent=self.root)
            self._show_list()
        if key not in self.busy and messagebox.askokcancel(NAME, self.say("ask_recycle", title=saved.about["title"]), icon="warning", default="cancel", parent=self.root):
            self.aside(key, lambda: self.keeper.remove(saved), removed)

    # The folder

    def _show_folder(self) -> None:
        root = self.keeper.library.root
        self.path = str(root) if Path(root.anchor).exists() else ""
        if self.path:
            self._fit_folder()
        else:
            self.where.say(self.say("folder_missing", folder=root), "bad")

    def _fit_folder(self) -> None:
        """A long path would wrap into a tall column between the buttons, so its middle is left out."""
        text, width, keep = self.path, self.where.winfo_width(), len(self.path)
        font = self.style.font(text, 12.5)
        while width > 1 and keep > 6 and font.measure(text) > width:
            keep -= 1
            text = f"{self.path[:keep // 2]}…{self.path[-(keep - keep // 2):]}"
        if text:
            self.where.say(text, "muted")

    def open_folder(self, folder: Path | None = None) -> None:
        """The folder for new things, or that of one saved thing."""
        root = self.keeper.library.root
        folder = folder or root
        if self._is_there(folder, new=folder == root):
            folder.mkdir(parents=True, exist_ok=True)
            system.open_folder(folder)

    def _is_there(self, folder: Path, new: bool = False) -> bool:
        """False on a drive that was pulled out, and says so. A new folder may still have to be made."""
        if Path(folder.anchor).exists() and (new or folder.exists()):
            return True
        self._show_folder()
        messagebox.showwarning(NAME, self.say("folder_missing", folder=folder), parent=self.root)
        return False

    def change_folder(self) -> None:
        """New things go into the new folder. What is already saved stays where it is, and in the list."""
        library = self.keeper.library
        chosen = filedialog.askdirectory(parent=self.root, initialdir=library.root if library.root.exists() else Path.home(), title=self.say("change_folder"))
        if not chosen or Path(chosen) == library.root:
            return
        root = Path(chosen)
        if any(root.iterdir()) and root != self.first_folder(self.say.korean) and not list(root.glob("*/data/save.db")):
            root /= self.say("shortcut")                # not loose between somebody's other files
        self.settings["earlier"] = [str(p) for p in dict.fromkeys([library.root, *map(Path, self.settings.get("earlier", []))]) if p != root]
        self.settings["folder"] = str(root)
        self.settings.save()
        library.root = root
        known = {s.folder for s in library.all}
        for s in Library(root).all:
            if s.folder in known:
                s.close()
            else:
                library.all.append(s)
        self._show_folder()

    @staticmethod
    def first_folder(korean: bool) -> Path:
        return Path.home() / Say("ko" if korean else "en")("shortcut")

    def make_icon(self) -> None:
        def make():
            pages.write_overview(self.keeper.library, even_if_empty=True)
            system.make_shortcut(self.say("shortcut"), self.keeper.library.root / "index.html")
        self.aside(("icon",), make, lambda _: self.icon.pack_forget())

    # Trouble, and the end

    def details(self, e: BaseException) -> str:
        """For a report of a fault. The name of the person at this PC stays out of it."""
        text = "".join(traceback.format_exception(e))
        for path in {str(Path.home()), str(Path.home()).replace("\\", "\\\\"), Path.home().as_posix()}:
            text = re.sub(re.escape(path), "~", text, flags=re.I)
        return f"{NAME} {__version__}, Python {sys.version.split()[0]}, {system.version()}\n{text}"

    def copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def _crash(self, kind, e, trace) -> None:
        self.copy(self.details(e))
        messagebox.showerror(NAME, f"{self.say('crash')}\n\n{self.say('copy_details')}: {self.say('copied')}\n\n{type(e).__name__}: {e}", parent=self.root)

    def close(self) -> None:
        if self.closing or self.keeper.now and not messagebox.askokcancel(NAME, self.say("ask_close"), parent=self.root):
            return
        self.closing = True
        self.forget_search()
        self.body.pack_forget()                 # nothing left to press
        closing = Text(self.root, self.style, self.say("closing"), 18)
        closing.configure(anchor="center", justify="center")
        closing.pack(fill="x", expand=True)
        self.root.focus_set()
        self.root.configure(cursor="watch")
        self.root.title(f"{NAME} – {self.say('closing')}")          # a new start waits for us instead of bringing this window up
        # Closing can take a while, and Windows calls a window that does not react broken.
        def finish(pressed=list(self.busy.values())):
            futures.wait(pressed)           # or it could be lost
            self.keeper.close()
        worker = threading.Thread(target=finish)
        worker.start()
        self._end_after(worker)

    def _end_after(self, worker: threading.Thread) -> None:
        if worker.is_alive():
            self.root.after(100, self._end_after, worker)
        else:
            self.root.destroy()


class Card(tk.Frame):
    """Something that was found and can be saved."""

    def __init__(self, window: Window, found: Found):
        self.window, self.found = window, found
        style, say = window.style, window.say
        px, c = style.px, style.colors
        super().__init__(window.results, bg=c["card"], highlightthickness=max(1, px(1)), highlightbackground=c["line"], padx=px(18), pady=px(14))
        self.pack(fill="x", pady=(0, px(14)))
        self.before = window.keeper.library.find(found.link)
        self.kept = bool(self.before and self.before.counts()["read"])          # else there is nothing to open or to update
        buttons = tk.Frame(self, bg=c["card"])
        buttons.pack(side="right", anchor="n", padx=(px(14), 0))
        self.name = None
        if len(found.link.topics) > 1:
            Text(self, style, say("name_it"), 12.5, color="muted").pack(fill="x")
            self.name = tk.Entry(self, font=style.font("가" if say.korean else "a", 15), bg=c["bg"], fg=c["text"], insertbackground=c["text"], relief="flat", bd=0, highlightthickness=max(1, px(1)),
                                 highlightbackground=c["line"], highlightcolor=c["accent"])
            self.name.insert(0, say("links", topics=say.topics(found.topics)))
            self.name.pack(fill="x", pady=(0, px(6)), ipady=px(3), ipadx=px(4))
        else:
            Text(self, style, found.title, 15.5, True).pack(fill="x")
        self.facts = Text(self, style, size=13, color="muted")
        self.facts.pack(fill="x", pady=(px(2), 0))
        self.newest = Text(self, style, size=13)
        self.replies = Check(self, style, True)         # whoever finds out later that they are missing cannot get them any more
        self.takes = Text(self, style, size=13, color="muted")
        self.takes.pack(fill="x", pady=(px(8), 0))
        if self.kept:
            Button(buttons, style, say("open"), lambda: window.open(self.before), "main").pack(fill="x")
            Button(buttons, style, say("update"), self.save).pack(fill="x", pady=(px(6), 0))
        else:
            failed = self.before and window.keeper.state(self.before) == "trouble"
            Button(buttons, style, say("again" if failed else "save"), self.save, "main").pack(fill="x")
        if found.link.kind == "person" and not window.cards:         # once is enough
            Text(self, style, say("public_only"), 12, color="muted").pack(fill="x", pady=(px(8), 0))
        if found.author:
            address = f"{found.link.base}/u/{found.author}"
            Button(self, style, say("all_by", name=found.author), lambda: window.find(address), "link").pack(anchor="w", pady=(px(8), 0))
        self.tags = None

    def update(self) -> None:
        found, say, px = self.found, self.window.say, self.window.style.px
        first, last = (say.month(y) if y else "" for y in found.years)
        self.facts.say(" · ".join(filter(None, (
            say("forum", name=found.forum_name) if found.forum.base in FORUMS else found.forum_name,
            say("by", name=found.author) if found.author else "",
            say.topics(found.topics) if found.link.kind != "topic" else "",
            say.posts(found.posts) if found.posts and found.link.kind != "person" else "",
            (say("from_to", first=first, last=last) if first != last else first) if first else ""))))
        if found.newest and not self.newest["text"]:
            self.newest.say(say("newest", titles=", ".join(say("quoted", title=t) for t in found.newest)))
            self.newest.pack(fill="x", pady=(px(6), 0), after=self.facts)
        if found.replies[0] and not (self.before and self.before.about["replies"]):
            if not self.replies.winfo_manager():
                self.replies.pack(fill="x", pady=(px(8), 0), before=self.takes)
            more = found.minutes(True) - found.minutes(False)
            self.replies.text.say(say("add_replies" if self.kept else "with_replies", replies=say.replies(found.replies[0]), topics=say.topics(found.replies[1]), n=f"{found.replies[1]:,}", time=say.time(more)))
            if not found.topics and not found.counting and not self.replies.on:
                self.replies._turn()
        updated = self.before and self.before.about["updated"]
        self.takes.say(say("started_on", date=say.date(self.before.about["created"])) if self.before and not updated
                       else say("saved_on", date=say.date(updated)) if self.kept
                       else say("counting") if found.counting else say("takes", time=say.time(found.minutes(self.replies.on))))
        if found.tags and not self.tags:
            self._offer_tags()

    def _offer_tags(self) -> None:
        window, link = self.window, self.found.link
        menu = tk.Menu(self, tearoff=0)
        for tag in self.found.tags:
            menu.add_command(label=tag, command=lambda tag=tag: window.find(f"{link.base}/tags/c/{link.id}/{tag}"))
        self.tags = Button(self, window.style, window.say("one_tag") + " ▾", lambda: menu.tk_popup(self.tags.winfo_rootx(), self.tags.winfo_rooty() + self.tags.winfo_height()), "link")
        self.tags.pack(anchor="w", pady=(window.style.px(8), 0))

    def save(self) -> None:
        # For a new save they are wanted even while still being counted; for an old one only if the box was there to see.
        replies = self.found.link.kind == "person" and self.replies.on and (not self.before or bool(self.replies.winfo_manager()))
        self.window.save(self.found, (self.name.get().strip() if self.name else "") or self.found.title or self.window.say("links", topics=self.window.say.topics(self.found.topics)), replies)


class Row(tk.Frame):
    """Something that is saved, or on its way."""

    def __init__(self, window: Window, saved: Saved):
        self.window, self.saved, self.shown = window, saved, None
        style = window.style
        px, c = style.px, style.colors
        super().__init__(window.list, bg=c["card"])
        self.line = tk.Frame(self, bg=c["line"], height=max(1, px(1)))
        self.inner = tk.Frame(self, bg=c["card"], padx=px(18), pady=px(11))
        self.inner.pack(fill="x")
        self.buttons = tk.Frame(self.inner, bg=c["card"])
        self.buttons.pack(side="right", padx=(px(12), 0))
        Text(self.inner, style, saved.about["title"], 14.5).pack(fill="x")
        self.info = Text(self.inner, style, size=13, color="muted")
        self.info.pack(fill="x", pady=(px(2), 0))
        self.bar = tk.Frame(self.inner, bg=c["soft"], height=px(5))
        self.done = tk.Frame(self.bar, bg=c["accent"])
        self.hint = Text(self.inner, style, size=12, color="muted")
        self.inner.bind("<Configure>", lambda e: self.place_buttons())

    def place_buttons(self) -> None:
        """Beside the words. In a narrow window they would leave them only a tall column, so they go underneath."""
        px = self.window.style.px
        if 1 < self.inner.winfo_width() < px(560):
            self.buttons.pack_configure(side="bottom", anchor="w", padx=0, pady=(px(8), 0))
        else:
            self.buttons.pack_configure(side="right", anchor="center", padx=(px(12), 0), pady=0)

    def update(self) -> None:
        keeper = self.window.keeper
        state = keeper.state(self.saved)
        new = state != self.shown
        self.shown = state
        if state == "saving":
            self._show_progress(new)
        elif new:
            self.info.say(self._facts(state), "bad" if state == "trouble" else "muted")
            self.bar.pack_forget()
            self.hint.pack_forget()
        if new:
            self._show_buttons(state)

    def _show_progress(self, new: bool) -> None:
        p, say, px = self.window.keeper.progress(), self.window.say, self.window.style.px
        if new:
            self.bar.pack(fill="x", pady=(px(8), 0))
            self.hint.pack(fill="x", pady=(px(6), 0))
            self.hint.say(say("keep_open"))
        if p.phase in ("starting", "listing"):
            text = say("listing", topics=say.topics(p.topics_total)) if p.topics_total else say("looking")
        elif p.phase == "saving":
            text = " · ".join(filter(None, (say("progress", done=f"{p.topics:,}", topics=say.topics(p.topics_total)) if p.topics_total > 1 else "", say.pictures(p.pictures) if p.pictures else "",
                                            say("left", time=say.time(p.seconds_left / 60)) if p.seconds_left is not None else ""))) or say("looking")
        else:
            text = say("finishing")
        self.info.say(say("away") if p.forum_away else say("asked_to_wait") if p.waiting_for and p.phase == "saving" and p.waiting_for in self.saved.link.base else text, "muted")
        # Texts and pictures come at the same time, so the bar follows whatever is further behind.
        share = min(p.topics / p.topics_total, p.pictures / p.pictures_total if p.pictures_total else 1) if p.phase == "saving" and p.topics_total else float(p.phase in ("finishing", "done"))
        self.done.place(relwidth=share, relheight=1)

    def _facts(self, state: str) -> str:
        say, c, about = self.window.say, self.saved.counts(), self.saved.about
        if state == "trouble":
            link = self.saved.link
            return say.problem(self.window.keeper.troubles[self.saved.folder], FORUMS.get(link.base) or about["forum_title"], self.saved.folder.drive, saving=True)
        if state == "waiting":
            return say("waiting")
        if state == "paused":
            if about["updated"]:                # it was complete once, so "2 of 2 saved" would not tell anything
                return say("paused_update")
            return say("paused", done=f"{c['read']:,}", topics=say.topics(c["topics"])) if c["topics"] else say("paused_early")
        own = c["read"] - c["answered"]
        have = (
            FORUMS.get(about["forum"]) or about["forum_title"],
            say.topics(own) if own > 1 or about["kind"] != "topic" and own else "",
            say.posts(c["posts"]) if c["read"] == 1 and not c["replies"] else "",
            say.replies(c["replies"]) if c["replies"] else "",
            say.pictures(c["pictures"]) if c["pictures"] else "")
        lacking = (                             # each on a line of its own, so that none is lost among the rest
            say("unread", topics=say.topics(c["unread"])) if c["unread"] else "",
            say("missing", posts=say.missing(c["missing_posts"])) if c["missing_posts"] else "",
            say("gone", topics=say.topics(c["gone"])) if c["gone"] else "",
            say("deleted", files=say.files(c["deleted"])) if c["deleted"] else "",
            say("unreached", files=say.files(c["unreached"])) if c["unreached"] else "",
            say("small", pictures=say.pictures(c["small"])) if c["small"] else "",
            say("left_out_files", n=c["left_out"]) if c["left_out"] else "")
        return "\n".join(filter(None, (" · ".join(filter(None, have)), *lacking)))

    def _show_buttons(self, state: str) -> None:
        window, saved, keeper, say, px = self.window, self.saved, self.window.keeper, self.window.say, self.window.style.px
        for b in self.buttons.winfo_children():
            b.destroy()

        def aside(what, work, then=lambda result: None):
            if ("recycle", saved.folder) not in window.busy:       # it is on its way out
                window.aside((what, saved.folder), work, then)

        def start(**how):
            def look_again(_):
                self.shown = None               # it can be done again before we look the next time
            aside("start", lambda: keeper.start(saved, **how), look_again)

        def add(text, command, kind="plain"):
            b = Button(self.buttons, window.style, say(text), command, kind)
            b.pack(side="left", padx=(px(6), 0))
            return b
        counts = saved.counts()
        something = bool(counts["read"]) if state != "saving" else True
        if state in ("saving", "waiting"):
            add("pause", lambda: aside("pause", lambda: keeper.pause(saved)))
        if state == "paused":
            add("go_on", start, "soft")
        if state == "trouble":
            e = keeper.troubles[saved.folder]
            if say.problem(e, "") == say("crash"):
                add("copy_details", lambda: window.copy(window.details(e)))
            add("again", start, "soft")
        if state == "done" and (counts["unread"] or counts["unreached"]):
            add("again", start)
        if something and state != "waiting":
            add("open", lambda: window.open(saved), "soft" if state == "done" else "plain")
        if state not in ("saving", "waiting"):
            menu = tk.Menu(self, tearoff=0)
            if state == "done":
                menu.add_command(label=say("update_long"), command=lambda: start(update=True))
            menu.add_command(label=say("open_folder"), command=lambda: window.open_folder(saved.folder))
            if system.CAN_RECYCLE:
                menu.add_separator()
                menu.add_command(label=say("recycle"), command=lambda: window.recycle(saved))
            more = add("more", lambda: menu.tk_popup(more.winfo_rootx(), more.winfo_rooty() + more.winfo_height()))
