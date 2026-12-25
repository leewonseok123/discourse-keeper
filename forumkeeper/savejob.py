"""Saves one thing: first the list of topics, then their text and, at the same time, their pictures."""

from __future__ import annotations

import gzip
import json
import sqlite3
import threading
import time
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import pages
from .files import clean, copy, mark_as_foreign
from .forum import Forum, ForumError, Problem, TopicInfo
from .posts import File
from .saved import TOO_BIG, Saved, now
from .web import UNSAFE, CannotWrite, NotAllowed, Stopped, TooBig, Web, WebError

FILES_AT_ONCE = 8
PICTURES = (".jpg", ".png", ".gif", ".webp", ".avif", ".bmp", ".ico")
NO_ANSWER = 599             # stands in for the status that a silent server did not send
BUSY = (429, 502, 503, 504, *range(520, 525))       # what a forum, or a gate in front of it, says when it has too much to do


@dataclass
class Progress:
    """How far a job is, at one moment."""
    phase: str = "starting"             # then "listing", "saving", "finishing", "done"
    topics: int = 0
    topics_total: int = 0               # while listing: found so far
    pictures: int = 0                   # files dealt with
    pictures_total: int = 0             # files known so far
    seconds_left: float | None = None
    waiting_for: str = ""               # a server that asked for a pause
    forum_away: bool = False            # the forum itself does not answer; we keep trying


def blocked(error: BaseException | None, path: Path) -> bool:
    """Whether a virus scanner has taken this one file away, or does not let it be written. path: where it was to go."""
    code = getattr(error, "winerror", None)
    return code in (225, 226) or code == 2 and path.parent.is_dir()      # 2: the half file is gone, but not its folder


