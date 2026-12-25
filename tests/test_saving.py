import gzip
import html
import http.client
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from collections import Counter
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from fake import PNG, Forum as Pretend, Reply, error, img, with_pictures
from forumkeeper import pages, savejob, web as webmod
from forumkeeper.forum import ForumError, Problem, TopicInfo
from forumkeeper.links import Link
from forumkeeper.saved import Library, Saved
from forumkeeper.savejob import SaveJob
from forumkeeper.web import CannotWrite, Stopped, Web, WebError


class Saving(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.web = Web(page_gap=0, file_gap=0, backoff=0.005)
        self.library = Library(self.root)
        self.addCleanup(lambda: self.library.close())

    def start(self, pretend):
        self.pretend, self.server = pretend, pretend.start()
        self.addCleanup(self.server.close)

    def create(self, kind, id=0, name="", title="Things", replies=False, topics=None):
        return self.library.add("Tank Forum", Link(self.server.address, kind, id, name, topics or ((id,) if kind == "topic" else ())), title, replies)

    def again(self, saved):
        """What a new start of the program finds on the disk."""
        self.library.close()
        self.library = Library(self.root)
        return next(s for s in self.library.all if s.folder == saved.folder)

    def run_job(self, saved, update=False, **settings):
        self.job = SaveJob(self.web, saved)
        self.job.look_again = 0.02
        self.job.__dict__.update(settings)
        self.job.run(update)

    def counts(self, saved, *names):
        c = saved.counts()
        return tuple(c[n] for n in names)

    def page(self, saved, topic):
        return (saved.folder_of(topic) / "index.html").read_text(encoding="utf-8")

    def index(self, saved):
        return (saved.folder / "index.html").read_text(encoding="utf-8")

    def in_folder(self, saved, topic):
        return sorted(p.relative_to(saved.folder_of(topic)).as_posix() for p in saved.folder_of(topic).rglob("*") if p.is_file())

    def test_saves_a_section_with_its_pictures(self):
        self.start(with_pictures().topic(1, "First", 3, text=lambda n: img("/img/a.png") + img("/img/b.png") if n == 1 else "<p>words</p>").topic(2, "Second", 25))
        saved = self.create("section", 5, title="Ground")
        self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "read", "topics", "posts", "pictures", "lost"), (2, 2, 28, 2, 0))
        self.assertTrue(saved.folder.name.startswith("Ground ("))
        self.assertEqual(saved.folder_of(1).name, "First 1")
        self.assertEqual(self.in_folder(saved, 1), ["01.png", "02.png", "index.html"])
        self.assertIn('src="01.png"', self.page(saved, 1))
        self.assertIn("post 25 of 2", self.page(saved, 2))
        self.assertIn("First", self.index(saved))
        self.assertIn("Suggestions › Ground", self.page(saved, 1))
        self.assertIn("post 25 of 2", (saved.folder / "data" / "search" / "1.js").read_text(encoding="utf-8"))
        self.assertEqual(list(saved.folder.rglob("*.part")), [])

    def test_a_page_never_loads_anything_from_the_internet(self):
        self.start(with_pictures(lambda p: error(404) if p == "/img/gone.png" else None).topic(
            1, "First </title><script>alert(1)</script>", 2, author='<b>"x"',
            text=lambda n: img("/img/a.png") + img("/img/gone.png") + '<iframe src="https://video.example/1"></iframe><script src="/x.js"></script>'))
        saved = self.create("section", 5, title="<script>alert(2)</script>")
        self.run_job(saved)
        for page in (self.page(saved, 1), self.index(saved)):
            self.assertNotRegex(page, r'<(img|video|audio|source|iframe|link|script)\b[^>]*\b(src|href)="(https?:)?//')
            self.assertEqual(len(re.findall(r"<script\b", page)), 1)        # only our own
            self.assertNotIn("<b>&quot;x", page)
        self.assertEqual(self.counts(saved, "pictures", "lost"), (1, 1))
        self.assertIn("not-saved", self.page(saved, 1))

    def test_goes_on_where_it_stopped(self):
        pretend = with_pictures()
        for i in range(1, 31):
            pretend.topic(i, f"Topic {i}", 2, text=lambda n: img(f"/img/{uuid.uuid4().hex}.png"))
        self.start(pretend)
        saved = self.create("section", 5)
        normal = pretend.first

        def stop_at_the_12th(path):
            if sum(p.startswith("/t/") for p in self.server.paths) >= 12:
                self.job.stop()
            return normal(path)
        pretend.first = stop_at_the_12th
        with self.assertRaises(Stopped):
            self.run_job(saved)
        saved = self.again(saved)
        self.assertIsNone(saved.about["finished"])
        self.assertTrue(5 <= saved.counts()["read"] <= 20)
        self.assertIn("not complete yet", self.index(saved))
        pretend.first = normal
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "pictures", "lost"), (30, 60, 0))
        # Nothing that was finished is asked for again; at most what was on its way when we stopped.
        self.assertIn(sum(p.startswith("/t/") for p in self.server.paths), range(30, 33))
        self.assertIn(sum(p.startswith("/img/") for p in self.server.paths), range(60, 61 + savejob.FILES_AT_ONCE))
        self.assertEqual(sum(p.startswith("/c/") for p in self.server.paths), 1)
        p = self.job.progress()
        self.assertEqual((p.phase, p.topics, p.topics_total, p.pictures, p.pictures_total), ("done", 30, 30, 60, 60))

    def test_survives_a_power_cut(self):
        self.start(with_pictures().topic(1, "First", 2, text=lambda n: img(f"/img/{n}.png")).topic(2, "Second", 2))
        saved = self.create("section", 5)
        self.run_job(saved)
        # What it can leave behind: the last second is not in the database, and a file is only half there.
        saved.close()
        db = sqlite3.connect(saved.folder / "data" / "save.db")
        db.execute("DELETE FROM files WHERE file = '02.png'")
        db.execute("UPDATE topics SET todo = 1, read = 0, done = 0 WHERE id = 2")
        db.execute("UPDATE topics SET done = 0 WHERE id = 1")
        db.execute("UPDATE about SET value = 'null' WHERE name = 'finished'")
        db.commit(), db.close()
        saved = self.again(saved)
        (saved.folder_of(1) / "02.png.part").write_bytes(b"half")
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "pictures", "lost"), (2, 2, 0))
        saved = self.again(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.in_folder(saved, 1), ["01.png", "02.png", "index.html"])

    def test_getting_new_posts_reads_only_what_changed(self):
        self.start(with_pictures().topic(1, "First", 3).topic(2, "Second", 3).topic(3, "Third", 3))
        saved = self.create("section", 5)
        self.run_job(saved)
        before = len(self.server.paths)
        self.pretend.topic(2, "Second, renamed", 4, text=lambda n: f"<p>reply {n}</p>").topic(4, "Fourth", 1)
        folder = saved.folder_of(2)
        saved = self.again(saved)
        self.run_job(saved, update=True)
        self.assertEqual(sorted(p for p in self.server.paths[before:] if p.startswith("/t/")), ["/t/2.json?include_raw=1", "/t/4.json?include_raw=1"])
        self.assertEqual(saved.counts()["read"], 4)
        self.assertEqual(saved.folder_of(2), folder)            # links to it keep working
        self.assertIn("reply 4", self.page(saved, 2))
        self.assertIn("Second, renamed", self.index(saved))
        search = (saved.folder / "data" / "search" / "1.js").read_text(encoding="utf-8")
        self.assertIn("reply 4", search)
        self.assertNotIn("post 1 of 2", search)

    def test_a_topic_that_is_gone_does_not_stop_the_rest_and_stays_saved_if_it_was(self):
        self.start(with_pictures().topic(1, "First", 3).topic(2, "Second", 3).topic(3, "Third", 3))
        self.pretend.first = lambda p: error(404) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone", "topics"), (2, 1, 3))
        self.assertIn("did not show this topic", self.page(saved, 2))      # says so, instead of a link that leads nowhere
        self.pretend.first = lambda p: error(404) if p.startswith("/t/1.json") else None
        self.pretend.topic(1, "First", 9)
        saved = self.again(saved)
        self.run_job(saved, update=True)
        self.assertIn("post 3 of 1", self.page(saved, 1))
        self.assertIn("post 3 of 2", self.page(saved, 2))
        self.assertEqual(self.counts(saved, "read", "gone"), (3, 0))

    def test_pictures_are_downloaded_once_and_stand_in_every_topic(self):
        self.start(with_pictures().topic(1, "First", 3, text=lambda n: img("/img/same.png")).topic(2, "Second", 2, text=lambda n: img("/img/same.png")))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.server.paths.count("/img/same.png"), 1)
        self.assertEqual((self.in_folder(saved, 1), self.in_folder(saved, 2)), (["01.png", "index.html"],) * 2)

    def test_emoji_stay_out_of_the_way(self):
        smile = '<img class="emoji" title=":smile:" alt=":smile:" src="/img/emoji/smile.png?v=12">'
        self.start(with_pictures().topic(1, "First", 2, text=lambda n: smile + img("/img/a.png")))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertEqual(self.in_folder(saved, 1), ["01.png", "emoji/smile.png", "index.html"])
        self.assertIn('src="emoji/smile.png"', self.page(saved, 1))
        self.assertEqual(saved.counts()["pictures"], 1)

    def test_takes_the_small_picture_when_the_full_one_is_gone(self):
        self.start(with_pictures(lambda p: error(404) if p == "/img/big.png" else None)
                   .topic(1, "First", 1, text=lambda n: '<a class="lightbox" href="/img/big.png"><img src="/img/small.png"></a>'))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "pictures", "lost", "small"), (1, 0, 1))
        self.assertIn('src="01.png"', self.page(saved, 1))
        self.assertIn("1 picture only in a small version", self.page(saved, 1))

    def test_gets_the_full_size_later_when_only_the_small_picture_was_there_at_first(self):
        busy = [True]
        self.start(with_pictures(lambda p: (error(503) if busy else Reply(b"GIF89a full", kind="image/gif")) if p == "/img/big" else None)
                   .topic(1, "First", 1, text=lambda n: '<a class="lightbox" href="/img/big"><img src="/img/small.png"></a>'))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertEqual((self.counts(saved, "small", "unreached"), self.in_folder(saved, 1)), ((0, 1), ["01.png", "index.html"]))
        self.run_job(saved, update=True)                # still busy: the small one stays
        self.assertEqual((self.counts(saved, "small", "unreached"), self.in_folder(saved, 1)), ((0, 1), ["01.png", "index.html"]))
        busy.clear()
        self.run_job(saved, update=True)
        self.assertEqual((self.counts(saved, "small"), self.in_folder(saved, 1)), ((0,), ["01.gif", "index.html"]))
        self.assertIn('src="01.gif"', self.page(saved, 1))

    def test_keeps_only_what_the_pages_show(self):
        """The forum also tells the account number, the battles and the last visit of every writer."""
        secret = {"user_id": 7, "name": "John Smith", "user_custom_fields": {"gaijin_id": "123"}, "actions_summary": [{"id": 2, "count": 3, "acted": True}],
                  "polls": [{"name": "poll", "voters": 1, "options": [{"html": "Yes", "votes": 1}], "preloaded_voters": {"x": [{"username": "voter"}]}}]}
        self.start(Pretend().topic(1, "First", 2, extra=secret))
        saved = self.create("topic", 1)
        self.run_job(saved)
        text = json.dumps(saved.load(1).data)
        for hidden in ("user_id", "John Smith", "gaijin_id", "voter\"", "acted"):
            self.assertNotIn(hidden, text)
        self.assertIn('"count": 3', text)

    def test_what_is_not_a_picture_is_marked_as_coming_from_the_internet(self):
        self.start(with_pictures(lambda p: Reply(b"PK", kind="application/zip") if p.endswith(".zip") else None)
                   .topic(1, "First", 1, text=lambda n: '<a class="attachment" href="/uploads/skin.zip">skin.zip</a>' + img("/img/a.png"))
                   .topic(2, "Second", 1, text=lambda n: '<a class="attachment" href="/uploads/skin.zip">skin.zip</a>'))
        saved = self.create("section", 5)
        self.run_job(saved)
        if os.name == "nt":
            for topic in (1, 2):
                self.assertIn("ZoneId=3", Path(f"{saved.folder_of(topic) / '01.zip'}:Zone.Identifier").read_text())
            self.assertFalse(os.path.exists(f"{saved.folder_of(1) / '02.png'}:Zone.Identifier"))

    def test_what_failed_for_now_is_tried_again_later_what_is_gone_only_at_an_update(self):
        busy = [True]
        self.start(with_pictures(lambda p: error(503) if p == "/img/busy.png" and busy else error(404) if p == "/img/gone.png" else None)
                   .topic(1, "First", 1, text=lambda n: img("/img/busy.png") + img("/img/gone.png")))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "pictures", "lost"), (0, 2))
        busy.clear()
        saved = self.again(saved)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "pictures", "lost"), (1, 1))
        self.assertEqual(self.server.paths.count("/img/gone.png"), 1)
        self.assertIn('src="01.png"', self.page(saved, 1))
        self.run_job(saved, update=True)            # it may be there again, after the forum has moved its files
        self.assertEqual(self.server.paths.count("/img/gone.png"), 2)
        self.assertEqual(self.counts(saved, "pictures", "lost"), (1, 1))

    def test_waits_for_a_forum_that_is_away_and_then_goes_on(self):
        """The War Thunder forum showed "Maintenance" to everybody while this was written."""
        away = [0]

        def first(path):
            if path.startswith("/t/2.json") and not away[0]:
                away[0] = 1
            if 0 < away[0] < 25 and path != "/robots.txt":
                away[0] += 1
                seen.append(self.job.progress().forum_away)
                return Reply("<html>We will be back soon!</html>", 503, "text/html")
        seen = []
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        self.pretend.first = first
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone"), (2, 0))
        self.assertTrue(seen[-1])
        self.assertFalse(self.job.progress().forum_away)

    def test_one_topic_that_always_fails_does_not_stop_the_rest(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        self.pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone", "topics"), (2, 0, 3))
        self.pretend.first = lambda p: None
        saved = self.again(saved)
        self.run_job(saved)                 # and it gets another chance
        self.assertEqual(saved.counts()["read"], 3)

    def test_stops_with_a_reason_when_the_forum_is_no_forum_any_more(self):
        self.start(with_pictures().topic(1, "First", 1).topic(2, "Second", 1))
        closed = []
        self.pretend.first = lambda p: closed.append(1) or Reply("<html>Thank you for ten years</html>", kind="text/html") if closed or p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        with self.assertRaises(ForumError) as e:
            self.run_job(saved)
        self.assertEqual(e.exception.problem, Problem.NOT_A_FORUM)
        saved = self.again(saved)
        self.assertEqual(self.counts(saved, "read", "topics"), (1, 2))
        self.assertIn("post 1 of 1", self.page(saved, 1))
        self.assertIn("First", self.index(saved))

    def test_a_full_disk_stops_the_job_and_says_so(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("/img/a.png")))
        for kind, id, broken in (("section", 5, "forumkeeper.web.replace"), ("topic", 1, "forumkeeper.saved.write")):
            saved = self.create(kind, id, title=broken)
            with mock.patch(broken, side_effect=OSError(28, "No space left on device")), self.assertRaises(CannotWrite):
                self.run_job(saved)
            self.assertIsNone(saved.about["finished"])

    def test_names_of_folders_are_always_possible(self):
        self.start(with_pictures().topic(1, 'What? <Tiger> "II": 1/2 \\ a|b * .', 1).topic(2, "Same", 1).topic(3, "Same", 1).topic(4, "ㅋ" * 300, 1)
                   .topic(5, "CON", 1).topic(6, "   ", 1).topic(7, "x" * 44 + "😀😀😀", 1).topic(8, "gnp.\u202eexe", 1).topic(9, "50% #1 & more", 1))
        saved = self.create("section", 5, title="a/b: c? " + "가" * 200)
        self.run_job(saved)
        self.assertEqual(saved.counts()["read"], 9)
        self.assertEqual(len({saved.folder_of(i) for i in range(1, 10)}), 9)
        for i in range(1, 10):
            self.assertTrue((saved.folder_of(i) / "index.html").exists())
            self.assertLessEqual(len(saved.folder_of(i).name), 60)
        self.assertLessEqual(len(saved.folder.name), 80)
        self.assertIn('href="topics/50%25%20%231%20%26%20more%209/index.html"', self.index(saved))

    def test_two_things_with_the_same_name_get_two_folders_and_the_same_thing_is_found_again(self):
        self.start(Pretend())
        a, b, c = self.create("topic", 1, title="Same"), self.create("topic", 2, title="Same"), self.create("topic", 1, title="Same")
        self.assertNotEqual(a.folder, b.folder)
        self.assertIs(a, c)
        self.assertIs(self.create("person", name="Ninja"), self.create("person", name="ninja"))
        (self.root / "Holiday" / "data").mkdir(parents=True)                # other things in the folder do not disturb
        (self.root / "Holiday" / "data" / "save.db").write_text("something else")
        self.again(a)
        self.assertEqual(sorted(s.about["title"] for s in self.library.all), ["Same", "Same", "Things"])

    def test_saves_only_the_replies_from_topics_of_others(self):
        self.start(Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 9, author="bob", text=lambda n: f'<p>words {n}</p><a href="/t/not-mine/2/2">two</a><a href="/t/not-mine/2/9">nine</a>'))
        saved = self.create("person", name="guest3")
        with self.assertRaises(ForumError):         # guest3 started nothing
            self.run_job(saved)
        saved = self.create("person", name="ninja", replies=True)
        self.run_job(saved)
        self.assertEqual([(t["id"], bool(t["replies"]), t["posts"]) for t in saved.topics()], [(1, False, 1), (2, True, 2)])
        self.assertEqual(self.counts(saved, "read", "answered", "replies", "posts"), (2, 1, 2, 3))
        page = self.page(saved, 2)
        self.assertEqual(re.findall(r'<article id="post_(\d+)"', page), ["2", "3"])
        self.assertIn("Only the replies are saved here", page)
        self.assertIn('href="#post_2">two', page)
        self.assertIn(f'href="{self.server.address}/t/not-mine/2/9"', page)     # not here, so to the forum
        self.assertIn("2 replies", self.index(saved))
        before = len(self.server.paths)                     # and an update does not read them again
        self.run_job(saved, update=True)
        self.assertEqual([p for p in self.server.paths[before:] if p.startswith("/t/2")], [])

    def test_an_update_of_a_person_sees_what_they_corrected(self):
        """A corrected text changes neither the number of posts nor the date of the last one."""
        self.start(with_pictures().topic(1, "Mine", 2, text=lambda n: img(f"/img/{n}.png")))
        saved = self.create("person", name="ninja")
        self.run_job(saved)
        pictures = sum(p.startswith("/img/") for p in self.server.paths)
        self.pretend.topic(1, "Mine", 2, text=lambda n: f"<p>corrected {n}</p>" + img(f"/img/{n}.png"))
        saved = self.again(saved)
        self.run_job(saved, update=True)
        self.assertIn("corrected 1", self.page(saved, 1))
        self.assertIn('src="01.png"', self.page(saved, 1))
        self.assertEqual((pictures, sum(p.startswith("/img/") for p in self.server.paths)), (2, 2))

    def test_links_between_saved_topics_work_offline(self):
        self.start(Pretend().topic(1, "First", 1, text=lambda n: '<a href="/t/second/2/7">a</a><a href="/t/2">b</a><a href="/t/first/1/1">c</a><a href="/t/other/99">d</a>').topic(2, "Second #2", 8))
        saved = self.create("section", 5)
        self.run_job(saved)
        page = self.page(saved, 1)
        for part in ('href="../Second%20%232%202/index.html#post_7"', 'href="../Second%20%232%202/index.html"', 'href="#post_1"', f'href="{self.server.address}/t/other/99"'):
            self.assertIn(part, page)

    def test_a_single_topic_opens_directly(self):
        self.start(Pretend().topic(1, "First", 1))
        saved = self.create("topic", 1, title="First")
        self.run_job(saved)
        self.assertIn('url=topics/First%201/index.html', self.index(saved))

    def test_several_links_become_one_thing(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        saved = self.create("topic", 3, topics=(3, 1), title="2 topics")
        self.run_job(saved)
        self.assertEqual([t["title"] for t in saved.topics()], ["Third", "First"])
        self.assertIn("Third", self.index(saved))

    def test_votes_and_what_people_typed_are_there(self):
        poll = {"name": "poll", "type": "regular", "options": [{"id": "a", "html": "Yes", "votes": 317}, {"id": "b", "html": "No", "votes": 18}], "voters": 335, "title": "Add it?"}
        self.start(Pretend().topic(1, "First", 2, text=lambda n: '<div class="poll" data-poll-name="poll"><p>empty</p></div><p>a &lt;b&gt;</p>', extra={"polls": [poll], "actions_summary": [{"id": 2, "count": 8}]}))
        saved = self.create("topic", 1)
        self.run_job(saved)
        page = self.page(saved, 1)
        for part in ("Add it?", "317 (95%)", "18 (5%)", "335 voters", "8 likes"):
            self.assertIn(part, page)

    def test_the_words_of_a_topic_can_be_loaded_by_a_page(self):
        self.start(Pretend().topic(1, "First", 2, text=lambda n: '<p>탱크 "x"</p></script>'))
        saved = self.create("section", 5)
        self.run_job(saved)
        text = (saved.folder / "data" / "search" / "1.js").read_text(encoding="utf-8")
        self.assertEqual(json.loads(text.strip()[len("posts("):-2]), [[1, [[1, "ninja", '탱크 "x"'], [2, "guest2", '탱크 "x"']]]])

    def test_a_topic_that_the_forum_has_just_shown_is_not_called_deleted(self):
        self.start(Pretend().topic(1, "Long", 45).topic(2, "Second", 1))
        self.pretend.first = lambda p: error(403) if p.startswith("/t/1/posts.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (1, 0, 1))

    # A guard in front of the forum is not the forum

    def test_a_guard_in_front_of_the_forum_never_means_that_topics_are_gone(self):
        pretend = Pretend()
        for i in range(1, 61):
            pretend.topic(i, f"Topic {i}", 1)
        self.start(pretend)
        saved = self.create("section", 5)
        pretend.first = lambda p: Reply("<html>Just a moment...</html>", 403, "text/html") if p.startswith("/t/") and sum(q.startswith("/t/") for q in self.server.paths) > 5 else None
        with self.assertRaises(ForumError) as e:
            self.run_job(saved)
        self.assertEqual(e.exception.problem, Problem.BLOCKED)
        self.assertEqual(self.counts(saved, "read", "gone"), (5, 0))
        self.assertIsNone(saved.about["finished"])
        pretend.first = lambda p: None
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone"), (60, 0))

    def test_only_the_forum_itself_can_say_that_a_topic_is_gone(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        self.pretend.first = lambda p: error(403) if p.startswith("/t/2.json") else Reply("<html>Not here</html>", 404, "text/html") if p.startswith("/t/3.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (1, 1, 1))

    def test_a_guard_that_answers_in_data_never_means_that_topics_are_gone(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        blocked = {"type": "https://developers.cloudflare.com/support/", "title": "Error 1020: Access denied", "status": 403, "error_code": 1020}
        self.pretend.first = lambda p: Reply(blocked, 403) if p.startswith("/t/") else None
        saved = self.create("section", 5)
        with self.assertRaises(ForumError) as e:
            self.run_job(saved)
        self.assertEqual((e.exception.problem, self.counts(saved, "read", "gone")), (Problem.BLOCKED, (0, 0)))

    def close_to_visitors_at(self, address):
        def close(path):
            if path.startswith(address):
                self.pretend.needs_login = True
        self.pretend.first = close

    def test_a_forum_that_closes_to_visitors_in_the_middle_never_means_that_topics_are_gone(self):
        for address, *what in (("/t/2.json", "section", 5), ("/t/2/posts.json", "person", 0, "ninja", True)):
            with self.subTest(address):
                self.start(Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 3, author="bob").topic(3, "Nor this", 3, author="bob"))
                saved = self.create(what[0], what[1], *what[2:3], replies=len(what) > 3)
                self.close_to_visitors_at(address)
                with self.assertRaises(ForumError) as e:
                    self.run_job(saved)
                self.assertEqual((e.exception.problem, self.counts(saved, "read", "gone", "unread")), (Problem.NEEDS_LOGIN, (1, 0, 2)))
                self.pretend.needs_login, self.pretend.first = False, lambda p: None
                self.run_job(saved)
                self.assertEqual(self.counts(saved, "read", "gone"), (3, 0))
                self.library.all.remove(saved)
                saved.close()

    def test_a_forum_that_starts_to_keep_programs_out_never_means_that_topics_are_gone(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        saved = self.create("section", 5)
        self.pretend.first = lambda p: error(403) if p.startswith("/t/2.json") or p == "/site/basic-info.json" else None
        with self.assertRaises(ForumError) as e:
            self.run_job(saved)
        self.assertEqual((e.exception.problem, self.counts(saved, "read", "gone", "unread")), (Problem.BLOCKED, (1, 0, 2)))

    def test_looks_at_the_forum_before_it_calls_a_refused_topic_gone_but_not_a_missing_one(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        self.pretend.first = lambda p: error(403) if p.startswith("/t/1.json") else error(404) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        before = self.server.paths.count("/site/basic-info.json")
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (1, 2, 0))
        self.assertEqual(self.server.paths.count("/site/basic-info.json") - before, 1)

    def stop_at_a_full_disk(self):
        """Saves three topics, but the disk is full when the page of the second is due."""
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        saved = self.create("section", 5)
        write, failed = pages.write, []

        def full_once(path, content):
            if not failed and path.parent.name.startswith("Second"):
                failed.append(path)
                raise OSError(28, "No space left on device")
            write(path, content)
        with mock.patch("forumkeeper.pages.write", full_once), self.assertRaises(CannotWrite):
            self.run_job(saved)
        self.assertTrue(failed)
        return saved

    def test_a_page_that_was_due_is_written_even_if_the_forum_no_longer_gives_the_topic(self):
        for status in (404, 500):
            with self.subTest(status):
                saved = self.stop_at_a_full_disk()
                self.pretend.first = lambda p: error(status) if p.startswith("/t/2.json") else None
                self.run_job(saved)
                self.assertIn("post 1 of 2", self.page(saved, 2))
                self.library.all.remove(saved)
                saved.close()

    def test_a_page_that_could_not_be_written_is_written_the_next_time(self):
        saved = self.stop_at_a_full_disk()
        saved = self.again(saved)
        self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        for topic in (1, 2, 3):
            self.assertTrue((saved.folder_of(topic) / "index.html").exists(), topic)

    # One odd thing must not stop everything else

    def test_a_post_without_a_writers_name_is_saved_like_the_others(self):
        pretend = Pretend()
        for i in range(1, 6):
            pretend.topic(i, f"Topic {i}", 3)
        post = pretend.post
        pretend.post = lambda topic, n, raw=False: {**post(topic, n, raw), **({"username": None} if (topic, n) in ((2, 1), (2, 3)) else {})}
        self.start(pretend)
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "unread"), (5, 0))
        self.assertIn("post 3 of 2", self.page(saved, 2))
        self.assertNotIn('class="owner"', self.page(saved, 2))         # nobody without a name is "the topic author"

    def test_a_picture_address_without_a_server_is_only_a_lost_picture(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("https:///x.png") + img("/img/a.png")))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "read", "pictures", "lost"), (1, 1, 1))

    def test_a_picture_that_breaks_the_downloader_is_only_a_lost_picture(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("/img/odd.png") + img("/img/a.png")))
        saved = self.create("topic", 1)
        file = self.web.file

        def odd(url, *rest):
            if url.endswith("/odd.png"):
                raise AttributeError("something odd")
            return file(url, *rest)
        with mock.patch.object(self.web, "file", odd):
            self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "pictures", "lost", "unreached"), (1, 1, 1))

    def test_absurd_numbers_in_links_and_quotes_lead_to_the_forum(self):
        huge = "9" * 5000
        text = (f'<a href="/t/x/{huge}">a</a><a href="/t/{huge}/2">b</a><a href="/t/x/2/{huge}">c</a>'
                f'<aside class="quote" data-topic="{huge}" data-post="1"><div class="title">d</div></aside>'
                f'<aside class="quote" data-topic="2" data-post="{huge}"><div class="title">e</div></aside>')
        self.start(Pretend().topic(1, "First", 1, text=lambda n: text).topic(2, "Second", 1))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "unread"), (2, 0))
        self.assertIn(f'href="{self.server.address}/t/x/2/{huge}"', self.page(saved, 1))

    def three_topics(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        return self.create("section", 5)

    def broken_for(self, *ids):
        """pages.write_topic with a fault in the program, for these topics."""
        write = pages.write_topic

        def broken(saved, id, topic=None):
            if id in ids:
                raise RuntimeError("a fault in the program")
            write(saved, id, topic)
        return mock.patch("forumkeeper.pages.write_topic", broken)

    def test_one_topic_that_breaks_the_program_does_not_stop_the_rest(self):
        saved = self.three_topics()
        with self.broken_for(2):
            self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (2, 0, 1))
        self.assertNotIn("Second%202/index.html", self.index(saved))        # no link to a page that is not there
        self.run_job(saved)                 # and it gets another chance
        self.assertEqual(self.counts(saved, "read", "unread"), (3, 0))

    def test_a_page_saved_earlier_stays_when_the_new_one_cannot_be_made(self):
        self.start(Pretend().topic(1, "First", 2))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.pretend.topic(1, "First", 3)
        with self.broken_for(1), self.assertRaises(RuntimeError):
            self.run_job(saved, update=True)
        self.assertEqual(self.counts(saved, "read", "unread"), (1, 1))      # the old page is there, but the new posts are not
        self.assertIn("post 2 of 1", self.page(saved, 1))
        self.assertNotIn("post 3 of 1", self.page(saved, 1))
        self.run_job(saved)
        self.assertIn("post 3 of 1", self.page(saved, 1))

    def test_gives_up_when_the_program_breaks_on_one_topic_after_the_other(self):
        pretend = Pretend()
        for i in range(1, 10):
            pretend.topic(i, f"Topic {i}", 1)
        self.start(pretend)
        saved = self.create("section", 5)
        with self.broken_for(*range(1, 10)), self.assertRaises(RuntimeError):
            self.run_job(saved)
        self.assertIsNone(saved.about["finished"])
        self.assertEqual(sum(p.startswith("/t/") for p in self.server.paths), 6)
        self.assertEqual(self.counts(saved, "read"), (0,))

    def test_a_fault_while_the_downloads_are_started_does_not_leave_the_job_waiting(self):
        smile = '<img class="emoji" alt=":)" src="/img/emoji/smile.png">'
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: smile))
        saved = self.create("topic", 1)
        self.job = SaveJob(self.web, saved)
        watchdog = threading.Timer(5, self.job.stop)        # only for a job that hangs
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        with mock.patch("forumkeeper.savejob.clean", side_effect=RuntimeError("a fault in the program")):
            self.job.run()
        self.assertTrue(saved.about["finished"])

    # What the forum has dropped stays in the copy

    def marked(self, saved, topic):
        """The numbers of the posts of a page, and of those that it says the forum no longer shows."""
        articles = re.findall(r'<article (?:class="deed" )?id="post_(\d+)">(.*?)</article>', self.page(saved, topic), re.S)
        return [int(n) for n, _ in articles], [int(n) for n, inside in articles if 'data-t="postGone"' in inside]

    def test_posts_that_the_forum_has_dropped_stay_in_the_copy(self):
        self.start(Pretend().topic(1, "First", 5, text=lambda n: f"<p>words{n}</p>"))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.assertEqual(self.marked(saved, 1), ([1, 2, 3, 4, 5], []))
        self.pretend.removed.add(100004)
        for _ in range(2):              # and they are still there after the next update
            saved = self.again(saved)
            self.run_job(saved, update=True)
            self.assertEqual(self.marked(saved, 1), ([1, 2, 3, 4, 5], [4]))
            self.assertIn("words4", (saved.folder / "data" / "search" / "1.js").read_text(encoding="utf-8"))
        self.assertEqual(saved.topics()[0]["posts"], 4)                 # the forum's number, to compare with its lists
        for words in ("no longer shown in this topic on the forum", "포럼의 이 글에서 더는 보이지 않음", "форум больше не показывает в этой теме"):      # it may have moved to another topic
            self.assertIn(words, self.page(saved, 1))

    def test_a_post_whose_number_another_one_has_now_stays_too(self):
        self.start(Pretend().topic(1, "Merged", 4, text=lambda n: f"<p>words{n}</p>"))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.pretend.removed.add(100003)                        # the third post is deleted ...
        self.pretend.changed = {100004: {"post_number": 3}}     # ... and the fourth has its number now
        for _ in range(2):
            self.run_job(saved, update=True)
            page = self.page(saved, 1)
            anchors = re.findall(r'<article id="([^"]+)"', page)
            self.assertEqual(anchors, ["post_1", "post_2", "post_3", "post_3_2"])
            self.assertEqual(re.findall(r"<p>(words\d)</p>", page), ["words1", "words2", "words4", "words3"])
            self.assertIn('href="#post_3_2"', page)

    def test_a_text_that_was_taken_back_or_hidden_does_not_replace_the_saved_one(self):
        self.start(Pretend().topic(1, "First", 3, text=lambda n: f"<p>words{n}</p>"))
        saved = self.create("topic", 1)
        self.run_job(saved)
        self.pretend.changed = {100002: {"user_deleted": True, "cooked": "<p>(post deleted by author)</p>"},
                                100003: {"cooked_hidden": True, "cooked": "<p>This post was flagged.</p>"}}
        for _ in range(2):              # and it stays so at the next update
            self.run_job(saved, update=True)
            self.assertEqual(self.marked(saved, 1), ([1, 2, 3], [2, 3]))
            for text in (self.page(saved, 1), (saved.folder / "data" / "search" / "1.js").read_text(encoding="utf-8")):
                self.assertIn("words2", text)
                self.assertIn("words3", text)
                self.assertNotIn("deleted by author", text)
                self.assertNotIn("flagged", text)
        self.pretend.changed = {100002: {"user_deleted": False, "cooked": "<p>typed again</p>"}}
        self.run_job(saved, update=True)
        self.assertEqual(self.marked(saved, 1), ([1, 2, 3], []))
        self.assertIn("typed again", self.page(saved, 1))

    def test_a_post_that_was_hidden_from_the_start_is_saved_as_the_forum_shows_it(self):
        self.start(Pretend().topic(1, "First", 2))
        self.pretend.changed = {100002: {"cooked_hidden": True, "cooked": "<p>This post was flagged.</p>"}}
        saved = self.create("topic", 1)
        for update in (False, True):
            self.run_job(saved, update=update)
            self.assertIn("This post was flagged.", self.page(saved, 1))
            self.assertEqual(self.marked(saved, 1), ([1, 2], []))

    def test_replies_that_the_forum_has_dropped_stay_too(self):
        self.start(Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 5, author="bob"))
        saved = self.create("person", name="ninja", replies=True)
        self.run_job(saved)
        self.pretend.removed.add(200003)
        self.run_job(saved, update=True)
        self.assertEqual(self.marked(saved, 2), ([2, 3], [3]))

    def test_a_broken_earlier_copy_does_not_stop_an_update(self):
        self.start(Pretend().topic(1, "First", 2))
        saved = self.create("topic", 1)
        self.run_job(saved)
        (saved.folder / "data" / "topics" / "1.json.gz").write_bytes(b"not what it was")
        self.pretend.topic(1, "First", 3)
        self.run_job(saved, update=True)
        self.assertEqual(self.marked(saved, 1), ([1, 2, 3], []))

    # Stop

    def test_a_stop_right_after_the_last_picture_is_no_end_and_the_page_gets_it_later(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("/img/a.png")))
        saved = self.create("topic", 1)
        file = self.web.file

        def then_stop(*args):
            path = file(*args)
            self.job.stop()         # the picture is here, the page does not show it yet
            return path
        with mock.patch.object(self.web, "file", then_stop), self.assertRaises(Stopped):
            self.run_job(saved)
        saved = self.again(saved)
        self.assertIsNone(saved.about["finished"])
        self.run_job(saved)
        self.assertIn('src="01.png"', self.page(saved, 1))

    def test_a_stop_at_the_very_end_is_no_end(self):
        self.start(Pretend().topic(1, "First", 1))
        saved = self.create("topic", 1)
        with mock.patch.object(SaveJob, "_second_try", lambda job, *a: job.stop()), self.assertRaises(Stopped):
            self.run_job(saved)
        self.assertIsNone(saved.about["finished"])

    def test_stop_ends_the_requests_of_this_job(self):
        self.start(Pretend())
        job = SaveJob(self.web, self.create("topic", 1))
        told = []
        with mock.patch.object(self.web, "hang_up", lambda stop: told.append((stop, stop.is_set()))):
            job.stop()
        self.assertEqual(told, [(job._stop, True)])

    def torn(self, address, error):
        """Web.page or Web.file, but Stop is pressed during the request for this address, which then fails."""
        work = getattr(self.web, "file" if address.startswith("/img/") else "page")

        def request(url, *rest):
            if address in url:
                self.job.stop()
                raise error(url)
            return work(url, *rest)
        return mock.patch.object(self.web, work.__name__, request)

    def test_what_breaks_while_stopping_is_no_failure(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("/img/a.png")).topic(2, "Second", 1).topic(3, "Third", 1))
        for topic, address, error in ((1, "/img/a.png", lambda url: AttributeError("the line was cut")),
                                      (2, "/t/2.json", lambda url: WebError(404, url)),                  # would mean "deleted"
                                      (3, "/site.json", lambda url: AttributeError("the line was cut"))):
            saved = self.create("topic", topic, title=f"Thing {topic}")
            with self.torn(address, error), self.assertRaises(Stopped, msg=address):
                self.run_job(saved)
            self.assertEqual(self.counts(saved, "lost", "gone"), (0, 0), address)

    # The internet goes away when only pictures are left

    def many_pictures(self, n):
        self.start(with_pictures().topic(1, "First", 1, text=lambda _: "".join(img(f"/img/{i}.png") for i in range(n))))
        return self.create("topic", 1)

    def line(self, cuts, back_after=5):
        """The internet, cut when so many pictures have arrived. It comes back at the back_after-th time somebody asks for the forum; 0: never."""
        send, lock, seen = http.client.HTTPConnection.request, threading.Lock(), {"pictures": 0, "down": False, "asked": 0}

        def request(conn, method, url, *args, **more):
            with lock:
                if cuts and seen["pictures"] >= cuts[0]:
                    cuts.pop(0)
                    seen.update(down=True, asked=0)
                if seen["down"] and url.endswith("/basic-info.json"):
                    seen["asked"] += 1
                    seen["down"] = seen["asked"] != back_after
                if seen["down"]:
                    raise ConnectionError("no internet")
                seen["pictures"] += url.startswith("/img/")
            return send(conn, method, url, *args, **more)
        return mock.patch.object(http.client.HTTPConnection, "request", request)

    def test_pictures_that_the_internet_cut_off_are_fetched_when_it_is_back(self):
        saved = self.many_pictures(100)
        cuts = [20, 60]             # the second time while they are tried again
        with self.line(cuts):
            self.run_job(saved)
        self.assertEqual(cuts, [])
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "pictures", "lost"), (100, 0))
        self.assertEqual(len(self.in_folder(saved, 1)), 101)
        self.assertFalse(self.job.progress().forum_away)

    def test_waits_thirty_times_for_the_internet_and_no_longer(self):
        saved = self.many_pictures(10)
        answers, looks = SaveJob._answers, []
        with self.line([2], back_after=0), mock.patch.object(SaveJob, "_answers", lambda job, forum: looks.append(1) or answers(job, forum)):
            self.run_job(saved)
        self.assertEqual(len(looks), 30)
        self.assertEqual(sum(self.counts(saved, "pictures", "unreached")), 10)

    def test_stop_ends_the_wait_for_the_internet(self):
        saved = self.many_pictures(10)
        self.job = SaveJob(self.web, saved)
        self.job.look_again = 30
        self.stop_when_waiting()
        start = time.monotonic()
        with self.line([2], back_after=0), self.assertRaises(Stopped):
            self.job.run()
        self.assertLess(time.monotonic() - start, 4)
        self.assertIsNone(saved.about["finished"])

    def test_does_not_wait_for_a_forum_that_is_something_else_now(self):
        asked = []

        def first(path):
            if path == "/img/a.png":
                asked.append(path)
                return error(503) if len(asked) <= 4 else None         # one try and its three repeats
            if path == "/site/basic-info.json":
                return Reply("<html>Thank you for ten years</html>", kind="text/html")
        self.start(with_pictures(first).topic(1, "First", 1, text=lambda n: img("/img/a.png")))
        saved = self.create("topic", 1)
        start = time.monotonic()
        self.run_job(saved, look_again=30)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(self.counts(saved, "pictures", "lost"), (1, 0))

    def test_the_list_and_the_search_can_be_written_from_two_sides_at_once(self):
        """[Open] in the window writes the list while the saving thread does."""
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        saved = self.create("section", 5)
        self.run_job(saved)
        for work, times in ((pages.write_index, 200), (pages.write_search, 50)):
            problems = []

            def write():
                try:
                    for _ in range(times):
                        work(saved)
                except Exception as e:
                    problems.append(e)
            threads = [threading.Thread(target=write) for _ in range(2)]
            [t.start() for t in threads], [t.join() for t in threads]
            self.assertEqual(problems, [], work.__name__)

    def test_the_list_says_how_many_topics_could_not_be_read(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        self.pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertIn('<span data-t="unreadN" data-n="1">1 topic could not be read</span>', self.index(saved))
        self.pretend.first = lambda p: None
        self.run_job(saved)
        self.assertNotIn('data-t="unreadN"', self.index(saved))

    # An update that stops before it knows what is new

    OLD = "2026-01-01T00:00:00+00:00"

    def finished_long_ago(self, kind, id=0, name="", replies=False):
        """A finished copy of one topic, after which the forum got another one."""
        self.start(Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 3, author="bob"))
        saved = self.create(kind, id, name, replies=replies)
        self.run_job(saved)
        saved.set(listed=self.OLD, finished=self.OLD, updated=self.OLD)
        self.pretend.topic(3, "Brand new", 1)
        return saved

    def stop_at(self, address):
        self.pretend.first = lambda p: self.job.stop() if p.startswith(address) else None

    def test_an_update_that_stops_while_the_list_is_made_leaves_the_copy_finished_as_it_was(self):
        for address, *what in (("/site.json", "section", 5), ("/c/", "section", 5), ("/topics/created-by/", "person", 0, "ninja"), ("/user_actions", "person", 0, "ninja", True)):
            with self.subTest(address):
                saved = self.finished_long_ago(*what)
                self.stop_at(address)
                with self.assertRaises(Stopped):
                    self.run_job(saved, update=True)
                saved = self.again(saved)
                self.assertEqual((saved.about["finished"], saved.about["updated"]), (self.OLD, self.OLD))
                self.assertNotIn('data-t="unfinished"', self.index(saved))
                self.pretend.first = lambda p: None
                self.run_job(saved)                 # going on, without a new list
                self.assertEqual(saved.about["updated"], self.OLD)
                self.run_job(saved, update=True)
                self.assertIn("Brand new", self.index(saved))
                self.assertGreater(saved.about["updated"], self.OLD)

    def test_an_update_stopped_after_the_list_was_made_goes_on_to_the_new_posts(self):
        saved = self.finished_long_ago("section", 5)
        self.stop_at("/t/3.json")
        with self.assertRaises(Stopped):
            self.run_job(saved, update=True)
        saved = self.again(saved)
        self.assertIsNone(saved.about["finished"])
        self.pretend.first = lambda p: None
        self.run_job(saved)
        self.assertIn("post 1 of 3", self.page(saved, 3))
        self.assertGreater(saved.about["updated"], self.OLD)

    def test_trying_again_for_what_was_missed_does_not_make_the_copy_newer(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        self.pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        saved.set(listed=self.OLD, updated=self.OLD)
        self.pretend.first = lambda p: None
        self.run_job(saved)                 # [Try again]: no new list, so nobody looked for new posts
        self.assertEqual((saved.counts()["read"], saved.about["updated"]), (2, self.OLD))

    def test_a_new_list_is_never_on_the_disk_next_to_an_old_finished(self):
        self.start(Pretend())
        saved = self.create("section", 5)
        saved.set(finished=self.OLD, updated=self.OLD)
        commit, states = saved.commit, []

        def watch():
            commit()
            disk = sqlite3.connect(saved.folder / "data" / "save.db")
            states.append((saved._lock._is_owned(),                # nobody else can commit half of it
                           json.loads(disk.execute("SELECT value FROM about WHERE name = 'finished'").fetchone()[0]),
                           disk.execute("SELECT count(*) FROM topics").fetchone()[0]))
            disk.close()
        with mock.patch.object(saved, "commit", watch):
            saved.set_topics([TopicInfo(1, "First"), TopicInfo(2, "Second")])
        self.assertEqual(states, [(True, None, 2)])

    def test_a_picture_copied_from_another_topic_is_on_the_disk_before_it_gets_its_name(self):
        forum = with_pictures()
        for i in (1, 2):
            forum.topic(i, f"Topic {i}", 1, extra={"cooked": img("/img/same.png")})
        self.start(forum)
        saved = self.create("section", 5)
        done, fsync, rename = [], os.fsync, os.replace

        def named(a, b):
            done.append((threading.get_ident(), Path(b).suffix))
            rename(a, b)

        def on_disk(f):
            done.append((threading.get_ident(), "on the disk"))
            fsync(f)
        with mock.patch("os.fsync", on_disk), mock.patch("os.replace", named):
            self.run_job(saved)
        # What the same thread did just before it gave each picture its name
        self.assertEqual([[what for thread, what in done[:i] if thread == by][-1:] for i, (by, what) in enumerate(done) if what == ".png"], [["on the disk"]] * 2)
        self.assertEqual(saved.counts()["pictures"], 2)

    def slow_disk(self, writing=None):
        write = pages.write

        def slow(path, content):
            if writing:
                writing.set()
            time.sleep(0.3)
            write(path, content)
        return mock.patch("forumkeeper.pages.write", slow)

    def test_the_window_can_count_while_the_list_and_the_search_are_written(self):
        self.start(Pretend())
        saved = self.create("section", 5)
        saved.set_topics([TopicInfo(i, f"Topic {i}", posts=13) for i in range(1, 3001)])
        words = gzip.compress(json.dumps([[n, "ninja", "some words of a post " * 5] for n in range(1, 14)]).encode())
        saved._db.execute("UPDATE topics SET read = 1, todo = 0, done = 1, words = ?", (words,))
        saved.commit()
        with self.slow_disk():
            writer = threading.Thread(target=lambda: (pages.write_search(saved), pages.write_index(saved)))
            writer.start()
            longest = 0
            while writer.is_alive():
                start = time.monotonic()
                saved.counts()
                longest = max(longest, time.monotonic() - start)
                time.sleep(0.01)
        self.assertLess(longest, 0.2)

    def test_a_copy_is_not_closed_while_its_search_is_being_written(self):
        self.start(Pretend().topic(1, "First", 1))
        saved = self.create("section", 5)
        self.run_job(saved)
        writing, problems = threading.Event(), []

        def write_search():
            try:
                pages.write_search(saved)
            except Exception as e:
                problems.append(e)
        with self.slow_disk(writing):
            thread = threading.Thread(target=write_search)
            thread.start()
            writing.wait(5)
            saved.close()
            thread.join()
        self.assertEqual(problems, [])

    def test_counts_the_posts_that_were_saved_not_those_that_the_forum_speaks_of(self):
        self.start(Pretend().topic(1, "Long", 30).topic(2, "Short", 2))
        self.pretend.first = lambda p: Reply({"post_stream": {"posts": []}}) if p.startswith("/t/1/posts.json") else None     # 20 of 30 come
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual((saved.counts()["posts"], saved.counts()["missing_posts"]), (22, 10))
        index = self.index(saved)
        self.assertIn('<span data-t="postsN" data-n="22">22 posts</span>', index)
        self.assertIn('<td class="number count" data-v="20">20</td>', index)
        self.assertEqual(saved.topic(1)["posts"], 30)       # the forum's number stays, to compare with its lists

    def test_replies_are_counted_as_saved_too(self):
        self.start(Pretend().topic(1, "Mine", 1).topic(2, "Not mine", 5, author="bob"))
        saved = self.create("person", name="ninja", replies=True)
        self.run_job(saved)
        self.pretend.removed.add(200003)
        self.run_job(saved, update=True)            # the reply that was dropped is still in the copy
        self.assertEqual((saved.counts()["posts"], saved.counts()["replies"]), (3, 2))

    def test_says_only_what_it_knows_about_what_the_forum_did_not_show(self):
        self.start(Pretend().topic(1, "Long", 30).topic(2, "Hidden", 1))
        self.pretend.first = lambda p: error(404) if p.startswith("/t/2.json") else Reply({"post_stream": {"posts": []}}) if p.startswith("/t/1/posts.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        refused, page = self.page(saved, 2), self.page(saved, 1)        # every page carries its words in all three languages
        self.assertIn(">The forum did not show this topic when Forum Keeper tried to save it. It may have been deleted, or only some people can see it.</span>", refused)
        self.assertIn(">10 posts that the forum did not show</span>", page)
        for words in ("저장할 때 포럼이 이 글을 보여 주지 않았습니다. 지워졌거나 일부 사람에게만 보이는 글일 수 있습니다.", "Когда тему сохраняли, форум её не показал. Возможно, её удалили или она видна не всем.",
                      "포럼이 보여 주지 않은 댓글 ${s}개", "форум не показал сообщений: ${s}", "posts: \"글+댓글\""):
            self.assertIn(words, page)
        for claim in ("이미 없던", "저장 중에 지워진", "포럼에서는 지워짐", "no longer showed", "deleted while saving", "no longer on the forum", "её уже не было", "уже удалено", "удалено во время"):
            self.assertNotIn(claim, refused + page)

    # A forum that is busy for a moment

    def test_gives_a_busy_forum_a_break_and_then_saves_everything(self):
        """Its name tag still answers, only the lists and the topics say "not now"."""
        asked, seen = Counter(), []

        def first(path):
            if path.startswith(("/c/", "/t/")):
                asked[path] += 1
                if asked[path] <= 12:
                    seen.append(self.job.progress().forum_away)
                    return error(503 if "/c/" in path else 429)
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        self.pretend.first = first
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "unread"), (2, 0))
        self.assertTrue(seen[-1])
        self.assertFalse(self.job.progress().forum_away)

    def test_a_topic_that_stays_busy_is_left_after_ten_breaks(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1))
        self.pretend.first = lambda p: error(503) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        self.run_job(saved, retries=0)
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (2, 0, 1))
        self.assertEqual(sum(p.startswith("/t/2.json") for p in self.server.paths), 22)     # and at the end once more
        self.assertFalse(self.job.progress().forum_away)

    def many_topics(self, first, how_many=40):
        pretend = Pretend()
        for i in range(1, how_many + 1):
            pretend.topic(i, f"Topic {i}", 1)
        self.start(pretend)
        pretend.first = first
        return self.create("section", 5)

    def refusing(self, status, times):
        """The topics 6 to 13 answer with this, until so many answers were refused."""
        refused = []

        def first(path):
            m = re.match(r"/t/(\d+)\.json", path)
            if m and 6 <= int(m[1]) <= 13 and len(refused) < times:
                refused.append(path)
                return error(status)
        return first

    def test_waits_out_a_gate_that_says_it_cannot_reach_the_forum(self):
        saved = self.many_topics(self.refusing(502, 40))
        self.run_job(saved, retries=0)
        self.assertEqual(self.counts(saved, "read", "unread"), (40, 0))
        self.assertTrue(saved.about["finished"])

    def test_the_other_answers_of_such_a_gate_are_waited_out_too(self):
        for status in (504, 520, 522, 524):
            with self.subTest(status=status):
                self.pretend = Pretend()
                for i in range(1, 15):
                    self.pretend.topic(i, f"Topic {i}", 1)
                self.server = self.pretend.start()
                self.addCleanup(self.server.close)
                self.pretend.first = self.refusing(status, 20)
                saved = self.create("section", 5, title=f"Status {status}")
                self.run_job(saved, retries=0)
                self.assertEqual(self.counts(saved, "read", "unread"), (14, 0))

    def test_one_topic_that_a_gate_never_lets_through_costs_no_breaks(self):
        saved = self.many_topics(lambda p: error(502) if p.startswith("/t/2.json") else None, 8)
        self.run_job(saved, retries=0)
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (7, 0, 1))
        self.assertEqual(sum(p.startswith("/t/2.json") for p in self.server.paths), 2)      # once, and once more at the end
        self.assertTrue(saved.about["finished"])

    def test_busy_topics_in_a_row_do_not_end_the_job_but_errors_do(self):
        saved = self.many_topics(lambda p: error(502) if re.match(r"/t/[2-8]\.json", p) else None, 10)
        self.run_job(saved, retries=0)
        self.assertEqual(self.counts(saved, "read", "unread"), (3, 7))
        self.assertTrue(saved.about["finished"])
        self.pretend.first = lambda p: error(500) if p.startswith("/t/") else None
        with self.assertRaises(ForumError):
            self.run_job(saved, update=True, retries=0)
        self.assertIsNone(saved.about["finished"])

    def test_topics_that_always_give_an_error_do_not_end_the_job_when_they_are_tried_again(self):
        saved = self.many_topics(lambda p: error(500) if re.match(r"/t/(2|4|11|12|13|14|15)\.json", p) else None, 15)
        self.run_job(saved, retries=0)          # five in a row at the end of the list, and then all seven in a row once more
        self.assertEqual(self.counts(saved, "read", "unread"), (8, 7))
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.job.progress().topics, 15)

    def stop_when_waiting(self):
        """Presses Stop as soon as the job says that it waits for the forum."""
        def press():
            end = time.monotonic() + 5
            while not self.job.progress().forum_away and time.monotonic() < end:
                time.sleep(0.01)
            self.job.stop()
        threading.Thread(target=press, daemon=True).start()

    def test_stop_ends_the_break_at_once(self):
        self.start(Pretend().topic(1, "First", 1))
        self.pretend.first = lambda p: error(503) if p.startswith("/t/") else None
        saved = self.create("section", 5)
        self.job = SaveJob(self.web, saved)
        self.job.look_again, self.job.retries = 30, 0
        self.stop_when_waiting()
        start = time.monotonic()
        with self.assertRaises(Stopped):
            self.job.run()
        self.assertLess(time.monotonic() - start, 4)

    # Nothing is called saved before it is

    def test_a_copy_is_not_finished_on_the_disk_before_its_list_and_search_are_written(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 1))
        saved = self.create("section", 5)
        write, seen = pages.write, []

        def full_at_the_search(path, content):
            if path.parent.name == "search":
                other = sqlite3.connect(saved.folder / "data" / "save.db")      # what a new start would find at this moment
                seen.append(json.loads(other.execute("SELECT value FROM about WHERE name = 'finished'").fetchone()[0]))
                other.close()
                raise OSError(28, "No space left on device")
            write(path, content)
        with mock.patch("forumkeeper.pages.write", full_at_the_search), self.assertRaises(CannotWrite):
            self.run_job(saved)
        self.assertEqual(seen, [None])
        self.assertEqual((saved.about["finished"], saved.about["updated"]), (None, None))
        self.assertIn('data-t="unfinished"', self.index(saved) if (saved.folder / "index.html").exists() else 'data-t="unfinished"')
        saved = self.again(saved)
        self.assertEqual((saved.about["finished"], saved.about["updated"]), (None, None))
        self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertNotIn('data-t="unfinished"', self.index(saved))          # the page is written as finished, the disk hears it afterwards
        self.assertTrue(self.again(saved).about["finished"])

    def test_counts_a_changed_topic_that_an_update_could_not_read(self):
        self.start(Pretend().topic(1, "First", 2).topic(2, "Second", 2))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.pretend.topic(2, "Second", 9)
        self.pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        self.run_job(saved, update=True)
        self.assertEqual(self.counts(saved, "read", "unread"), (2, 1))
        self.assertIn(">1 topic could not be read</span>", self.index(saved))
        self.pretend.first = lambda p: None
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "unread"), (0,))

    # Every page says when something is not there

    def test_a_single_topic_says_on_its_page_when_not_everything_is_there(self):
        pretend = with_pictures().topic(1, "First", 1, text=lambda n: "".join(img(f"/img/{i}.png") for i in range(40)))
        self.start(pretend)
        saved = self.create("topic", 1)
        normal = pretend.first

        def stop_after_a_few(path):
            if sum(p.startswith("/img/") for p in self.server.paths) >= 10:
                self.job.stop()
            return normal(path)
        pretend.first = stop_after_a_few
        with self.assertRaises(Stopped):
            self.run_job(saved)
        self.assertIn('data-t="unfinished"', self.page(saved, 1))
        pretend.first = normal
        self.run_job(saved)
        self.assertNotIn('data-t="unfinished"', self.page(saved, 1))
        self.assertNotIn('data-t="unreadN"', self.page(saved, 1))
        pretend.first = lambda p: error(500) if p.startswith("/t/1.json") else normal(p)
        with self.assertRaises(ForumError):          # nothing at all could be read
            self.run_job(saved, update=True)
        self.assertIn('data-t="unfinished"', self.page(saved, 1))

    def test_the_page_of_everything_saved_says_which_copies_are_not_complete(self):
        pretend = Pretend().topic(1, "First", 1).topic(2, "Second", 1).topic(3, "Third", 1, section=6)
        self.start(pretend)
        whole, half = self.create("section", 6, title="Air"), self.create("section", 5, title="Ground")
        self.run_job(whole)
        pretend.first = lambda p: self.job.stop() if p.startswith("/t/2.json") else None
        with self.assertRaises(Stopped):
            self.run_job(half)
        rows = lambda: {name: row for row in (self.root / "index.html").read_text(encoding="utf-8").split("<li>")[1:] for name in ("Air", "Ground") if f">{name}</a>" in row}
        pages.write_overview(self.library)
        self.assertIn('data-t="unfinished"', rows()["Ground"])
        self.assertNotIn('data-t="unfinished"', rows()["Air"].partition("</li>")[0])
        pretend.first = lambda p: None
        self.run_job(half)
        pretend.topic(2, "Second", 4)
        pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        self.run_job(half, update=True)
        pages.write_overview(self.library)
        self.assertIn(">1 topic could not be read</span>", rows()["Ground"])

    def test_the_list_says_how_many_pictures_are_not_there(self):
        self.start(with_pictures(lambda p: error(403) if p == "/img/no.png" else None).topic(1, "First", 1, text=lambda n: img("/img/no.png")).topic(2, "Second", 1).topic(3, "Third", 1, section=6))
        saved, clean = self.create("section", 5), self.create("section", 6, title="Air")
        self.run_job(saved)
        self.run_job(clean)
        self.assertIn(">1 picture or file that could not be saved</span>", self.index(saved))
        self.assertNotIn('data-t="lostN"', self.index(clean))

    # Pictures that were not there

    def test_an_update_asks_again_for_pictures_that_were_not_there(self):
        away = ["/img/a.png", "/img/b.png"]
        self.start(with_pictures(lambda p: error(404) if p in away else None).topic(1, "First", 1, text=lambda n: img("/img/a.png")).topic(2, "Second", 1, text=lambda n: img("/img/b.png")))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.run_job(saved)             # going on is not an update
        self.assertEqual(self.counts(saved, "pictures", "deleted"), (0, 2))
        away.remove("/img/a.png")
        self.run_job(saved, update=True)                # neither topic has anything new
        self.assertEqual(self.counts(saved, "pictures", "deleted", "unreached"), (1, 1, 0))
        self.assertEqual((self.server.paths.count("/img/a.png"), self.server.paths.count("/img/b.png")), (2, 2))
        self.assertIn('src="01.png"', self.page(saved, 1))
        self.assertNotIn('data-t="lostN"', self.page(saved, 1))
        self.assertIn('data-t="lostN"', self.page(saved, 2))

    def test_a_small_version_that_is_no_longer_shown_is_never_asked_for_again(self):
        big = '<div class="lightbox-wrapper"><a class="lightbox" href="/img/big.png"><img src="/img/small.png"></a></div>'
        self.start(with_pictures(lambda p: error(404) if p == "/img/big.png" else None).topic(1, "First", 1, text=lambda n: big))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.pretend.topic(1, "First", 2)           # the picture is gone from the text
        for _ in range(3):                          # the last two find nothing new, so the topic is not read again
            self.run_job(saved, update=True)
            self.assertEqual(self.counts(saved, "pictures", "lost", "unreached"), (1, 0, 0))
        self.assertTrue(saved.topics()[0]["done"])
        self.assertEqual(self.server.paths.count("/img/big.png"), 1)
        self.assertEqual(self.counts(saved, "small"), (0,))
        self.assertNotIn("1 picture only in a small version", self.page(saved, 1))

    def test_a_picture_that_the_posts_no_longer_show_is_not_counted_as_lost(self):
        big = '<div class="lightbox-wrapper"><a class="lightbox" href="/img/big.png"><img src="/img/small.png"></a></div>'
        self.start(with_pictures(lambda p: error(403) if p in ("/img/bad.png", "/img/big.png") else None).topic(1, "Mine", 3, text=lambda n: (img("/img/bad.png"), img("/img/old.png"), big)[n - 1]))
        saved = self.create("person", name="ninja")
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "pictures", "lost", "unreached"), (2, 1, 2))
        self.pretend.topic(1, "Mine", 3, text=lambda n: "<p>no pictures any more</p>")
        self.run_job(saved, update=True)
        self.assertEqual(self.counts(saved, "pictures", "lost", "unreached"), (2, 0, 0))        # what was downloaded stays
        self.assertNotIn('data-t="lostN"', self.page(saved, 1))
        self.assertEqual(len([f for f in self.in_folder(saved, 1) if f.endswith(".png")]), 2)

    # Links between the pages of a copy

    def dead_links(self, saved):
        """Every relative link of every page of a copy that leads to no file."""
        found = []
        for page in saved.folder.rglob("*.html"):
            markup = re.sub(r"(?s)<(script|style)>.*?</\1>", "", page.read_text(encoding="utf-8"))
            for address in re.findall(r'(?:href|src)="([^"#]+)', markup) + re.findall(r'url=([^"]+)"', markup):
                if not re.match(r"[a-z]+:", address) and not (page.parent / unquote(html.unescape(address))).is_file():
                    found.append((page.parent.name, address))
        return found

    def links(self, saved, topic):
        """Where the links in the posts of a page go."""
        return re.findall(r'<a href="([^"]+)">see (\d+)</a>', self.page(saved, topic))

    def linking(self, *others):
        return "".join(f'<p><a href="/t/x/{i}">see {i}</a></p>' for i in others)

    def test_no_page_links_to_nothing_in_a_copy_of_pasted_links(self):
        self.start(Pretend().topic(1, "First", 1, text=lambda n: self.linking(2, 3)).topic(2, "Second", 1, text=lambda n: self.linking(1, 3)).topic(3, "Third", 1))
        saved = self.create("topic", 1, topics=(1, 2, 3), title="3 topics")       # the folders are named after the titles, once they are known
        self.run_job(saved)
        self.assertEqual(self.dead_links(saved), [])
        self.assertEqual(self.links(saved, 1), [("../Second%202/index.html", "2"), ("../Third%203/index.html", "3")])
        self.assertEqual(self.links(saved, 2), [("../First%201/index.html", "1"), ("../Third%203/index.html", "3")])
        self.run_job(saved, update=True)
        self.assertEqual(self.dead_links(saved), [])

    def test_a_link_to_a_topic_without_a_page_goes_to_the_forum(self):
        pretend = Pretend().topic(1, "First", 1, text=lambda n: self.linking(2, 3, 4)).topic(2, "Second", 1).topic(3, "Third", 1).topic(4, "Fourth", 1, text=lambda n: self.linking(1))
        self.start(pretend)
        forum = self.server.address
        pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else error(404) if p.startswith("/t/3.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.dead_links(saved), [])
        self.assertEqual(self.links(saved, 1), [(f"{forum}/t/x/2", "2"), ("../Third%203/index.html", "3"), ("../Fourth%204/index.html", "4")])
        pretend.first = lambda p: None
        self.run_job(saved)                     # the one that could not be read is there now
        self.assertEqual(self.dead_links(saved), [])
        self.assertEqual(self.links(saved, 1)[0], ("../Second%202/index.html", "2"))

    def test_a_copy_that_was_stopped_has_no_link_to_nothing(self):
        pretend = Pretend().topic(1, "First", 1, text=lambda n: self.linking(2)).topic(2, "Second", 1)
        self.start(pretend)
        pretend.first = lambda p: self.job.stop() if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        with self.assertRaises(Stopped):
            self.run_job(saved)
        self.assertEqual(self.dead_links(saved), [])
        self.assertEqual(self.links(saved, 1), [(f"{self.server.address}/t/x/2", "2")])
        pretend.first = lambda p: None
        self.run_job(saved)
        self.assertEqual(self.links(saved, 1), [("../Second%202/index.html", "2")])

    def test_pages_link_to_a_topic_that_an_update_has_added(self):
        pretend = Pretend().topic(1, "First", 1, text=lambda n: self.linking(2))
        self.start(pretend)
        saved = self.create("section", 5)
        self.run_job(saved)
        pretend.topic(2, "Second", 1)
        self.run_job(saved, update=True)            # topic 1 has nothing new, but what it links to is here now
        self.assertEqual(self.links(saved, 1), [("../Second%202/index.html", "2")])
        self.assertEqual(self.dead_links(saved), [])

    def test_a_person_with_replies_has_no_link_to_nothing(self):
        pretend = Pretend().topic(1, "Mine", 3, text=lambda n: self.linking(2, 3)).topic(2, "Theirs", 3, author="bob", text=lambda n: self.linking(1, 3)).topic(3, "Gone", 1)
        self.start(pretend)
        pretend.first = lambda p: error(404) if p.startswith("/t/3.json") else None
        saved = self.create("person", name="ninja", replies=True)
        self.run_job(saved)
        self.assertEqual(self.dead_links(saved), [])
        self.assertEqual(self.links(saved, 1)[0], ("../Theirs%202/index.html", "2"))
        self.assertEqual(self.links(saved, 2)[:2], [("../Mine%201/index.html", "1"), ("../Gone%203/index.html", "3")])

    # A virus scanner that takes a file away

    def blocked(self, how):
        """web.replace as it goes when a virus scanner has done something to a downloaded attachment."""
        replace = webmod.replace

        def scanned(part, target):
            if target.suffix == ".zip":
                how(part)
            replace(part, target)
        return mock.patch("forumkeeper.web.replace", scanned)

    def test_a_file_that_a_virus_scanner_blocks_is_left_out_and_the_rest_is_saved(self):
        attachment = '<a class="attachment" href="/img/skin.zip">skin.zip</a>'
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: img("/img/a.png") + attachment).topic(2, "Second", 1, text=lambda n: img("/img/b.png")))

        def fails(winerror):
            def how(part):
                raise OSError(22, "the file contains a virus", None, winerror)
            return how
        for kind, id, name, how in (("section", 5, "", fails(225)), ("section", 4, "", fails(226)), ("tag", 0, "usa", lambda part: part.unlink())):
            with self.subTest(kind=kind, id=id):
                saved = self.create(kind, id, name, title=f"{kind} {id}")
                with self.blocked(how):
                    self.run_job(saved)
                self.assertTrue(saved.about["finished"])
                self.assertEqual(self.counts(saved, "read", "pictures", "lost", "left_out"), (2, 2, 1, 1))
                self.assertEqual(list(saved.folder.rglob("*.part")), [])
                self.assertIn(">1 picture or file that could not be saved</span>", self.page(saved, 1))

    def test_a_blocked_file_that_cannot_be_removed_either_does_not_stop_anything(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: '<a class="attachment" href="/img/skin.zip">skin.zip</a>'))
        saved = self.create("topic", 1)
        unlink = Path.unlink

        def held(path, missing_ok=False):
            if path.name.endswith(".zip.part"):
                raise PermissionError(13, "in use")
            unlink(path, missing_ok=missing_ok)

        def virus(part):
            raise OSError(22, "the file contains a virus", None, 225)
        with self.blocked(virus), mock.patch.object(Path, "unlink", held):
            self.run_job(saved)
            self.run_job(saved, update=True)        # the half file is still there
        self.assertEqual(self.counts(saved, "read", "left_out", "unreached"), (1, 1, 0))
        self.assertTrue(saved.about["finished"])

    def test_a_copy_that_a_virus_scanner_will_not_let_be_read_is_downloaded_again(self):
        attachment = '<a class="attachment" href="/img/skin.zip">skin.zip</a>'
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: attachment).topic(2, "Second", 1, text=lambda n: attachment))
        saved = self.create("section", 5)

        def scanned(path, mode="r", **more):
            if Path(path).suffix == ".zip" and mode == "rb":
                raise OSError(22, "the file contains a virus", None, 225)
            return open(path, mode, **more)
        with mock.patch("forumkeeper.files.open", scanned, create=True):
            self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "read", "lost"), (2, 0))
        self.assertEqual(self.server.paths.count("/img/skin.zip"), 2)

    def test_replies_that_could_not_be_read_do_not_lower_the_number_of_own_topics(self):
        pretend = Pretend().topic(1, "Mine", 1).topic(2, "Also mine", 1)
        for i in range(3, 9):
            pretend.topic(i, f"Not mine {i}", 3, author="bob")
        self.start(pretend)
        pretend.first = lambda p: error(404) if re.match(r"/t/[3-6]/posts\.json", p) else None
        saved = self.create("person", name="ninja", replies=True)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "read", "answered"), (4, 2))
        self.assertIn('<span data-t="topicsN" data-n="2">', self.index(saved))

    def test_the_list_does_not_show_a_topic_that_was_not_saved_like_the_others(self):
        self.start(Pretend().topic(1, "Saved one", 30).topic(2, "Refused", 150).topic(3, "Also refused", 1))
        self.pretend.first = lambda p: error(404) if re.match(r"/t/[23]\.json", p) else Reply({"post_stream": {"posts": []}}) if p.startswith("/t/1/posts.json") else None
        saved = self.create("section", 5)
        self.run_job(saved)
        index = self.index(saved)
        rows = dict((m[1], m[0]) for m in re.finditer(r'<tr data-id="(\d+)".*?</tr>', index))
        self.assertIn('<a href="topics/Refused%202/index.html">Refused</a><small data-t="notSaved">not saved</small>', rows["2"])
        self.assertIn('<td class="number count" data-v="0"></td><td class="number count" data-v="0"></td>', rows["2"])
        self.assertNotIn('data-t="notSaved"', rows["1"])
        self.assertIn('<p><span data-t="goneN" data-n="2">2 topics that the forum did not show</span></p>', index)
        self.assertIn('<p><span data-t="lostPostsN" data-n="10">10 posts that the forum did not show</span></p>', index)
        for words in ('notSaved: "not saved"', 'notSaved: "저장 못 함"', 'notSaved: "не сохранена"', "포럼이 보여 주지 않은 글 ${s}개", "форум не показал тем: ${s}"):
            self.assertIn(words, index)

    def test_a_copy_of_which_nothing_could_be_read_is_not_called_saved(self):
        self.start(Pretend().topic(1, "First", 1))
        self.pretend.first = lambda p: error(500) if p.startswith("/t/1.json") else None
        saved = self.create("topic", 1)
        with self.assertRaises(ForumError) as e:
            self.run_job(saved)
        self.assertEqual(e.exception.problem, Problem.TROUBLE)
        self.assertEqual((saved.about["finished"], saved.about["updated"], self.counts(saved, "read", "unread")), (None, None, (0, 1)))
        saved = self.again(saved)
        self.assertEqual((saved.about["finished"], saved.about["updated"]), (None, None))
        self.assertIn('data-t="unfinished"', self.index(saved))
        self.pretend.first = lambda p: None
        self.run_job(saved)                 # [Try again]
        self.assertTrue(saved.about["finished"] and saved.about["updated"])

    def test_one_topic_that_always_fails_does_not_make_the_whole_copy_unfinished(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Broken", 1))
        self.pretend.first = lambda p: error(500) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        for update in (False, False, True):         # saved, [Try again], and an update that finds nothing new
            self.run_job(saved, update=update)
            self.assertTrue(saved.about["finished"])
            self.assertEqual(self.counts(saved, "read", "unread"), (1, 1))
            self.assertIn(">1 topic could not be read</span>", self.index(saved))

    def test_an_update_that_could_read_nothing_new_keeps_the_day_of_the_copy(self):
        self.start(Pretend().topic(1, "First", 1))
        saved = self.create("topic", 1)
        self.run_job(saved)
        saved.set(listed=self.OLD, finished=self.OLD, updated=self.OLD)
        self.pretend.topic(1, "First", 2)
        self.pretend.first = lambda p: error(500) if p.startswith("/t/1.json") else None
        with self.assertRaises(ForumError):
            self.run_job(saved, update=True)
        self.assertEqual(saved.about["updated"], self.OLD)
        self.assertIsNone(saved.about["finished"])
        self.assertIn("post 1 of 1", self.page(saved, 1))       # what was saved opens as before

    def test_topics_that_are_gone_are_an_answer_but_an_error_beside_them_is_not_a_save(self):
        self.start(Pretend().topic(1, "Gone", 1).topic(2, "Broken", 1))
        self.pretend.first = lambda p: error(404) if p.startswith("/t/1.json") else error(500) if p.startswith("/t/2.json") else None
        saved = self.create("section", 5)
        with self.assertRaises(ForumError):
            self.run_job(saved)
        self.assertIsNone(saved.about["finished"])
        self.pretend.first = lambda p: error(404) if p.startswith("/t/") else None
        self.run_job(saved)
        self.assertTrue(saved.about["finished"])
        self.assertEqual(self.counts(saved, "read", "gone", "unread"), (0, 2, 0))

    def test_a_page_that_a_full_disk_kept_old_is_written_from_what_is_here(self):
        self.start(Pretend().topic(1, "First", 1).topic(2, "Second", 2))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.pretend.topic(2, "Second", 3)
        page = saved.folder_of(2) / "index.html"
        write = pages.write

        def full(path, content):
            if path == page:
                raise OSError(28, "No space left on device")
            write(path, content)
        with mock.patch("forumkeeper.pages.write", full), self.assertRaises(CannotWrite):
            self.run_job(saved, update=True)
        self.assertNotIn("post 3 of 2", self.page(saved, 2))
        os.utime(page, (time.time() - 60,) * 2)     # it is from long before the text that was stored just now
        self.pretend.first = lambda p: error(404) if p.startswith("/t/2.json") else None
        self.run_job(saved)                         # the forum does not show the topic any more
        self.assertIn("post 3 of 2", self.page(saved, 2))

    def test_the_list_says_how_many_pictures_are_only_small(self):
        lightbox = lambda name: f'<a class="lightbox" href="/img/{name}.png"><img src="/img/{name}-small.png"></a>'
        self.start(with_pictures(lambda p: error(404) if p == "/img/gone.png" else error(500) if p == "/img/later.png" else None)
                   .topic(1, "First", 1, text=lambda n: lightbox("gone") + lightbox("later")).topic(2, "Second", 1))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.counts(saved, "pictures", "lost", "small", "unreached"), (2, 0, 1, 1))       # the other one may still come
        self.assertIn('<p><span data-t="smallN" data-n="2">2 pictures only in a small version</span></p>', self.index(saved))      # but is small for now

    def test_the_small_picture_goes_when_the_big_one_is_copied_from_another_topic(self):
        lightbox = lambda n: '<a class="lightbox" href="/img/big"><img src="/img/small.png"></a>'
        busy = [True]
        self.start(with_pictures(lambda p: None if p != "/img/big" else error(500) if busy else Reply(b"GIF89a full", kind="image/gif"))
                   .topic(1, "First", 1, text=lightbox).topic(2, "Second", 1, text=lightbox))
        saved = self.create("section", 5)
        self.run_job(saved)
        self.assertEqual(self.in_folder(saved, 1), ["01.png", "index.html"])
        busy.clear()
        self.run_job(saved, update=True)
        self.assertEqual([self.in_folder(saved, i) for i in (1, 2)], 2 * [["01.gif", "index.html"]])

    def test_a_file_that_another_topic_has_is_copied_without_being_held_in_memory(self):
        attachment = '<a class="attachment" href="/img/skin.zip">skin.zip</a>'
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: attachment).topic(2, "Second", 1, text=lambda n: attachment))
        saved = self.create("section", 5)
        read = Path.read_bytes

        def too_big(path):
            if path.suffix == ".zip":
                raise MemoryError("300 MB")
            return read(path)
        with mock.patch.object(Path, "read_bytes", too_big):
            self.run_job(saved)
        self.assertEqual([(saved.folder_of(i) / "01.zip").read_bytes() for i in (1, 2)], [PNG, PNG])
        self.assertEqual((self.server.paths.count("/img/skin.zip"), self.counts(saved, "lost")), (1, (0,)))

    def test_a_save_folder_that_is_gone_still_stops_the_job(self):
        self.start(with_pictures().topic(1, "First", 1, text=lambda n: '<a class="attachment" href="/img/skin.zip">skin.zip</a>'))
        saved = self.create("topic", 1)

        def as_windows_says(part):
            shutil.rmtree(part.parent)

        def as_a_missing_file(part):        # some drives may say "no such file" where the folder is gone too
            shutil.rmtree(part.parent)
            raise OSError(2, "no such file", None, 2)
        for how in (as_windows_says, as_a_missing_file):
            with self.subTest(how=how.__name__):
                with self.blocked(how), self.assertRaises(CannotWrite):
                    self.run_job(saved)
                self.assertIsNone(saved.about["finished"])


if __name__ == "__main__":
    unittest.main()
