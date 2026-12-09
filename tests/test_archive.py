"""End-to-end tests against a small fake Discourse server running on localhost."""

import json
import re
import shutil
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from discourse_keeper.cli import main

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


def post(pid, n, cooked, user="alice"):
    return {"id": pid, "post_number": n, "username": user, "name": user.title(),
            "created_at": f"2026-12-0{1 + n % 8}T10:00:00.000Z", "cooked": cooked,
            "reply_to_post_number": None}


FIRST_COOKED = (
    '<p>Hello <a href="/u/alice">@alice</a></p>'
    '<p><a class="lightbox" href="/uploads/default/original/1X/big.png" data-download-href="/uploads/short-url/x.png?dl=1">'
    '<img src="/uploads/default/optimized/1X/small.png" srcset="/uploads/default/optimized/1X/small2x.png 2x" width="10"></a></p>'
    '<p>See <a href="/t/second-topic/102/2">the other one</a> and <a href="/t/topic/999">a missing one</a>.</p>'
)

TOPICS = {
    101: {"id": 101, "title": "First topic", "slug": "first-topic", "category_id": 1,
          "created_at": "2026-12-01T10:00:00.000Z", "last_posted_at": "2026-12-05T10:00:00.000Z",
          "posts_count": 25, "tags": [],
          "posts": [post(1001, 1, FIRST_COOKED)] +
                   [post(1000 + n, n, f"<p>reply number {n}</p>", "bob") for n in range(2, 26)]},
    102: {"id": 102, "title": "Tank talk 탱크", "slug": "second-topic", "category_id": 2,
          "created_at": "2026-12-02T10:00:00.000Z", "last_posted_at": "2026-12-03T10:00:00.000Z",
          "posts_count": 2, "tags": ["tank", {"id": 7, "name": "ground", "slug": "ground"}],
          "posts": [post(2001, 1, "<p>Tiger vs Sherman</p>"), post(2002, 2, "<p>second post</p>")]},
    103: {"id": 103, "title": "Blocked by robots", "slug": "blocked", "category_id": 1,
          "created_at": "2026-12-02T10:00:00.000Z", "last_posted_at": "2026-12-02T10:00:00.000Z",
          "posts_count": 1, "tags": [], "posts": [post(3001, 1, "<p>x</p>")]},
}
LISTED = [101, 102, 103, 104]  # 104 does not exist -> 404


