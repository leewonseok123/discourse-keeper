import unittest

from forumkeeper.links import Link, parse, understand

WT = "https://forum.warthunder.com"


class Links(unittest.TestCase):
    def check(self, text, kind, id=0, name="", base=WT):
        link, _ = parse(text)
        self.assertIsNotNone(link, text)
        self.assertEqual((link.kind, link.id, link.name, link.base), (kind, id, name, base), text)

    def test_topic(self):
        for text in (WT + "/t/the-war-thunder-forum-closure/370315", WT + "/t/the-war-thunder-forum-closure/370315/3436?u=someone", WT + "/t/370315",
                     WT + "/t/370315/12#reply", WT + "/t/-/370315", WT + "/t/370315.json", "forum.warthunder.com/t/370315",
                     "  Have a look: " + WT + "/t/abc/370315 !", "FORUM.warthunder.com/t/370315", f"[link]({WT}/t/abc/370315)", f"<{WT}/t/370315>"):
            self.check(text, "topic", 370315)

    def test_several_topics_at_once(self):
        link, left_out = parse(f"Italian ships:\n- {WT}/t/a/11\n- {WT}/t/b/12/4\n\n{WT}/t/a/11/9 https://other.example/t/x/5 {WT}/u/bob")
        self.assertEqual((link.kind, link.id, link.base, link.topics), ("topic", 11, WT, (11, 12)))
        self.assertEqual(left_out, 2)
        self.assertEqual(parse(f"{WT}/u/bob {WT}/t/a/11")[0].kind, "topic")
        self.assertEqual(parse(WT + "/t/a/11")[0].topics, (11,))

    def test_section(self):
        for text in ("/c/machinery/historical-discussion/25", "/c/machinery/historical-discussion/25/l/latest", "/c/machinery/historical-discussion/25/none"):
            self.check(WT + text, "section", 25, "historical-discussion")
        self.check(WT + "/c/7", "section", 7)
        self.check(WT + "/c/news/7?page=3", "section", 7, "news")
        self.check(WT + "/c/news/updates", "section", 0, "updates")      # an old link without a number

    def test_person(self):
        for text in ("/u/Some_One", "/u/Some_One/activity/topics", "/users/Some_One", "/u/Some_One/summary?x=1"):
            self.check(WT + text, "person", 0, "Some_One")
        self.check(WT + "/u/%E3%82%A2%E3%83%AB", "person", 0, "アル")

    def test_tag(self):
        for text in ("/tag/tank", "/tag/tank/57", "/tag/tank/l/latest", "/tags/tank"):
            self.check(WT + text, "tag", 0, "tank")
        self.check(WT + "/tags/c/suggestions/ground/33/usa", "tag", 33, "usa")
        # How the list was filtered or sorted stands at the end of the address, and is not the name of the tag.
        for tail in ("/l/latest", "/l/top?period=all", "/none", "/l/latest.json", "/none/l/top"):
            self.check(WT + "/tags/c/suggestions/ground/33/usa" + tail, "tag", 33, "usa")
        self.check(WT + "/tag/usa/l/latest", "tag", 0, "usa")
        for name in ("latest", "top", "none", "l"):             # a tag may really be called so
            self.check(WT + "/tags/c/suggestions/33/" + name, "tag", 33, name)
        self.check(WT + "/tags/c/suggestions/33/none/usa", "tag", 33, "usa")

    def test_forum(self):
        for text in (WT, WT + "/", "FORUM.warthunder.com", WT + "/latest", WT + "/categories?x=1", WT + "/search?q=tiger"):
            self.check(text, "forum")
        self.check("https://us.forums.blizzard.com/en/wow/t/hello/5", "topic", 5, base="https://us.forums.blizzard.com/en/wow")
        self.check("http://127.0.0.1:8080/t/5", "topic", 5, base="http://127.0.0.1:8080")

    def test_not_a_link(self):
        for text in ("", "   ", "hello world", "https://", WT + "/t/", WT + "/t/no-number"):
            self.assertIsNone(parse(text)[0], text)

    def test_a_name_or_a_link(self):
        for text, name in (("Ninja", "Ninja"), ("@Ninja", "Ninja"), ("  Ninja_12 ", "Ninja_12"), ("john.smith", "john.smith"), ("Max.de", "Max.de"), ("탱크", "탱크"), ("Red Baron", "Red Baron")):
            self.assertEqual(understand(text), (name, 0), text)
        for text in ("forum.warthunder.com", "meta.discourse.org", WT, "forum.example.de/t/5", "www.example.xyz"):
            self.assertIsInstance(understand(text)[0], Link, text)
        self.assertIsNone(understand("  ")[0])
        self.assertIsNone(understand("https://")[0])
