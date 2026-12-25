import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fake import PNG, Forum as Pretend, Reply, dead_address, error, img, with_pictures
from forumkeeper import keeper as module
from forumkeeper.forum import Problem
from forumkeeper.keeper import Keeper
from forumkeeper.links import Link
from forumkeeper.saved import Library, Saved
from forumkeeper.web import CannotWrite, Web, WebError


def wait(until, seconds=15):
    end = time.time() + seconds
    while not until():
        if time.time() > end:
            raise AssertionError("waited too long")
        time.sleep(0.01)


class Keeping(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.keeper = None
        self.addCleanup(lambda: self.keeper and self.keeper.close())

    def begin(self, *pretend):
        servers = [p.start() for p in pretend]
        for s in servers:
            self.addCleanup(s.close)
        patch = mock.patch.dict(module.FORUMS, {s.address: f"Game {n}" for n, s in enumerate(servers, 1)}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.addresses = [s.address for s in servers]
        self.open()

    def open(self):
        if self.keeper:
            self.keeper.close()
        self.keeper = Keeper(Library(self.root), Web(page_gap=0, file_gap=0, backoff=0.005))
        self.keeper.look_again = 0.02

    def find(self, typed):
        search = self.keeper.search(typed)
        wait(lambda: not search.running)
        self.assertIsNone(search.crash)
        return search

    def test_opens_even_when_a_copy_cannot_be_written_to(self):
        self.begin(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        self.keeper.close()
        library = Library(self.root)
        library.add("Tank Forum", Link(self.addresses[0], "section", 5, "g"), "Ground")     # as a full disk left it: not finished, not paused
        library.close()
        connect = sqlite3.connect

        class Full(sqlite3.Connection):
            def executemany(self, *a):
                raise sqlite3.OperationalError("database or disk is full")
        with mock.patch("sqlite3.connect", lambda *a, **k: connect(*a, factory=Full, **k)):
            self.open()
            [saved] = self.keeper.library.all
            for _ in range(2):              # and so does "Try again" while there is still no room
                self.assertEqual(self.keeper.state(saved), "trouble")
                self.assertIsInstance(self.keeper.troubles[saved.folder], CannotWrite)
                self.keeper.start(saved)
        self.open()                         # after room was made
        [saved] = self.keeper.library.all
        wait(lambda: self.keeper.state(saved) == "done")

    def test_a_name_is_looked_up_on_every_forum(self):
        self.begin(Pretend().topic(1, "Mine", 3, author="Ninja27").topic(2, "Mine too", 1, author="Ninja27").topic(3, "Other", 5, author="bob"), Pretend(), Pretend().topic(9, "Elsewhere", 1, author="ninja27"))
        s = self.find("Ninja27")
        self.assertEqual(sorted((f.forum_name, f.title, f.topics, f.posts, f.replies) for f in s.found), [("Game 1", "Ninja27", 2, 4, (2, 1)), ("Game 3", "ninja27", 1, 1, (0, 0))])
        self.assertEqual(s.problems, [("Game 2", Problem.NO_SUCH_PERSON)])
        self.assertEqual(len(next(f for f in s.found if f.topics == 2).newest), 2)

    def test_links(self):
        self.begin(Pretend(tags=["usa", "germany"]).topic(1, "First", 30, author="bob").topic(2, "Second", 1))
        base = self.addresses[0]
        f = self.find(base + "/t/first/1").found[0]
        self.assertEqual((f.title, f.author, f.posts), ("First", "bob", 30))
        s = self.find(f"{base}/t/first/1 {base}/t/second/2 {base}/u/bob")
        self.assertEqual((s.found[0].topics, s.left_out), (2, 1))
        f = self.find(base + "/c/suggestions/ground/5").found[0]
        self.assertEqual((f.title, f.topics, f.posts, f.tags), ("Suggestions › Ground", 2, 31, ["usa", "germany"]))
        f = self.find(base + "/tags/c/suggestions/ground/5/usa").found[0]
        self.assertEqual((f.title, f.topics), ("Suggestions › Ground › usa", 2))

    def test_explains_why_there_is_nothing(self):
        self.begin(Pretend().topic(1, "First", 1))
        base = self.addresses[0]
        for typed, problem in ((base + "/t/99", Problem.NOT_FOUND), (base + "/u/nobody", Problem.NO_SUCH_PERSON), (base + "/c/99", Problem.NOT_FOUND), (dead_address() + "/t/5", Problem.NO_ANSWER)):
            s = self.find(typed)
            self.assertEqual((s.found, [p for _, p in s.problems]), ([], [problem]), typed)
        s = self.find(base + "/latest")
        self.assertEqual((s.what.kind, s.found, s.problems), ("forum", [], []))
        self.assertIsNone(self.find("https://").what)

    def test_saves_one_after_the_other(self):
        self.begin(with_pictures().topic(1, "First", 2, author="bob").topic(2, "Second", 3))
        base = self.addresses[0]
        a = self.keeper.save(self.find(base + "/t/1").found[0], "First")
        b = self.keeper.save(self.find("bob").found[0], "bob", replies=True)
        self.assertIn(self.keeper.state(b), ("waiting", "saving"))
        wait(lambda: self.keeper.state(b) == "done")
        self.assertEqual(self.keeper.state(a), "done")
        self.assertEqual((b.counts()["read"], b.counts()["replies"]), (2, 2))
        overview = (self.root / "index.html").read_text(encoding="utf-8")
        self.assertIn("First", overview)
        self.assertIn("bob", overview)

    def slow(self):
        pretend = Pretend()
        for i in range(1, 41):
            pretend.topic(i, f"t{i}", 1, author="bob")
        pretend.first = lambda p: time.sleep(0.03) if p.startswith("/t/") else None
        self.begin(pretend)
        saved = self.keeper.save(self.find("bob").found[0], "bob")
        wait(lambda: self.keeper.progress().topics > 3)
        return saved

    def test_a_pause_stops_the_work_even_when_it_cannot_be_written_down(self):
        saved = self.slow()
        with mock.patch.object(saved, "set", side_effect=sqlite3.OperationalError("database or disk is full")), self.assertRaises(sqlite3.OperationalError):
            self.keeper.pause(saved)
        wait(lambda: not self.keeper.now, 5)
        self.assertLess(saved.counts()["read"], saved.counts()["topics"])

    def test_a_pause_stays_and_closing_does_not(self):
        saved = self.slow()
        self.keeper.pause(saved)
        wait(lambda: self.keeper.state(saved) == "paused")
        self.open()
        saved = self.keeper.library.all[0]
        self.assertEqual(self.keeper.state(saved), "paused")
        self.keeper.start(saved)
        wait(lambda: self.keeper.progress().topics > 6)
        self.open()                                     # closed in the middle of the work: goes on by itself
        saved = self.keeper.library.all[0]
        wait(lambda: self.keeper.state(saved) == "done")
        self.assertEqual(saved.counts()["read"], 40)

    def test_says_why_it_stopped(self):
        self.begin(Pretend().topic(1, "First", 1))
        found = self.find(self.addresses[0] + "/t/1").found[0]
        with mock.patch("forumkeeper.saved.write", side_effect=OSError(28, "No space left on device")):
            saved = self.keeper.save(found, "First")
            wait(lambda: self.keeper.state(saved) == "trouble")
        self.assertIsInstance(self.keeper.troubles[saved.folder], CannotWrite)
        self.keeper.start(saved)
        wait(lambda: self.keeper.state(saved) == "done")

    def test_things_saved_in_an_earlier_folder_stay_in_the_list(self):
        self.begin(Pretend().topic(1, "First", 1))
        saved = self.keeper.save(self.find(self.addresses[0] + "/t/1").found[0], "First")
        wait(lambda: self.keeper.state(saved) == "done")
        self.keeper.close()
        self.keeper = Keeper(Library(self.root / "new", self.root), Web(page_gap=0))
        self.assertEqual([s.about["title"] for s in self.keeper.library.all], ["First"])

    def save_topics(self, *ids):
        """Saves these topics of the first forum, and waits."""
        saved = [self.keeper.save(self.find(f"{self.addresses[0]}/t/{i}").found[0], f"Topic {i}") for i in ids]
        wait(lambda: all(self.keeper.state(s) == "done" for s in saved), 5)
        return saved

    @staticmethod
    def slow_bin(folder):
        time.sleep(1)               # as with a big folder
        shutil.rmtree(folder)
        return True

    def test_the_work_goes_on_while_something_is_moved_to_the_recycle_bin(self):
        pretend = Pretend().topic(1, "a", 1).topic(2, "b", 1).topic(3, "c", 1)
        pretend.first = lambda p: time.sleep(0.2) if p.startswith("/t/2.") else None
        self.begin(pretend)
        a, = self.save_topics(1)
        b, c = [self.keeper.save(self.find(f"{self.addresses[0]}/t/{i}").found[0], f"Topic {i}") for i in (2, 3)]
        with mock.patch("forumkeeper.system.recycle", self.slow_bin):       # the second save ends meanwhile
            self.assertTrue(self.keeper.remove(a))
        wait(lambda: self.keeper.state(b) == self.keeper.state(c) == "done", 5)
        self.assertNotIn(a, self.keeper.library.all)

    def test_removing_waits_while_the_overview_is_written(self):
        self.begin(Pretend().topic(1, "a", 1).topic(2, "b", 1))
        a, = self.save_topics(1)
        counts, reading = Saved.counts, threading.Event()

        def slow(saved):
            if saved is a:
                reading.set()
                time.sleep(0.5)
            return counts(saved)
        with mock.patch.object(Saved, "counts", slow), mock.patch("forumkeeper.system.recycle", self.slow_bin):
            b = self.keeper.save(self.find(self.addresses[0] + "/t/2").found[0], "Topic 2")
            self.assertTrue(reading.wait(5))                # the list of everything saved is being written
            self.assertTrue(self.keeper.remove(a))
            wait(lambda: self.keeper.now is None, 5)
        self.assertEqual(self.keeper.state(b), "done")
        self.assertNotIn("Topic 1", (self.root / "index.html").read_text(encoding="utf-8"))

    def test_what_could_not_go_to_the_recycle_bin_keeps_its_place(self):
        self.begin(Pretend().topic(1, "a", 1).topic(2, "b", 1).topic(3, "c", 1))
        a, b, c = self.save_topics(1, 2, 3)
        with mock.patch("forumkeeper.system.recycle", return_value=False):
            self.assertFalse(self.keeper.remove(b))
        self.assertEqual([s.about["title"] for s in self.keeper.library.all], ["Topic 3", "Topic 2", "Topic 1"])
        self.assertIs(self.keeper.library.all[1], b)            # the window holds on to this very object
        self.assertEqual(b.counts()["read"], 1)                 # and it can still be used
        self.keeper.start(b, update=True)
        wait(lambda: self.keeper.state(b) == "done")

    def test_a_copy_that_lost_its_database_on_the_way_to_the_recycle_bin_is_not_listed_again(self):
        self.begin(Pretend().topic(1, "a", 1))
        a, = self.save_topics(1)

        def half(folder):
            (folder / "data" / "save.db").unlink()
            return False
        with mock.patch("forumkeeper.system.recycle", half):
            self.assertFalse(self.keeper.remove(a))
        self.assertEqual(self.keeper.library.all, [])

    def test_the_work_goes_on_after_any_kind_of_failure(self):
        self.begin(Pretend().topic(1, "a", 1).topic(2, "b", 1))
        found = [self.find(f"{self.addresses[0]}/t/{i}").found[0] for i in (1, 2)]
        calls = []

        def odd_once(library):
            calls.append(library)
            if len(calls) == 1:
                raise RuntimeError("a fault in the program")
        with mock.patch("forumkeeper.pages.write_overview", odd_once):
            a, b = [self.keeper.save(f, "x") for f in found]
            wait(lambda: self.keeper.state(b) == "done", 5)
        self.assertIsInstance(self.keeper.troubles[a.folder], RuntimeError)

    def test_a_card_that_could_not_be_counted_to_the_end_does_not_stay(self):
        pretend = Pretend(page_size=2)
        for i in range(1, 6):
            pretend.topic(i, f"t{i}", 1)
        self.begin(pretend)
        base = self.addresses[0]
        pretend.first = lambda p: error(500) if "page=1" in p else None
        for typed in ("ninja", base + "/tag/usa"):
            search = self.find(typed)
            self.assertEqual((search.found, [p for _, p in search.problems]), ([], [Problem.TROUBLE]), typed)
        pretend.topic(6, "Not mine", 3, author="bob")
        pretend.first = lambda p: error(500) if p.startswith("/user_actions") else None     # the own topics are all counted
        search = self.find("ninja")
        self.assertEqual((search.found, [p for _, p in search.problems]), ([], [Problem.TROUBLE]))

    def test_a_search_that_was_given_up_hangs_up_and_says_nothing(self):
        self.begin(Pretend().topic(1, "a", 1))
        for error in (lambda url: WebError(404, url), lambda url: AttributeError("the line was cut")):
            searches, ready, told = [], threading.Event(), []

            def torn(url, retries, stop):
                ready.wait(5)
                searches[0].cancel()
                raise error(url)
            with mock.patch.object(self.keeper.web, "page", torn), mock.patch.object(self.keeper.web, "hang_up", lambda stop: told.append(stop.is_set())):
                searches.append(self.keeper.search(self.addresses[0] + "/t/1"))
                ready.set()
                wait(lambda: not searches[0].running, 5)
            self.assertEqual((searches[0].problems, searches[0].crash, told), ([], None, [True]))

    def test_an_update_that_did_not_happen_does_not_count_as_saved_today(self):
        pretend = Pretend().topic(1, "First", 1, author="bob")
        self.begin(pretend)
        saved, old = self.keeper.save(self.find("bob").found[0], "bob"), "2026-01-01T00:00:00+00:00"
        wait(lambda: self.keeper.state(saved) == "done")
        saved.set(listed=old, finished=old, updated=old)
        pretend.topic(2, "New", 1, author="bob")
        pretend.first = lambda p: Reply("<html>Just a moment...</html>", 403, "text/html") if p.startswith("/topics/created-by/") else None
        for update in (True, False):                # [Update], then [Try again] while the site still keeps programs out
            self.keeper.start(saved, update=update)
            wait(lambda: self.keeper.state(saved) == "trouble")
            self.assertEqual((saved.about["finished"], saved.about["updated"]), (old, old))
        pretend.first = lambda p: None
        self.keeper.start(saved)                    # [Try again] later
        wait(lambda: self.keeper.state(saved) == "done")
        self.assertEqual(saved.counts()["read"], 2)             # new posts, not only a new date
        self.assertGreater(saved.about["updated"], old)

    def with_and_without_replies(self):
        """A person with one topic of their own and two replies in the topic of somebody else."""
        pretend = Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 3, author="bob")
        self.begin(pretend)
        return pretend, self.find("ninja").found[0]

    def done_with(self, saved):
        wait(lambda: self.keeper.state(saved) == "done")
        return saved.about["replies"], saved.counts()["topics"], saved.counts()["replies"]

    def test_replies_can_be_added_to_what_was_saved_without_them(self):
        pretend, found = self.with_and_without_replies()
        saved = self.keeper.save(found, "ninja")
        self.assertEqual(self.done_with(saved), (False, 1, 0))
        self.assertIs(self.keeper.save(found, "ninja", True), saved)
        self.assertEqual(self.done_with(saved), (True, 2, 2))
        self.keeper.save(found, "ninja", False)                 # nothing is taken away
        self.assertEqual(self.done_with(saved), (True, 2, 2))

    def test_replies_can_be_added_to_a_paused_copy(self):
        pretend, found = self.with_and_without_replies()
        release = threading.Event()
        pretend.first = lambda p: release.wait(10) and None if p.startswith("/t/1.json") else None
        saved = self.keeper.save(found, "ninja")
        wait(lambda: saved.about["listed"])
        self.keeper.pause(saved)
        wait(lambda: self.keeper.state(saved) == "paused")
        release.set()
        self.keeper.save(found, "ninja", True)
        self.assertEqual(self.done_with(saved), (True, 2, 2))

    def add_replies_during_the_request_for(self, address):
        pretend, found = self.with_and_without_replies()
        asked, release = threading.Event(), threading.Event()

        def hold(path):
            if path.startswith(address):
                asked.set()
                release.wait(10)
        pretend.first = hold
        saved = self.keeper.save(found, "ninja")
        self.assertTrue(asked.wait(10))
        self.keeper.save(found, "ninja", True)
        release.set()
        self.assertEqual(self.done_with(saved), (True, 2, 2))
        self.assertTrue(saved.about["updated"])

    def test_replies_asked_for_while_the_list_is_made_come_too(self):
        self.add_replies_during_the_request_for("/topics/created-by/")

    def test_replies_asked_for_while_the_texts_are_saved_come_too(self):
        self.add_replies_during_the_request_for("/t/1.json")

    def test_adding_replies_to_a_finished_copy_is_an_update_that_keeps_it_finished_until_the_new_list_is_there(self):
        pretend, found = self.with_and_without_replies()
        pretend.topic(1, "Mine", 1, text=lambda n: img("/img/a.png"))
        pretend.first = lambda p: error(404) if p == "/img/a.png" else None
        saved = self.keeper.save(found, "ninja")
        self.assertEqual(self.done_with(saved), (False, 1, 0))
        before = [saved.about[key] for key in ("finished", "listed", "updated")]
        pretend.first = lambda p: error(500) if p.startswith("/user_actions") else None
        self.keeper.save(found, "ninja", True)
        wait(lambda: self.keeper.state(saved) == "trouble")
        self.assertEqual([saved.about[key] for key in ("finished", "listed", "updated")], before)
        pretend.first = lambda p: Reply(PNG, kind="image/png") if p == "/img/a.png" else None
        self.keeper.start(saved)                # [Try again]
        self.assertEqual(self.done_with(saved), (True, 2, 2))
        self.assertEqual((saved.counts()["pictures"], saved.counts()["lost"]), (1, 0))

    def add_replies_to_a_finished_copy_while(self, start_holding):
        """start_holding(hold) makes the update call hold() at one of its steps."""
        pretend, found = self.with_and_without_replies()
        saved = self.keeper.save(found, "ninja")
        self.done_with(saved)
        asked, release = threading.Event(), threading.Event()

        def hold():
            if not asked.is_set():
                asked.set()
                release.wait(10)
        with start_holding(pretend, hold):
            self.keeper.start(saved, update=True)
            self.assertTrue(asked.wait(10))
            self.keeper.save(found, "ninja", True)
            release.set()
            self.assertEqual(self.done_with(saved), (True, 2, 2))

    def test_replies_asked_for_while_a_finished_copy_makes_its_list_come_too(self):
        def holding(pretend, hold):
            return mock.patch.object(pretend, "first", lambda p: hold() if p.startswith("/topics/created-by/") else None)
        self.add_replies_to_a_finished_copy_while(holding)

    def test_replies_asked_for_while_the_last_of_an_update_is_written_come_too(self):
        def holding(pretend, hold):
            write = module.pages.write_search
            return mock.patch.object(module.pages, "write_search", lambda saved: (hold(), write(saved)))
        self.add_replies_to_a_finished_copy_while(holding)

    def held_list(self, pretend, of):
        asked = threading.Event()

        def hold(path):
            if path.startswith(f"/topics/created-by/{of}"):
                asked.set()
                return Reply(b"x" * 100, hang=True)
        pretend.first = hold
        return asked

    def test_a_paused_update_says_so_and_goes_on_as_an_update(self):
        pretend = Pretend().topic(1, "Of bob", 1, author="bob")
        self.begin(pretend)
        saved = self.keeper.save(self.find("bob").found[0], "bob")
        wait(lambda: self.keeper.state(saved) == "done")
        pretend.topic(2, "New of bob", 1, author="bob")
        asked = self.held_list(pretend, "bob")
        self.keeper.start(saved, update=True)
        self.assertTrue(asked.wait(10))
        self.keeper.pause(saved)
        wait(lambda: not self.keeper.now)
        self.assertEqual(self.keeper.state(saved), "paused")
        self.open()
        [saved] = self.keeper.library.all
        self.assertEqual(self.keeper.state(saved), "paused")
        pretend.first = lambda p: None
        self.keeper.start(saved)                # [Continue]
        wait(lambda: self.keeper.state(saved) == "done")
        self.assertEqual(saved.counts()["read"], 2)

    def test_an_update_asked_of_what_is_waiting_makes_it_an_update(self):
        pretend = Pretend().topic(1, "Of bob", 1, author="bob").topic(2, "Of ann", 1, author="ann")
        self.begin(pretend)
        bob, ann = [self.keeper.save(self.find(name).found[0], name) for name in ("bob", "ann")]
        wait(lambda: all(self.keeper.state(s) == "done" for s in (bob, ann)))
        pretend.topic(3, "New of ann", 1, author="ann")
        asked = self.held_list(pretend, "bob")
        self.keeper.start(bob, update=True)
        self.assertTrue(asked.wait(10))
        self.keeper.start(ann)                  # waits, without looking for anything new
        self.keeper.start(ann, update=True)
        pretend.first = lambda p: None
        self.keeper.pause(bob)
        wait(lambda: self.keeper.state(ann) == "done")
        self.assertEqual(ann.counts()["read"], 2)

    def updates_cut_short(self, pause=False):
        """Two copies, each with something new on the forum. Both updates are asked for; the program is closed while the first makes its list."""
        pretend = Pretend().topic(1, "Of bob", 1, author="bob").topic(2, "Of ann", 1, author="ann")
        self.begin(pretend)
        copies = [self.keeper.save(self.find(name).found[0], name) for name in ("bob", "ann")]
        wait(lambda: all(self.keeper.state(s) == "done" for s in copies))
        pretend.topic(3, "New of bob", 1, author="bob").topic(4, "New of ann", 1, author="ann")
        asked = threading.Event()

        def hold(path):
            if path.startswith("/topics/created-by/bob"):
                asked.set()
                return Reply(b"x" * 100, hang=True)
        pretend.first = hold
        for saved in copies:
            self.keeper.start(saved, update=True)
        self.assertTrue(asked.wait(10))
        if pause:
            self.keeper.pause(copies[0])
        self.keeper.close()
        pretend.first = lambda p: None
        self.open()
        return {s.about["title"]: s for s in self.keeper.library.all}

    def test_updates_that_were_waiting_or_making_their_list_go_on_after_the_program_was_closed(self):
        copies = self.updates_cut_short()
        wait(lambda: all(s.counts()["read"] == 2 and self.keeper.state(s) == "done" for s in copies.values()))
        self.open()                             # and once done they are not done again
        self.assertEqual([self.keeper.state(s) for s in self.keeper.library.all], ["done", "done"])

    def test_a_paused_update_does_not_start_by_itself(self):
        copies = self.updates_cut_short(pause=True)
        wait(lambda: copies["ann"].counts()["read"] == 2 and self.keeper.state(copies["ann"]) == "done")
        self.assertEqual((self.keeper.state(copies["bob"]), copies["bob"].counts()["read"]), ("paused", 1))


if __name__ == "__main__":
    unittest.main()
