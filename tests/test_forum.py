import json
import re
import threading
import unittest

from fake import Forum as Pretend, Reply, dead_address, error
from forumkeeper.forum import Forum, ForumError, Problem
from forumkeeper.links import Link
from forumkeeper.web import Web

NEVER = threading.Event()


def quick():
    return Web(page_gap=0, file_gap=0, backoff=0.005)


class Reading(unittest.TestCase):
    def open(self, pretend):
        self.server = pretend.start()
        self.addCleanup(self.server.close)
        return Forum.open(quick(), self.server.address, NEVER)

    def test_knows_the_forum_and_its_sections(self):
        forum = self.open(Pretend().topic(1, "a", 3).topic(2, "b", 4, section=6).topic(3, "c", 5, section=7))
        self.assertEqual(forum.title, "Tank Forum")
        forum.read_sections(NEVER)
        self.assertEqual(forum.sections.path(5), "Suggestions › Ground")
        self.assertEqual(forum.sections.size(4), (2, 7))        # a section counts the sections inside it
        self.assertEqual(forum.sections.size(0), (3, 12))       # the whole forum
        self.assertEqual([(s.id, level) for s, level in forum.sections.tree()], [(4, 0), (5, 1), (6, 1), (7, 0)])

    def test_reads_every_post_of_a_topic(self):
        for posts in (1, 20, 21, 450):
            forum = self.open(Pretend().topic(9, "Tiger", posts))
            topic = forum.read_topic(9, NEVER)
            self.assertEqual((topic.title, topic.missing_posts), ("Tiger", 0))
            self.assertEqual([p["post_number"] for p in topic.posts], list(range(1, posts + 1)))
            self.assertEqual(topic.posts[-1]["raw"], f"post {posts} of 9")      # as its author typed it
            self.assertLessEqual(sum(p.startswith("/t/") for p in self.server.paths), 1 + (posts + 179) // 200)

    def test_asks_only_twice_through_a_gate_before_it_asks_for_fewer_posts(self):
        asked = []

        def gate(path):
            if path.startswith("/t/1/posts.json"):
                asked.append(path.count("post_ids"))
                return error(502) if asked[-1] > 20 else None
        forum = self.open(Pretend(first=gate).topic(1, "Long", 250))
        forum.retries = 4
        self.assertEqual(len(forum.read_topic(1, NEVER).posts), 250)
        self.assertEqual(asked[:9], [200, 200, 100, 100, 50, 50, 25, 25, 20])

    def test_asks_for_fewer_posts_when_the_forum_refuses_many(self):
        self.assertEqual(len(self.open(Pretend(most_posts=60).topic(9, "Tiger", 300)).read_topic(9, NEVER).posts), 300)

    def test_a_huge_topic_without_a_list_of_posts_is_read_completely(self):
        topic = self.open(Pretend().topic(9, "Mega", 10001)).read_topic(9, NEVER)
        self.assertEqual((len(topic.posts), topic.missing_posts), (10001, 0))

    def test_says_how_many_posts_could_not_be_read(self):
        pretend = Pretend().topic(9, "Tiger", 30)
        pretend.first = lambda path: pretend.deleted.add(900025) if "/posts.json" in path else None     # deleted while we read
        topic = self.open(pretend).read_topic(9, NEVER)
        self.assertEqual((len(topic.posts), topic.missing_posts), (29, 1))

    def list(self, forum, kind, id=0, name="", replies=False):
        steps = []
        topics = forum.list_topics(Link(forum.base, kind, id, name, (id,) if kind == "topic" else ()), replies, steps.append, NEVER)
        self.assertEqual(len({t.id for t in topics}), len(topics))
        self.assertEqual(steps[-1], len(topics))
        return topics

    def test_a_list_that_breaks_off_is_trouble_and_not_the_whole_list(self):
        pretend = Pretend(page_size=3)
        for i in range(1, 11):
            pretend.topic(i, f"t{i}", 1, author="ninja" if i <= 8 else "bob")
        forum = self.open(pretend)
        cases = [(kind, id, name, False, "page=1", broken) for kind, id, name in (("section", 5, "g"), ("tag", 0, "usa"), ("person", 0, "ninja"))
                 for broken in ({"message": "closed"}, {"topic_list": {}})]
        cases.append(("person", 0, "ninja", True, "/user_actions", {}))
        for kind, id, name, replies, where, broken in cases:
            pretend.first = lambda path: Reply(broken) if where in path else None
            with self.subTest(kind=kind, replies=replies, broken=broken):
                with self.assertRaises(ForumError) as failed:
                    self.list(forum, kind, id, name, replies)
                self.assertEqual(failed.exception.problem, Problem.TROUBLE)
        pretend.first = lambda path: None
        self.assertEqual(self.list(forum, "person", 0, "quiet"), [])        # an empty list is a real answer

    def test_lists_topics_of_a_section_a_tag_and_a_person(self):
        pretend = Pretend()
        for i in range(1, 96):
            pretend.topic(i, f"t{i}", 2, section=7 if i % 2 else 5, author="ninja" if i <= 40 else "bob")
        forum = self.open(pretend)
        self.assertEqual(len(self.list(forum, "section", 5)), 47)
        self.assertEqual(len(self.list(forum, "section", 4)), 47)
        self.assertEqual(len(self.list(forum, "section", 0, "s5")), 47)      # an old link without a number
        self.assertEqual(len(self.list(forum, "tag", 0, "usa")), 95)
        self.assertEqual(len(self.list(forum, "tag", 5, "usa")), 95)
        self.assertEqual(len(self.list(forum, "person", 0, "ninja")), 40)
        everything = self.list(forum, "person", 0, "ninja", replies=True)
        self.assertEqual((len(everything), sum(len(t.replies) == 2 for t in everything)), (95, 55))
        self.assertEqual([t.id for t in self.list(forum, "topic", 12)], [12])

    def test_a_forum_in_a_folder_of_a_site(self):
        pretend = Pretend()
        for i in range(1, 65):
            pretend.topic(i, f"t{i}", 2)

        def answer(path):
            if not path.startswith("/en/wow/"):
                return error(404)
            reply = pretend.answer(path[len("/en/wow"):])
            return Reply(re.sub(r'"more_topics_url": "', '"more_topics_url": "/en/wow', reply.body.decode()), reply.status, reply.kind)
        from fake import Server
        with Server(answer) as server:
            forum = Forum.open(quick(), server.address + "/en/wow", NEVER)
            self.assertEqual(len(self.list(forum, "section", 5)), 64)
            self.assertEqual(len(forum.read_topic(3, NEVER).posts), 2)

    def why(self, pretend, work=None):
        with self.assertRaises(ForumError) as e:
            forum = self.open(pretend)
            work(forum)
        return e.exception.problem

    def test_asks_first_for_a_name_as_it_was_typed(self):
        """Names on the real forums may begin or end with "_" or "-", or have two in a row."""
        pretend = Pretend().topic(1, "a", 1, author="_Ninja_").topic(2, "b", 1, author="-Ace-").topic(3, "c", 1, author="Tank__01")
        forum = self.open(pretend)
        asked = lambda: [p for p in self.server.paths if p.startswith("/topics/created-by/")]
        for typed, name in (("_Ninja_", "_Ninja_"), ("@-Ace- ", "-Ace-"), ("Tank__01", "Tank__01")):
            before = len(asked())
            self.assertEqual(forum.find_person(typed, NEVER), name, typed)
            self.assertEqual(len(asked()), before + 1, typed)
        for typed in ("_nobody_", "no body"):
            before = len(asked())
            self.assertIsNone(forum.find_person(typed, NEVER))
            self.assertEqual(len(asked()[before:]), len(set(asked()[before:])), typed)
        self.assertEqual([p for p in asked() if "%20" in p], [])

    def test_finds_people_whatever_the_capital_letters(self):
        pretend = Pretend().topic(1, "a", 1, author="Red_Baron").topic(2, "b", 1, author="Ninja27KR").topic(3, "c", 1, author="tanker-psn").topic(4, "d", 1, author="KILLER")
        forum = self.open(pretend)
        for typed, name in (("Red Baron", "Red_Baron"), ("red_baron", "Red_Baron"), ("@Ninja27KR ", "Ninja27KR"), ("Tanker@psn", "tanker-psn"), ("killer", "KILLER"), ("ninja27kr", None), ("  ", None)):
            self.assertEqual(forum.find_person(typed, NEVER), name, typed)

    def test_explains_what_is_wrong(self):
        self.assertEqual(self.why(Pretend(needs_login=True)), Problem.NEEDS_LOGIN)
        self.assertEqual(self.why(Pretend(first=lambda p: Reply("<html>shop</html>", kind="text/html"))), Problem.NOT_A_FORUM)
        self.assertEqual(self.why(Pretend(first=lambda p: error(404))), Problem.NOT_A_FORUM)
        self.assertEqual(self.why(Pretend(first=lambda p: error(403))), Problem.BLOCKED)
        self.assertEqual(self.why(Pretend(first=lambda p: error(503))), Problem.TROUBLE)
        self.assertEqual(self.why(Pretend(), lambda f: f.read_topic(77, NEVER)), Problem.NOT_FOUND)
        self.assertEqual(self.why(Pretend(), lambda f: self.list(f, "person", 0, "nobody")), Problem.NO_SUCH_PERSON)
        self.assertEqual(self.why(Pretend(), lambda f: self.list(f, "section", 99)), Problem.NOT_FOUND)
        self.assertEqual(self.why(Pretend(), lambda f: self.list(f, "section", 0, "nope")), Problem.NOT_FOUND)
        with self.assertRaises(ForumError) as e:
            Forum.open(quick(), dead_address(), NEVER, retries=0)
        self.assertEqual(e.exception.problem, Problem.NO_ANSWER)

    def test_a_site_that_answers_with_something_else_is_trouble_not_a_crash(self):
        pretend = Pretend().topic(1, "a", 1)
        forum = self.open(pretend)
        pretend.first = lambda path: Reply("<html>We'll be back soon</html>", kind="text/html")
        with self.assertRaises(ForumError) as e:
            forum.read_topic(1, NEVER)
        self.assertEqual(e.exception.problem, Problem.TROUBLE)

    def test_a_page_for_people_is_not_the_forum_saying_no(self):
        pretend = Pretend().topic(1, "a", 1, author="ninja")
        forum = self.open(pretend)
        for status, problem in ((401, Problem.BLOCKED), (403, Problem.BLOCKED), (404, Problem.TROUBLE), (410, Problem.TROUBLE)):
            pretend.first = lambda path: Reply("<html>Just a moment...</html>", status, "text/html")
            for work in (lambda: forum.read_topic(1, NEVER), lambda: forum.find_person("ninja", NEVER), lambda: self.list(forum, "person", 0, "ninja")):
                with self.assertRaises(ForumError, msg=status) as e:
                    work()
                self.assertEqual(e.exception.problem, problem, status)


if __name__ == "__main__":
    unittest.main()
