"""What the window does, without the window: looking things up and saving them one after the other."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import pages, system
from .forum import Forum, ForumError, Problem
from .links import Link, understand
from .saved import Library, Saved
from .savejob import Progress, SaveJob
from .web import CannotWrite, Stopped, Web

FORUMS = {"https://forum.warthunder.com": "War Thunder", "https://forum.enlisted.net": "Enlisted", "https://forum.crossout.net": "Crossout"}


@dataclass
class Found:
    """Something that can be saved."""
    forum: Forum
    link: Link
    title: str
    topics: int = 0
    posts: int = 0
    years: tuple[str, str] = ("", "")       # when the oldest and the newest topic were started
    newest: list[str] = field(default_factory=list)     # titles, so that people see whether it is the right one
    replies: tuple[int, int] = (0, 0)       # of a person in topics of others: how many, in how many topics
    counting: bool = False                  # the numbers still grow
    author: str = ""                        # of a single topic
    tags: list[str] = field(default_factory=list)       # to save only a part of a section

    @property
    def forum_name(self) -> str:
        return FORUMS.get(self.forum.base, self.forum.title)

    def minutes(self, replies: bool) -> float:
        """A guess on the generous side: there is no way to know the number of pictures before."""
        requests = self.topics + self.posts / 200 + (self.replies[1] if replies else 0)
        pictures = 10 * self.topics + 0.1 * self.posts + (0.3 * self.replies[0] if replies else 0)
        return max(requests * 1.1, pictures * 0.35) / 60


class Search:
    """Looks up what somebody typed, in the background. The window reads the fields as they change."""

    def __init__(self, web: Web, typed: str, forums: list[str]):
        self.web, self.typed, self.forums = web, typed.strip(), forums
        self.found: list[Found] = []
        self.known = 0                  # topics counted so far
        self.problems: list[tuple[str, Problem]] = []           # by forum
        self.left_out = 0               # links in the same paste that belong to something else
        self.what: Link | str | None = None
        self.running = True
        self.crash: BaseException | None = None
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self) -> None:
        self._stop.set()
        self.web.hang_up(self._stop)

    def _run(self) -> None:
        try:
            self.what, self.left_out = understand(self.typed)
            if isinstance(self.what, str):
                threads = [threading.Thread(target=self._on, args=(f, lambda forum: self._person(forum, self.what)), daemon=True) for f in self.forums]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.problems.sort(key=lambda p: [FORUMS.get(f, f.partition("//")[2]) for f in self.forums].index(p[0]))
            elif self.what and self.what.kind != "forum":
                self._on(self.what.base, {"topic": self._topic, "person": lambda forum: self._person(forum, self.what.name)}.get(self.what.kind, self._list))
        finally:
            self.running = False

    def _on(self, base: str, work) -> None:
        try:
            work(Forum.open(self.web, base, self._stop, retries=1))
        except ForumError as e:
            if not self._stop.is_set():         # what fails after giving up says nothing about the forum
                self.problems.append((FORUMS.get(base, base.partition("//")[2]), e.problem))
        except Stopped:
            pass
        except BaseException as e:
            if not self._stop.is_set():
                self.crash = e

    def _person(self, forum: Forum, typed: str) -> None:
        name = forum.find_person(typed, self._stop)
        if not name:
            raise ForumError(Problem.NO_SUCH_PERSON)
        found = Found(forum, Link(forum.base, "person", 0, name), name, counting=True)
        self.found.append(found)
        try:
            def count(n):
                self.known += n - found.topics
                found.topics = n
            topics = forum.list_topics(found.link, False, count, self._stop)
            self._describe(found, topics)
            forum.list_replies(name, {t.id for t in topics}, lambda replies, others: setattr(found, "replies", (replies, others)), self._stop)
        except ForumError:
            self.found.remove(found)        # a card with half the numbers would mislead, and there is no way to say "unknown" on it
            raise
        finally:
            found.counting = False
        if not found.topics and not found.replies[0]:
            self.found.remove(found)
            raise ForumError(Problem.NO_SUCH_PERSON)

    def _topic(self, forum: Forum) -> None:
        ids = self.what.topics
        if len(ids) > 1:
            self.found.append(Found(forum, self.what, "", len(ids)))
            return
        data = forum.peek(ids[0], self._stop)
        first = data["post_stream"]["posts"][0]
        self.found.append(Found(forum, self.what, data["title"], 1, data.get("posts_count") or 1, (data.get("created_at") or "",) * 2, author=first["username"] if first["post_number"] == 1 else ""))

    def _list(self, forum: Forum) -> None:
        link = self.what
        sections = forum.read_sections(self._stop)
        id = link.id or next((s.id for s in sections.all.values() if link.kind == "section" and s.slug == link.name), 0)
        place = sections.path(id)
        if link.kind == "section":
            if not place:
                raise ForumError(Problem.NOT_FOUND)
            topics, posts = sections.size(id)
            found = Found(forum, Link(link.base, "section", id, link.name), place, topics, posts, counting=True)
            self.found.append(found)
            try:
                found.tags = forum.most_used_tags(found.link, self._stop)
            finally:
                found.counting = False
            return
        found = Found(forum, link, f"{place} › {link.name}" if place else link.name, counting=True)
        self.found.append(found)
        try:
            def count(n):
                self.known = found.topics = n
            self._describe(found, forum.list_topics(link, False, count, self._stop))
        except ForumError:
            self.found.remove(found)
            raise
        finally:
            found.counting = False

    @staticmethod
    def _describe(found: Found, topics) -> None:
        in_order = sorted(topics, key=lambda t: t.created)
        found.posts = sum(t.posts for t in topics)
        if in_order:
            found.years = in_order[0].created, in_order[-1].created
            found.newest = [t.title for t in reversed(in_order[-2:])]


class Keeper:
    look_again = 60.0

    def __init__(self, library: Library, web: Web | None = None):
        self.library, self.web = library, web or Web()
        self.job: SaveJob | None = None
        self.now: Saved | None = None                   # what is being saved
        self.queue: list[tuple[Saved, bool]] = []       # what comes next, and whether to look for new posts
        self.troubles: dict[Path, BaseException] = {}   # why something stopped, by folder
        self._change = threading.Condition()
        self._closing = False
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()
        for s in reversed(library.all):                 # goes on by itself after the PC or the program was closed
            if (not s.about["finished"] or s.about.get("update")) and not s.about.get("paused"):
                self.start(s, bool(s.about.get("update")))

    @property
    def forums(self) -> list[str]:
        return list(dict.fromkeys([*FORUMS, *(s.link.base for s in self.library.all)]))

    def search(self, typed: str) -> Search:
        return Search(self.web, typed, self.forums)

    def save(self, found: Found, title: str, replies: bool = False) -> Saved:
        before = self.library.find(found.link)
        more = bool(replies and before and not before.about["replies"])       # what is being saved now does not include them
        saved = self.library.add(found.forum.title, found.link, title, replies)
        self.start(saved, update=bool(saved.about["finished"]), more=more)
        return saved

    def start(self, saved: Saved, update: bool = False, more: bool = False) -> None:
        with self._change:
            if saved.folder in self.troubles and saved.about["finished"]:
                update = True           # an update failed before it had the new list, so "Try again" means to update
            update = update or bool(saved.about.get("update"))         # [Continue] goes on as an update if it was one
            self.troubles.pop(saved.folder, None)
            try:
                saved.set(paused=False, update=update)      # written down, so that a waiting update is not forgotten when the program is closed
            except (OSError, sqlite3.Error) as e:       # the disk is still full: this copy's trouble, and the window must open all the same
                self.troubles[saved.folder] = CannotWrite(e)
                return
            for i, (s, waiting) in enumerate(self.queue):
                if s is saved:          # it waits already, perhaps without looking for anything new
                    self.queue[i] = (saved, waiting or update)
            # Also behind itself, if it wants a new list while it is being saved: replies were asked for meanwhile.
            if (saved is not self.now or more or not saved.about["listed"]) and all(s is not saved for s, _ in self.queue):
                self.queue.append((saved, update))
                self._change.notify_all()

    def pause(self, saved: Saved) -> None:
        with self._change:
            self.queue = [q for q in self.queue if q[0] is not saved]
            if self.now is saved and self.job:
                self.job.stop()
            saved.set(paused=True)          # last: on a full disk this fails, and the work must stop all the same

    def state(self, saved: Saved) -> str:
        """"saving", "waiting", "trouble", "paused" or "done"."""
        if saved is self.now:
            return "saving"
        if any(s is saved for s, _ in self.queue):
            return "waiting"
        if saved.folder in self.troubles:
            return "trouble"
        # An update that was paused before it had its new list leaves the copy finished.
        return "paused" if saved.about.get("paused") and saved.about.get("update") or not saved.about["finished"] else "done"

    def progress(self) -> Progress:
        return self.job.progress() if self.job else Progress()

    def remove(self, saved: Saved) -> bool:
        library = self.library
        with self._change, library.lock:        # off the list first, so that the saving thread does not read what is being closed
            if self.state(saved) in ("saving", "waiting"):
                return False
            place = library.all.index(saved)
            library.all.remove(saved)
            saved.close()
        gone = system.recycle(saved.folder)     # can take long, so nothing is locked meanwhile
        if not gone and saved.folder.exists():          # somebody said no, or a file is open in another program
            try:
                saved.open()                            # the same object: the window has it in its row
                saved.link, saved.about["title"], saved.about["created"]        # the database may have gone on the way
                library.all.insert(place, saved)
            except Exception:
                saved.close()
        pages.write_overview(library)
        return gone

    def close(self, patience: float = 20.0) -> None:
        """Stops the work, which goes on at the next start, and waits until everything is written."""
        with self._change:
            self._closing = True
            self.queue.clear()
            if self.job:
                self.job.stop()
            self._change.notify_all()
        self._worker.join(patience)
        if not self._worker.is_alive():
            self.library.close()

    def _work(self) -> None:
        while True:
            with self._change:
                while not self.queue and not self._closing:
                    self._change.wait()
                if self._closing:
                    return
                saved, update = self.queue.pop(0)
                self.job, self.now = SaveJob(self.web, saved), saved
                self.job.look_again = self.look_again
            try:
                system.stay_awake(True)
                self.job.run(update)
            except Stopped:
                pass
            except BaseException as e:
                self.troubles[saved.folder] = e
            finally:
                try:            # whatever happens here, this thread lives on: without it nothing would be saved any more
                    system.stay_awake(False)
                    pages.write_overview(self.library)
                except BaseException as e:
                    self.troubles.setdefault(saved.folder, CannotWrite(e) if isinstance(e, (OSError, sqlite3.Error)) else e)
                with self._change:
                    self.job = self.now = None