class FakeForum(BaseHTTPRequestHandler):
    hits = []
    throttled = set()

    def log_message(self, *args):
        pass

    def send(self, status, body, ctype="application/json", headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path, urllib.parse.parse_qs(url.query)
        FakeForum.hits.append(self.path)
        if path == "/robots.txt":
            return self.send(200, b"User-agent: *\nDisallow: /t/103\nDisallow: /u/\n", "text/plain")
        if path == "/site.json":
            return self.send(200, {"categories": [
                {"id": 1, "slug": "general", "name": "General"},
                {"id": 2, "slug": "tanks", "name": "Tanks", "parent_category_id": 1}]})
        if path == "/site/basic-info.json":
            return self.send(200, {"title": "Fake Forum", "description": "a test forum"})
        if path in ("/latest.json", "/c/general/1.json", "/c/tanks/2.json"):
            page = int(query.get("page", ["0"])[0])
            ids = LISTED if path == "/latest.json" else \
                [i for i in LISTED if TOPICS.get(i, {}).get("category_id") == (1 if "general" in path else 2)]
            chunk = ids[page * 2:page * 2 + 2]
            more = len(ids) > page * 2 + 2
            return self.send(200, {"topic_list": {
                "topics": [{"id": i, "last_posted_at": TOPICS.get(i, {}).get("last_posted_at"),
                            "posts_count": TOPICS.get(i, {}).get("posts_count", 1)} for i in chunk],
                "more_topics_url": f"{path}?page={page + 1}" if more else None}})
        m = re.fullmatch(r"/t/(\d+)\.json", path)
        if m:
            tid = int(m.group(1))
            if tid == 102 and tid not in FakeForum.throttled:
                FakeForum.throttled.add(tid)
                return self.send(429, {"errors": ["slow down"]}, headers={"Retry-After": "0"})
            t = TOPICS.get(tid)
            if not t:
                return self.send(404, {"errors": ["not found"]})
            data = {k: v for k, v in t.items() if k != "posts"}
            data["post_stream"] = {"posts": t["posts"][:20], "stream": [p["id"] for p in t["posts"]]}
            return self.send(200, data)
        m = re.fullmatch(r"/t/(\d+)/posts\.json", path)
        if m:
            wanted = {int(x) for x in query.get("post_ids[]", [])}
            posts = [p for p in TOPICS[int(m.group(1))]["posts"] if p["id"] in wanted]
            return self.send(200, {"post_stream": {"posts": posts}})
        if path.startswith("/uploads/"):
            return self.send(200, PNG, "image/png")
        return self.send(404, {"errors": ["no route"]})


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeForum)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        FakeForum.hits.clear()
        FakeForum.throttled.clear()

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def run_tool(self, *extra):
        return main(["archive", self.base, "-o", str(self.out), "--delay", "0", *extra])

    def test_full_archive(self):
        self.assertEqual(self.run_tool(), 0)
        page = (self.out / "t" / "101.html").read_text(encoding="utf-8")
        self.assertEqual(page.count('class="post"'), 25)            # posts beyond the first 20 too
        self.assertNotIn("/uploads/default", page)                  # images point to saved copies
        self.assertIn('src="../assets/', page)
        self.assertIn('href="../assets/', page)                      # lightbox full-size image
        self.assertNotIn("srcset", page)
        self.assertIn('href="../t/102.html#post_2"', page)          # link to a saved topic
        self.assertIn(f'href="{self.base}/t/topic/999"', page)      # unsaved topic stays online
        self.assertIn(f'href="{self.base}/u/alice"', page)          # other links become absolute
        self.assertEqual(len(list((self.out / "assets").iterdir())), 2)  # small + full-size

        self.assertFalse((self.out / "t" / "103.html").exists())    # robots.txt respected
        self.assertFalse(any("/t/103" in h for h in FakeForum.hits))
        self.assertFalse((self.out / "t" / "104.html").exists())    # 404 skipped
        self.assertTrue((self.out / "t" / "102.html").exists())     # retried after 429

        second = (self.out / "t" / "102.html").read_text(encoding="utf-8")
        self.assertIn("ground", second)                             # tag objects handled
        self.assertIn("General › Tanks", second)
        index = (self.out / "search-index.js").read_text(encoding="utf-8")
        self.assertIn("Tank talk 탱크", index)
        self.assertIn("Tiger vs Sherman", index)
        self.assertTrue((self.out / "c" / "2.html").exists())
        home = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("Fake Forum", home)
        self.assertIn("2 topics saved", home)

    def test_resume_skips_unchanged(self):
        self.run_tool()
        FakeForum.hits.clear()
        self.run_tool()
        fetched = [h for h in FakeForum.hits if h.startswith("/t/") or h.startswith("/uploads/")]
        self.assertEqual(fetched, ["/t/104.json"])  # only the missing topic is asked again

    def test_category_filter_and_no_images(self):
        self.assertEqual(self.run_tool("--category", "tanks", "--no-images"), 0)
        self.assertTrue((self.out / "t" / "102.html").exists())
        self.assertFalse((self.out / "t" / "101.html").exists())
        self.assertFalse(any(h.startswith("/uploads/") for h in FakeForum.hits))

    def test_max_topics(self):
        self.run_tool("--max-topics", "1")
        self.assertEqual(sorted(p.name for p in (self.out / "t").iterdir()), ["101.html"])

    def test_unknown_category_message(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_tool("--category", "nope")
        self.assertIn("general", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
