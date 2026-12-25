"""One saved thing (a topic, a section, somebody's topics) and its folder on this PC:

    index.html                      the list of topics, with a search
    topics/<title> <number>/        index.html, 01.jpg, 02.png ... and emoji/: works on its own, wherever it is copied
    data/save.db                    what this is, and what has been stored so far
    data/topics/<number>.json.gz    the forum's own answers, with everything it said
    data/search/1.js ...            the words of all posts
"""

from __future__ import annotations

import gzip
import json
import sqlite3
import threading
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator
from urllib.parse import urlsplit

from .files import clean, write
from .forum import Sections, Topic, TopicInfo
from .links import Link
from .posts import File
from .web import UNSAFE

TOO_BIG = 413                       # stands in for the server's answer when we stop a download ourselves
UNSHOWN = 1                         # no post shows the file any more, and the small version that is here is all there will be
SETTLED = (404, 410, TOO_BIG, UNSAFE, UNSHOWN)      # asking again would not help

TABLES = """
CREATE TABLE IF NOT EXISTS about (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY, place INTEGER, title TEXT, folder TEXT, author TEXT DEFAULT '', created TEXT DEFAULT '', section INTEGER DEFAULT 0,
    posts INTEGER DEFAULT 0, last_post TEXT DEFAULT '',         -- as the forum said when the topic was read or first listed
    replies TEXT DEFAULT '',                                    -- the person only answered here: the numbers of the posts that are saved
    todo INTEGER DEFAULT 1, read INTEGER DEFAULT 0, gone INTEGER DEFAULT 0,
    done INTEGER DEFAULT 0,                                     -- its files were dealt with too, and its page shows them
    missing_posts INTEGER DEFAULT 0, words BLOB,
    kept INTEGER);                                              -- how many posts are saved; "posts" may count some that the forum never gave
-- error with a file: that file is only the small version, because the full size could not be had
CREATE TABLE IF NOT EXISTS files (topic INTEGER, url TEXT, kind TEXT, file TEXT, error INTEGER, PRIMARY KEY (topic, url)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS files_by_url ON files (url) WHERE file IS NOT NULL;
-- the other topics that a page links to, and the folder it points at there; "": it points at the forum
CREATE TABLE IF NOT EXISTS links (topic INTEGER, target INTEGER, folder TEXT, PRIMARY KEY (topic, target)) WITHOUT ROWID;
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Saved:
    def __init__(self, folder: Path):
        self.folder = folder
        self._lock = threading.RLock()
        self._writing = threading.RLock()       # held while the list and the search are written; taken before _lock, never after it
        self.open()

    def open(self) -> None:
        """Also opens again a copy that was closed for nothing: the window holds on to this very object."""
        (self.folder / "data").mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.folder / "data" / "save.db", check_same_thread=False, timeout=20)
        self._db.row_factory = sqlite3.Row
        self._written = time.monotonic()
        try:
            self._db.executescript(TABLES)
            self.about: dict = {r["name"]: json.loads(r["value"]) for r in self._db.execute("SELECT * FROM about")}
        except sqlite3.Error:
            self._db.close()
            raise
        self.sections = Sections(self.about.get("sections", {}))

    @property
    def link(self) -> Link:
        a = self.about
        return Link(a["forum"], a["kind"], a["id"], a["name"], tuple(a["ids"]))

    def set(self, **values) -> None:
        with self._lock:        # also around "about": the window must not change it halfway through set_topics
            self.about.update(values)
            if "sections" in values:
                self.sections = Sections(values["sections"])
            self._db.executemany("INSERT OR REPLACE INTO about VALUES (?, ?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])
        self.commit()

    def commit(self) -> None:
        with self._lock:
            self._db.commit()
            self._written = time.monotonic()

    def finish(self, done: dict, *writers) -> None:
        """Writes the list and the search. done: what makes the copy count as finished, or nothing.

        The pages say so already, but the disk hears it only when all of them are written: a full disk or a shutdown must not leave a copy
        "finished" without them.
        """
        before = {key: self.about[key] for key in done}
        self.about.update(done)
        try:
            for write_one in writers:
                write_one(self)
        except BaseException:
            self.about.update(before)
            raise
        with self._lock:            # the window may have asked for replies meanwhile, and then nothing is finished
            if self.about["listed"]:
                self.set(**done)
            else:
                self.about.update(before)

    def close(self) -> None:
        with self._writing, self._lock:         # what is being written is finished first
            if self._db:
                self._db.commit()
                self._db.close()
                self._db = None

    def _do(self, sql: str, *values) -> None:
        """Written to the disk about once a second. What a power cut takes away is simply fetched again."""
        with self._lock:
            self._db.execute(sql, values)
            if time.monotonic() - self._written > 1:
                self.commit()

    def _ask(self, sql: str, *values) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    # Topics

    def topics(self, where: str = "1") -> list[sqlite3.Row]:
        """Everything but the words, in the order in which the forum listed them."""
        return self._ask("SELECT id, title, folder, author, created, section, posts, coalesce(kept, posts) AS kept, last_post, replies, todo, read, gone, done, missing_posts, "
                         f"(SELECT count(*) FROM files WHERE topic = topics.id AND kind = 'picture' AND file IS NOT NULL) AS pictures FROM topics WHERE {where} ORDER BY place")

    def topic(self, id: int) -> sqlite3.Row:
        return self.topics(f"id = {id:d}")[0]

    def folder_of(self, id: int) -> Path:
        return self.folder / "topics" / self._ask("SELECT folder FROM topics WHERE id = ?", id)[0]["folder"]

    def page_of(self, id: int) -> str:
        """The folder with the page of a topic, or "" while there is none."""
        rows = self._ask("SELECT folder FROM topics WHERE id = ? AND (read OR gone)", id)
        return rows[0]["folder"] if rows else ""

    def page_links(self, topic: int, linked: dict[int, str]) -> None:
        """Notes where the page of a topic points for each other topic that it links to."""
        with self._lock:
            self._do("DELETE FROM links WHERE topic = ?", topic)
            for target, folder in linked.items():
                self._do("INSERT INTO links VALUES (?, ?, ?)", topic, target, folder)

    def outdated_pages(self) -> list[int]:
        """Topics whose page points elsewhere than it would now: a topic that it links to has got its page, or another folder, or lost it."""
        return [r["topic"] for r in self._ask("SELECT DISTINCT l.topic FROM links l JOIN topics s ON s.id = l.topic AND s.read JOIN topics t ON t.id = l.target "
                                              "WHERE l.folder != CASE WHEN t.read OR t.gone THEN t.folder ELSE '' END")]

    def set_topics(self, found: Iterable[TopicInfo], with_replies: bool | None = None) -> None:
        """Takes over a new list. Topics that are no longer on it stay saved. With it the copy is not finished any more.

        with_replies: whether the list was made with them. If they were asked for while it was made, the copy still counts as not listed.
        """
        with self._lock:
            known = {t["id"]: t for t in self._ask("SELECT * FROM topics")}
            for place, f in enumerate(found, len(known)):
                old, replies = known.get(f.id), json.dumps(f.replies) if f.replies else ""
                if not old:
                    self._db.execute("INSERT INTO topics (id, place, title, folder, created, section, posts, last_post, replies) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                     (f.id, place, f.title, folder_name(f.title, f.id), f.created, f.section, len(f.replies) or f.posts, f.last_post, replies))
                    continue
                # A list of links does not say whether there is something new, so those topics are read again. A person's own topics too:
                # the numbers do not show that a text was corrected. A section or tag can have thousands, so there only what changed.
                same = replies == old["replies"] if replies else self.about["kind"] != "person" and f.last_post and (f.last_post, f.posts, "") == (old["last_post"], old["posts"], old["replies"])
                self._db.execute("UPDATE topics SET todo = ?, replies = ? WHERE id = ?", (old["todo"] or not old["read"] or not same, replies, f.id))
            complete = with_replies is None or with_replies == self.about["replies"]
            # In one commit with the list: never a new list next to an old "finished", and a waiting update counts as begun.
            self.set(listed=now() if complete else None, finished=None, update=False)

    def topic_read(self, topic: Topic, words_of: Callable[[Topic], str]) -> None:
        """Stores the text of a topic. words_of: gives the plain text of its posts, for the search. It stays to do until its page is written.

        Posts that the earlier copy has and the forum no longer shows stay in it, marked "gone": the forum is closing, and this may be the only copy left.
        So do earlier texts of which the forum now shows only a notice.
        """
        said = topic.data.get("posts_count") or len(topic.posts)        # the forum's own number, to compare with its lists
        try:
            earlier = self.load(topic.id).posts
            whole = {p["id"]: p for p in earlier if not withheld(p)}
            topic.posts[:] = [{**whole[p["id"]], "gone": True} if withheld(p) and p["id"] in whole else p for p in topic.posts]
            ids = {p["id"] for p in topic.posts}    # not by number: after a merge another post can have it
            topic.posts.extend([{**p, "gone": True} for p in earlier if p["id"] not in ids])
            topic.posts.sort(key=lambda p: p["post_number"])        # of two with one number, the forum's own comes first
        except (FileNotFoundError, EOFError, ValueError, gzip.BadGzipFile, zlib.error):
            pass            # there is no earlier copy, or a broken one; anything else, such as a locked file, stops the work
        write(self.folder / "data" / "topics" / f"{topic.id}.json.gz", gzip.compress(json.dumps(topic.data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6))
        old = self._ask("SELECT title, folder, replies FROM topics WHERE id = ?", topic.id)[0]
        folder = old["folder"] if old["title"] else folder_name(topic.title, topic.id)      # the link alone did not tell the title
        self._do("UPDATE topics SET title = ?, folder = ?, author = ?, created = ?, section = ?, posts = ?, kept = ?, last_post = ?, missing_posts = ?, words = ?, "
                 "read = 1, gone = 0, done = 0 WHERE id = ?",
                 topic.title, folder, topic.posts[0]["username"] if topic.posts and not old["replies"] else "", topic.data.get("created_at") or "", topic.data.get("category_id") or 0,
                 said, len(topic.posts), topic.data.get("last_posted_at") or "", topic.missing_posts, gzip.compress(words_of(topic).encode("utf-8"), 6), topic.id)

    def topic_written(self, id: int) -> None:
        self._do("UPDATE topics SET todo = 0 WHERE id = ?", id)

    def topic_failed(self, id: int, page_there: bool) -> None:
        """To do again. Without a page it does not count as read, so that the list does not link to nothing."""
        self._do("UPDATE topics SET todo = 1, gone = 0, read = read AND ? WHERE id = ?", page_there, id)

    def topic_gone(self, id: int) -> None:
        self._do("UPDATE topics SET todo = 0, gone = 1 WHERE id = ?", id)

    def topic_done(self, id: int) -> None:
        self._do("UPDATE topics SET done = 1 WHERE id = ?", id)

    def load(self, id: int) -> Topic:
        return Topic(json.loads(gzip.decompress((self.folder / "data" / "topics" / f"{id}.json.gz").read_bytes())))

    def words(self) -> Iterator[tuple[int, str]]:
        for id in [r["id"] for r in self._ask("SELECT id FROM topics WHERE read ORDER BY place")]:
            yield id, gzip.decompress(self._ask("SELECT words FROM topics WHERE id = ?", id)[0]["words"]).decode("utf-8")

    # Pictures and other files

    def files(self, topic: int) -> dict[str, sqlite3.Row]:
        """What happened to each file of a topic, by its address."""
        return {r["url"]: r for r in self._ask("SELECT * FROM files WHERE topic = ?", topic)}

    def file_stored(self, topic: int, f: File, name: str, full_size_error: int = 0) -> None:
        self._do("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?)", topic, f.url, f.kind, name, full_size_error)

    def file_lost(self, topic: int, f: File, error: int) -> None:
        self._do("INSERT OR REPLACE INTO files VALUES (?, ?, ?, NULL, ?)", topic, f.url, f.kind, error)

    def forget_failures(self, topic: int, shown: set[str]) -> None:
        """What the posts of a topic no longer show was not lost. What was downloaded stays."""
        for url, r in self.files(topic).items():
            if url not in shown and r["error"]:
                if r["file"]:           # the small version stays, and nobody asks for the full size any more
                    self._do("UPDATE files SET error = ? WHERE topic = ? AND url = ?", UNSHOWN, topic, url)
                else:
                    self._do("DELETE FROM files WHERE topic = ? AND url = ?", topic, url)

    def ask_again(self) -> None:
        """For an update: what was not at its address may be there now, for example after the forum has moved its files."""
        with self._lock:
            self._db.execute("UPDATE topics SET done = 0 WHERE id IN (SELECT topic FROM files WHERE error IN (404, 410))")
            self._db.execute("UPDATE files SET error = 599 WHERE error IN (404, 410)")       # no answer yet: worth another try

    def copy_of(self, url: str) -> Path | None:
        """A file that is already here because another topic shows it too."""
        for r in self._ask("SELECT t.folder, f.file FROM files f JOIN topics t ON t.id = f.topic WHERE f.url = ? AND f.file IS NOT NULL AND NOT f.error", url):
            path = self.folder / "topics" / r["folder"] / r["file"]
            if path.exists():
                return path
        return None

    @staticmethod
    def settled(r: sqlite3.Row) -> bool:
        """There is nothing more to be had for this file."""
        return r["error"] in SETTLED or (r["file"] is not None and not r["error"])

    def files_of_done_topics(self) -> int:
        return self._ask("SELECT count(*) AS n FROM files f JOIN topics t ON t.id = f.topic WHERE t.done AND NOT t.todo AND f.kind != 'emoji'")[0]["n"]

    # Counting

    def counts(self) -> dict[str, int]:
        """posts and replies: those that are saved. unread: topics that the forum has but whose newest text is not here (it could not be read, or not yet). lost: pictures and files that are not here. Of these, deleted: gone for good; left_out: too big or risky. unreached: worth another try, also where only the small version is here. small: only the small version is here, and asking again would not help. all_small: also those that are worth another try."""
        t = self._ask("SELECT count(*) AS topics, total(read) AS read, total(gone AND NOT read) AS gone, total(NOT gone AND (NOT read OR todo)) AS unread, total(CASE WHEN read THEN coalesce(kept, posts) END) AS posts, total(read AND replies != '') AS answered, total(CASE WHEN read AND replies != '' THEN coalesce(kept, posts) END) AS replies, total(missing_posts) AS missing_posts FROM topics")[0]
        f = self._ask(f"SELECT total(file IS NOT NULL AND kind = 'picture') AS pictures, total(file IS NULL) AS lost, total(file IS NOT NULL AND error IN {SETTLED} AND error != {UNSHOWN}) AS small, total(file IS NOT NULL AND error AND error != {UNSHOWN}) AS all_small, total(error IN (404, 410) AND file IS NULL) AS deleted, "
                      f"total(error IN (413, 415) AND file IS NULL) AS left_out, total(error != 0 AND error NOT IN {SETTLED}) AS unreached FROM files WHERE kind != 'emoji'")[0]
        return {k: int(r[k]) for r in (t, f) for k in r.keys()}


def withheld(post: dict) -> bool:
    """Whether the forum shows only a short notice: the author took the text back, or it is hidden after complaints."""
    return bool(post.get("user_deleted") or post.get("cooked_hidden"))


def folder_name(title: str, id: int) -> str:
    return f"{clean(title, 45)} {id}".strip()


class Library:
    """Everything that is saved, the newest first. New things go into the first folder; the others were used before."""

    def __init__(self, root: Path, *earlier: Path):
        self.root, self.all = root, []
        self.lock = threading.RLock()       # held while something is taken off the list and closed, and while the overview is written from it
        for database in (d for r in dict.fromkeys((root, *earlier)) for d in r.glob("*/data/save.db")):
            try:
                saved = Saved(database.parent.parent)
            except (sqlite3.Error, OSError, ValueError):
                continue
            try:
                saved.link, saved.about["title"], saved.about["created"]
                self.all.append(saved)
            except KeyError:                        # not one of ours
                saved.close()
        self.all.sort(key=lambda s: s.about["created"], reverse=True)

    def find(self, link: Link) -> Saved | None:
        same = lambda other: (link.kind, link.base) == (other.kind, other.base) and (link.name.lower() == other.name.lower() if link.kind == "person" else link == other)
        return next((s for s in self.all if same(s.link)), None)

    def add(self, forum_title: str, link: Link, title: str, replies: bool = False) -> Saved:
        """A folder for something new, or the one that already holds the same thing."""
        saved = self.find(link)
        if saved:
            if replies and not saved.about["replies"]:
                # The list has to be made again. For a finished copy that is an update, and it stays finished until the new list is there.
                saved.set(replies=True, **({} if saved.about["finished"] else {"listed": None}))
            return saved
        name = f"{clean(title, 45) or link.kind} ({clean(urlsplit(link.base).hostname, 30)})"
        folder, n = self.root / name, 1
        while folder.exists():
            n += 1
            folder = self.root / f"{name} {n}"
        saved = Saved(folder)
        saved.set(version=1, forum=link.base, forum_title=forum_title, kind=link.kind, id=link.id, name=link.name, ids=list(link.topics), title=title, replies=replies,
                  created=now(), listed=None, finished=None, updated=None)
        self.all.insert(0, saved)
        return saved

    def close(self) -> None:
        for s in self.all:
            s.close()
