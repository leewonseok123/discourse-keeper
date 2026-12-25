"""A pretend web server and a pretend Discourse forum on this PC, so that no test touches a real forum."""

import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote


class Reply:
    def __init__(self, body=b"", status=200, kind="application/json", headers=None, hang=False, delay=0):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.status, self.kind, self.headers, self.hang, self.delay = status, kind, headers or {}, hang, delay


def error(status):
    return Reply({"errors": ["x"]}, status)


class Server:
    """answer(path) gives a Reply for every request."""

    def __init__(self, answer):
        self.requests = []          # (path, time, headers)
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.requests.append((self.path, time.monotonic(), dict(self.headers)))
                owner.connections.add(self.client_address)
                r = answer(self.path)
                time.sleep(r.delay)
                self.send_response(r.status)
                self.send_header("Content-Type", r.kind)
                self.send_header("Content-Length", str(len(r.body)))
                for k, v in r.headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(r.body[:len(r.body) // 2] if r.hang else r.body)
                if r.hang:
                    self.wfile.flush()
                    owner.closing.wait(20)
                    self.close_connection = True

        self.closing = threading.Event()
        self.connections = set()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.http.handle_error = lambda *a: None
        self.address = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def paths(self):
        return [r[0] for r in self.requests]

    def close(self):
        self.closing.set()
        self.http.shutdown()
        self.http.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def dead_address():
    """An address where nobody answers."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


class Forum:
    """Answers like the real forums do: 20 posts at first, lists in pages, no list of posts for huge topics."""

    def __init__(self, **more):
        self.title, self.needs_login, self.page_size, self.most_posts = "Tank Forum", False, 30, 1000
        self.topics, self.deleted, self.first, self.tags = {}, set(), lambda path: None, []
        self.removed = set()        # posts that the forum no longer shows anywhere
        self.changed = {}           # what the forum says differently about a post, by its number
        self.__dict__.update(more)

    def topic(self, id, title, posts, section=5, author="ninja", text=None, extra=None):
        self.topics[id] = {"title": title, "section": section, "author": author, "extra": extra or {},
                           "posts": [text(n) if text else f"<p>post {n} of {id}</p>" for n in range(1, posts + 1)]}
        return self

    def start(self):
        return Server(self.answer)

    def post(self, topic, n, raw=False):
        t = self.topics[topic]
        typed = {"raw": re.sub("<[^>]+>", "", t["posts"][n - 1])} if raw else {}
        return {**typed, "id": topic * 100000 + n, "post_number": n, "topic_id": topic, "username": t["author"] if n == 1 else f"guest{n % 7}",
                "created_at": f"2026-01-01T00:00:{n % 60:02}.000Z", "post_type": 1, "cooked": t["posts"][n - 1], **(t["extra"] if n == 1 else {}), **self.changed.get(topic * 100000 + n, {})}

    def info(self, id):
        t = self.topics[id]
        return {"id": id, "title": t["title"], "posts_count": len(t["posts"]) - sum(p // 100000 == id for p in self.removed), "last_posted_at": f"2026-01-{len(t['posts']) % 28 + 1:02}T00:00:00.000Z",
                "created_at": "2026-01-01T00:00:00.000Z", "category_id": t["section"]}

    def list(self, ids, path, following):
        page = int((re.search(r"[?&]page=(\d+)", path) or [0, 0])[1])
        ids = list(ids)
        found = {"topics": [self.info(i) for i in ids[page * self.page_size:(page + 1) * self.page_size]]}
        if len(ids) > (page + 1) * self.page_size:
            found["more_topics_url"] = f"{following}?no_definitions=true&page={page + 1}"
        return Reply({"topic_list": {**found, "top_tags": self.tags}})

    def answer(self, path):
        special = self.first(path)
        if special:
            return special
        if path == "/robots.txt":
            return Reply("User-agent: *\nDisallow: /u/\n", kind="text/plain")
        if path == "/site/basic-info.json":
            return Reply({"title": self.title, "login_required": self.needs_login})
        if self.needs_login:
            return Reply({"error_type": "not_logged_in"}, 403)
        if path == "/site.json":
            sizes = lambda s: [len(t["posts"]) for t in self.topics.values() if t["section"] == s]
            return Reply({"categories": [
                {"id": i, "name": n, "slug": f"s{i}", "parent_category_id": p, "topic_count": len(sizes(i)), "post_count": sum(sizes(i))}
                for i, n, p in ((4, "Suggestions", None), (5, "Ground", 4), (6, "Air", 4), (7, "News", None))]})
        raw = "include_raw=1" in path
        m = re.fullmatch(r"/t/(\d+)\.json(\?include_raw=1)?", path)
        if m and int(m[1]) in self.topics:
            id = int(m[1])
            posts = self.topics[id]["posts"]
            ids = [id * 100000 + n for n in range(1, len(posts) + 1)]
            stream = {"posts": [self.post(id, n, raw) for n in range(1, min(20, len(posts)) + 1) if id * 100000 + n not in self.removed]}
            if len(posts) < 10000:
                stream["stream"] = [p for p in ids if p not in self.deleted | self.removed]
            else:
                stream["isMegaTopic"] = True
            return Reply({**self.info(id), "tags": ["usa"], "post_stream": stream})
        m = re.fullmatch(r"/t/(\d+)/post_ids\.json\?post_number=1", path)
        if m:
            return Reply({"post_ids": [int(m[1]) * 100000 + n for n in range(2, len(self.topics[int(m[1])]["posts"]) + 1)]})
        m = re.match(r"/t/(\d+)/posts\.json\?", path)
        if m:
            asked = [int(i) for i in re.findall(r"post_ids(?:%5B%5D|\[\])=(\d+)", path)]
            if len(asked) > self.most_posts:
                return error(400)
            return Reply({"post_stream": {"posts": [self.post(int(m[1]), p % 100000, raw) for p in asked if p not in self.deleted | self.removed and p % 100000 <= len(self.topics[int(m[1])]["posts"])]}})
        m = re.match(r"/c/(?:s\d+/)?(\d+)\.json", path)
        if m:
            id = int(m[1])
            inside = (4, 5, 6) if id == 4 else (id,)
            return error(404) if id > 7 else self.list([i for i, t in self.topics.items() if t["section"] in inside], path, f"/c/s{id}/{id}")
        if re.match(r"/(tag/usa|tags/c/(?:s\d+/)*5/usa)\.json", path):
            return self.list(self.topics, path, "/tag/usa")
        if path.startswith("/latest.json"):
            return self.list(self.topics, path, "/latest")
        m = re.match(r"/topics/created-by/([^/?]+?)\.json", path)
        if m:
            name = unquote(m[1])
            mine = [i for i, t in self.topics.items() if t["author"] == name]
            return self.list(mine, path, f"/topics/created-by/{m[1]}") if mine or name == "quiet" else error(404)
        m = re.fullmatch(r"/user_actions\.json\?username=([^&]+)&filter=5&limit=100&offset=(\d+)", path)
        if m:       # this person answered twice in every topic of somebody else
            rows = [{"action_type": 5, "topic_id": i, "title": t["title"], "category_id": t["section"], "post_id": i * 100000 + n} for i, t in self.topics.items() if t["author"] != unquote(m[1]) for n in (3, 2) if i * 100000 + n not in self.removed]
            return Reply({"user_actions": rows[int(m[2]):int(m[2]) + 100]})
        return error(404)


def with_pictures(before=None, **more):
    """A forum whose pictures live under /img/."""
    forum = Forum(**more)
    forum.first = lambda path: (before(path) if before else None) or (Reply(PNG, kind="image/png") if path.startswith("/img/") else None)
    return forum


def img(url):
    return f'<p><img src="{url}" width="10" height="10"></p>'