class SaveJob:
    largest_file = 300_000_000
    retries = 4                         # for one address, before we look whether the whole forum is away
    look_again = 60.0                   # seconds between two looks while it is

    def __init__(self, web: Web, saved: Saved):
        self.web, self.saved = web, saved
        self._now = Progress()
        self._stop = threading.Event()
        self._asked_to_stop = False     # by the user; _stop is also set when something else ends the work
        self._lock = threading.Lock()
        self._on_the_way: dict[str, threading.Event] = {}
        self._waiting = ("", 0.0)
        self._trouble: BaseException | None = None      # what went wrong while a picture was saved
        self._unread: BaseException | None = None       # why a topic could not be read
        self._work_done = self._work_total = self._started = 0.0
        self._pictures_now = 0          # dealt with in this run, for the estimate

    # What the window shows

    def progress(self) -> Progress:
        p = Progress(**vars(self._now))
        p.waiting_for = self._waiting[0] if self._waiting[1] > time.monotonic() else ""
        passed = time.monotonic() - self._started
        if p.phase == "saving" and passed > 8 and self._work_done >= 3:
            text = passed / self._work_done * (self._work_total - self._work_done)
            per_topic = p.pictures_total / p.topics if p.topics else 0
            open_pictures = p.pictures_total - p.pictures + per_topic * (p.topics_total - p.topics)
            p.seconds_left = max(text, passed / self._pictures_now * open_pictures if self._pictures_now else 0)
        return p

    def stop(self) -> None:
        self._asked_to_stop = True
        self._stop.set()
        self.web.hang_up(self._stop)

    # The work

    def run(self, update: bool = False) -> None:
        """Goes on where the last run stopped. update: look for new topics and posts, even if everything was saved.

        Raises Stopped, ForumError or CannotWrite. What was saved until then stays, and can be read.
        """
        try:
            self._run(update)
        except (OSError, sqlite3.Error) as e:
            raise CannotWrite(e) from e
        except (Stopped, CannotWrite):
            raise
        except Exception as e:
            if self._asked_to_stop:
                raise Stopped from e    # what breaks while stopping is no fault
            raise

    def _run(self, update: bool) -> None:
        saved, done = self.saved, {}        # done: what makes the copy count as finished
        self.web.on_wait = lambda host, seconds: setattr(self, "_waiting", (host, time.monotonic() + seconds))
        forum = Forum(self.web, saved.link.base, saved.about["forum_title"], self.retries)
        try:
            listing = update or not saved.about["listed"]
            if saved.about["finished"] and not listing:     # a new list takes "finished" away itself, so an update that fails before it changes nothing
                saved.set(finished=None)
            if listing:
                self._now.phase = "listing"
                sections = self._patiently(forum, lambda: forum.read_sections(self._stop))
                saved.set(sections={"categories": [{"id": s.id, "name": s.name, "slug": s.slug, "parent_category_id": s.parent, "topic_count": s.topics, "post_count": s.posts}
                                                   for s in sections.all.values()]})
                replies = saved.about["replies"]
                topics = self._patiently(forum, lambda: forum.list_topics(saved.link, replies, lambda n: setattr(self._now, "topics_total", n), self._stop))
                if update:
                    saved.ask_again()       # written down together with the new list
                saved.set_topics(topics, replies)
            self._now.phase, self._started = "saving", time.monotonic()
            with ThreadPoolExecutor(FILES_AT_ONCE) as pool:
                try:
                    self._save_texts(forum, pool)
                    self._wait_for_files()
                    self._second_try(forum, pool)
                except BaseException:
                    self._stop.set()
                    pool.shutdown(cancel_futures=True)
                    raise
            if self._trouble:
                raise self._trouble
            if self._stop.is_set():         # pressed when the last download had just ended: its page is not written yet
                raise Stopped
            self._now.phase = "finishing"
            for id in saved.outdated_pages():       # what they link to has its page, and its folder's name, only now
                if self._stop.is_set():
                    raise Stopped
                pages.write_topic(saved, id)
            if self._unread and not saved.topics("read AND NOT todo"):      # nothing here is up to date: it must not count as saved, and the window says why
                raise self._unread
            if saved.about["listed"]:       # else replies were asked for meanwhile, and the list has to be made again
                done = {"finished": now(), "updated": saved.about["listed"]}        # the copy is as new as its list, not newer
        finally:
            saved.commit()
            saved.finish(done, pages.write_search, pages.write_index)
        self._now.phase = "done"

    def _patiently(self, forum: Forum, work, rest: bool = True):
        """While the whole forum is away (or the internet is), waits for it, for as long as it takes.

        rest: take breaks also when only a gate in front of the forum says that it is busy, not just the forum itself.
        """
        breaks = 0
        try:
            while True:
                try:
                    return work()
                except ForumError as e:
                    if e.problem not in (Problem.NO_ANSWER, Problem.TROUBLE):
                        raise
                    was_away = False
                    while not self._answers(forum):
                        was_away = self._now.forum_away = True
                        if self._stop.wait(self.look_again):
                            raise Stopped from None
                    if was_away:
                        self._now.forum_away = False
                        continue
                    if e.status not in BUSY or breaks == 10 or not (rest or e.status in (429, 503)):
                        raise               # the forum is fine, only this address is not
                    breaks += 1             # it answers, but is too busy for this one thing right now
                    self._now.forum_away = True
                    if self._stop.wait(self.look_again):
                        raise Stopped from None
        finally:
            self._now.forum_away = False

    def _answers(self, forum: Forum) -> bool:
        try:
            Forum.open(self.web, forum.base, self._stop, retries=0)
            return True
        except ForumError as e:
            if e.problem in (Problem.NO_ANSWER, Problem.TROUBLE):
                return False
            raise                       # it answers, but it is no forum any more, or closed to visitors

    # Text

    def _save_texts(self, forum: Forum, pool: ThreadPoolExecutor) -> None:
        saved = self.saved
        for t in saved.topics("read AND todo"):     # a full disk or a power cut may have come when its page was due: write it from what is here
            page, text = saved.folder_of(t["id"]) / "index.html", saved.folder / "data" / "topics" / f"{t['id']}.json.gz"
            if not page.exists() or text.exists() and page.stat().st_mtime_ns < text.stat().st_mtime_ns:
                with suppress(FileNotFoundError, EOFError, ValueError, gzip.BadGzipFile, zlib.error):     # broken: it is read again below
                    pages.write_topic(saved, t["id"])
        topics = saved.topics()
        work = lambda t: 1 if t["replies"] else 1 + -(-max(0, t["posts"] - 20) // 200)         # requests that a topic needs
        self._now.topics_total = len(topics)
        self._work_total = sum(work(t) for t in topics if t["todo"])
        self._again: list[int] = []
        self._open_files: Counter[int] = Counter()
        self._now.topics = sum(1 for t in topics if not t["todo"])
        self._now.pictures = self._now.pictures_total = saved.files_of_done_topics()
        for t in topics:                # what was read before may still lack pictures
            if t["read"] and not t["todo"] and not t["done"]:
                self._save_files(t["id"], pool)
        always_failing, failed_before = 0, False
        todo = [t for t in topics if t["todo"]]
        once = len(todo)            # what the forum only had trouble with goes to the end of the list, one time
        for n, t in enumerate(todo):
            if self._trouble:
                raise self._trouble
            written, rest, failed_before = False, failed_before, False
            try:
                replies = TopicInfo(t["id"], t["title"], section=t["section"], replies=json.loads(t["replies"])) if t["replies"] else None
                topic = self._patiently(forum, lambda: forum.read_replies(replies, self._stop) if replies else forum.read_topic(t["id"], self._stop), rest)
                saved.topic_read(topic, pages.words_of)
                saved.forget_failures(topic.id, {f.url for f in pages.files_of(saved, topic)})
                pages.write_topic(saved, topic.id, topic)
                saved.topic_written(topic.id)           # not before: a full disk must not leave a topic without its page
                written = True
                self._save_files(topic.id, pool, topic)
                always_failing = 0
            except ForumError as e:
                if self._stop.is_set():
                    raise Stopped from None     # what fails while stopping says nothing about the topic
                if e.problem == Problem.NOT_FOUND:
                    if e.status in (401, 403):      # perhaps the whole forum has closed to visitors; then this raises, and the topic stays to do
                        self._patiently(forum, lambda: Forum.open(self.web, forum.base, self._stop))
                    if not t["read"]:
                        pages.write_gone(saved, t["id"])            # first the page: links go to a topic that is gone as soon as it says so
                    saved.topic_gone(t["id"])
                    if t["read"] and not t["done"]:
                        self._save_files(t["id"], pool)
                elif e.problem == Problem.TROUBLE and (e.status in BUSY or always_failing < 5 or n >= once):   # go on with the others
                    failed_before = True
                    if n < once:
                        always_failing += e.status not in BUSY      # a busy forum is no reason to give up, only errors are
                        todo.append(t)
                        continue
                    self._unread = e
                else:
                    raise
            except (Stopped, OSError, sqlite3.Error, CannotWrite, MemoryError):
                raise
            except Exception as e:      # something odd in this one topic: go on with the others, unless it happens again and again
                if self._stop.is_set():
                    raise Stopped from None
                if not written:
                    self._unread = e
                saved.topic_failed(t["id"], written or bool(t["read"]) and (saved.folder_of(t["id"]) / "index.html").exists())
                if always_failing >= 5:
                    raise
                always_failing += 1
                failed_before = True
            self._now.topics += 1
            self._work_done += work(t)

    # Pictures and other files

    def _save_files(self, id: int, pool: ThreadPoolExecutor, topic=None, again: bool = False) -> None:
        """Starts the downloads of a topic. After the last one its page is written again."""
        saved, stored = self.saved, self.saved.files(id)
        files = pages.files_of(saved, topic or saved.load(id))
        settled = lambda f: f.url in stored and saved.settled(stored[f.url])
        todo = [f for f in files if not settled(f)]
        pictures = [f for f in files if f.kind != "emoji"]
        with self._lock:
            if not again:
                self._now.pictures_total += len(pictures)
                self._now.pictures += sum(1 for f in pictures if settled(f))
        for old in saved.folder_of(id).glob("**/*.part"):
            with suppress(OSError):         # a virus scanner may hold on to it
                old.unlink(missing_ok=True)
        taken = {Path(r["file"]).with_suffix("").as_posix() for r in stored.values() if r["file"]}
        jobs = []
        for f in todo:
            if f.url in stored and stored[f.url]["file"]:           # so far only the small version
                name = str(Path(stored[f.url]["file"]).with_suffix(""))
            elif f.kind == "emoji":
                name = first = "emoji/" + (clean(unquote(Path(urlsplit(f.url).path).stem), 40) or "emoji")
                n = 1
                while name in taken:
                    n += 1
                    name = f"{first}-{n}"
            else:
                n = pictures.index(f) + 1
                while f"{n:02}" in taken:
                    n = max(n, len(pictures)) + 1
                name = f"{n:02}"
            taken.add(name)
            jobs.append((f, name))
        with self._lock:                # only now, so that a fault above cannot leave the job waiting for downloads that never start
            self._open_files[id] += len(jobs)
        for f, name in jobs:
            pool.submit(self._save_file, id, f, name, again)
        if not todo:
            if files and topic is None:     # read earlier: a Stop or a power cut may have come before its page got the files
                pages.write_topic(saved, id)
            saved.topic_done(id)

    def _save_file(self, id: int, f: File, name: str, again: bool) -> None:
        try:
            while self._now.forum_away and not self._stop.wait(1):      # probably it is our own internet that is away
                pass
            if not self._trouble:
                self._fetch(id, f, name)
            with self._lock:
                if f.kind != "emoji":
                    self._pictures_now += 1
                    self._now.pictures += not again
        except Stopped:
            pass
        except BaseException as e:
            self._trouble = self._trouble or e
        with self._lock:
            last = self._open_files[id] == 1
            self._open_files[id] -= not last
        if last:
            try:
                if not self._stop.is_set() and not self._trouble:
                    self._files_done(id, again)
            except BaseException as e:
                self._trouble = self._trouble or e
            self._open_files[id] = 0

    def _files_done(self, id: int, again: bool) -> None:
        pages.write_topic(self.saved, id)
        if all(map(self.saved.settled, self.saved.files(id).values())):
            self.saved.topic_done(id)
        elif not again:
            self._again.append(id)

    def _wait_for_files(self) -> None:
        while any(self._open_files.values()):
            if self._trouble:
                raise self._trouble
            if self._stop.wait(0.05):
                raise Stopped

    def _second_try(self, forum: Forum, pool: ThreadPoolExecutor) -> None:
        """For what failed for now: the internet may have been away, or a server busy.

        While the forum does not answer, the internet is probably away and trying would be of no use, so we wait for it, thirty looks at most.
        """
        def away() -> bool:
            try:
                return not self._answers(forum)
            except ForumError:      # the address is something else now: no use waiting, but the pictures may still be where they were
                return False

        again, self._again = self._again, []
        looks = 0                   # how often the forum did not answer
        while again:
            while looks < 30 and away():
                looks += 1
                self._now.forum_away = True
                if self._stop.wait(self.look_again):
                    raise Stopped
            self._now.forum_away = False
            self.web.forget_silent_servers()
            for id in again:
                self._save_files(id, pool, again=True)
            self._wait_for_files()
            again = [id for id in again if not all(map(self.saved.settled, self.saved.files(id).values()))]
            if looks >= 30 or not away():       # the forum is there: what failed this time has reasons of its own
                break
            looks += 1                          # the internet went away again meanwhile

    def _fetch(self, id: int, f: File, name: str) -> None:
        # The same picture can be shown in several topics. It is downloaded once and copied.
        while True:
            with self._lock:
                other = self._on_the_way.setdefault(f.url, mine := threading.Event())
            if other is mine:
                break
            other.wait()
        try:
            path = self.saved.folder_of(id) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            before = self.saved.files(id).get(f.url)

            def stored(ending: str, error: int = 0) -> None:
                if before and before["file"] and Path(before["file"]).suffix != ending:       # the small version makes way
                    (path.parent / Path(before["file"]).name).unlink(missing_ok=True)
                self.saved.file_stored(id, f, name + ending, error)
            here = self.saved.copy_of(f.url)
            if here:
                try:
                    copy(here, path.with_name(path.name + here.suffix))       # on the disk before it has its name, like a download
                    if here.suffix not in PICTURES:
                        mark_as_foreign(path.with_name(path.name + here.suffix))
                    stored(here.suffix)
                    return
                except OSError as e:
                    if not blocked(e, path):
                        raise           # else the download below finds out what can be had
            error = 0
            for url in filter(None, (f.url, f.smaller if not (before and before["file"]) else "")):
                try:
                    here = self.web.file(url, path, self.largest_file, self._stop)
                    if here.suffix not in PICTURES:
                        mark_as_foreign(here)
                    stored(here.suffix, error)
                    return
                except WebError as e:
                    problem = e.status
                except TooBig:
                    problem = TOO_BIG
                except NotAllowed:
                    problem = 403
                except CannotWrite as e:
                    if not blocked(e.__cause__, path):
                        raise
                    problem = UNSAFE
                except (Stopped, OSError, sqlite3.Error, MemoryError):
                    raise
                except Exception:       # something odd about this one file must not stop the others
                    problem = NO_ANSWER
                if self._stop.is_set():
                    raise Stopped       # what fails while stopping says nothing about the file
                error = error or problem or NO_ANSWER
            if before and before["file"]:
                self.saved.file_stored(id, f, before["file"], error)
            else:
                self.saved.file_lost(id, f, error)
        finally:
            with self._lock:
                del self._on_the_way[f.url]
            mine.set()
