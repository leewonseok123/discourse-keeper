import gzip
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fake import PNG, Reply, Server, dead_address, error
from forumkeeper.web import UNSAFE, NotAllowed, Robots, Stopped, TooBig, Web, WebError, _Request, _Socket

NEVER = threading.Event()
HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: %d\r\n\r\n"


class Raw:
    """A server that sends exactly what it is told to, down to the single byte. Without talk it says nothing at all."""

    def __init__(self, talk=None):
        self.talk, self.done = talk, threading.Event()
        self.socket = socket.create_server(("127.0.0.1", 0), backlog=50)
        self.port = self.socket.getsockname()[1]
        self.address = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                peer = self.socket.accept()[0]
            except OSError:
                return
            threading.Thread(target=self._serve, args=(peer,), daemon=True).start()

    def _serve(self, peer):
        with peer:
            try:
                if self.talk:
                    peer.recv(65536)        # the request
                    self.talk(peer, self.done)
                else:
                    self.done.wait(20)
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.done.set()
        self.socket.close()


def drip(data: bytes, at_once: int = 0):
    """Sends the first bytes at once and then one every 0.2 seconds."""
    def talk(peer, done):
        peer.sendall(data[:at_once])
        for i in range(at_once, len(data)):
            if done.wait(0.2):
                return
            peer.sendall(data[i:i + 1])
        done.wait(20)
    return talk


def background(work):
    """Runs work in a thread of its own; the list receives its result or its exception."""
    got = []

    def run():
        try:
            got.append(work())
        except BaseException as e:
            got.append(e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, got


def never_connected(read, write, failed, seconds):
    time.sleep(seconds)
    return [], [], []


def addresses(*ports):
    """What a name with several addresses looks like."""
    return lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)) for port in ports]


def quick():
    web = Web(page_gap=0, file_gap=0, backoff=0.005)
    web.at_home = True          # the servers of these tests are on this PC
    return web


class Pages(unittest.TestCase):
    def test_one_request_per_gap(self):
        with Server(lambda p: Reply({})) as server:
            web = Web(page_gap=0.15)
            threads = [threading.Thread(target=web.page, args=(f"{server.address}/{n}.json", 0, NEVER)) for n in range(4)]
            [t.start() for t in threads], [t.join() for t in threads]
            times = sorted(t for p, t, _ in server.requests if p != "/robots.txt")
            for a, b in zip(times, times[1:]):
                self.assertGreater(b - a, 0.12)

    def test_waits_as_long_as_the_server_asks(self):
        answers = [Reply(status=429, headers={"Retry-After": "1"}), Reply({"ok": True})]
        with Server(lambda p: error(404) if p == "/robots.txt" else answers.pop(0)) as server:
            web, told = quick(), []
            web.on_wait = lambda host, seconds: told.append(seconds)
            start = time.monotonic()
            self.assertIn("ok", web.page(server.address + "/a.json", 3, NEVER).text)
            self.assertGreaterEqual(time.monotonic() - start, 1)
            self.assertEqual(told, [1])

    def test_tries_again_after_a_hiccup_but_not_after_not_found(self):
        answers = [error(502), error(502), Reply({})]
        with Server(lambda p: answers.pop(0) if p == "/a.json" else error(404)) as server:
            web = quick()
            web.page(server.address + "/a.json", 3, NEVER)
            with self.assertRaises(WebError) as e:
                web.page(server.address + "/gone.json", 3, NEVER)
            self.assertEqual((e.exception.status, server.paths.count("/gone.json")), (404, 1))

    def test_keeps_one_connection_open_and_survives_when_the_server_closes_it(self):
        with Server(lambda p: Reply({}, headers={"Connection": "close"} if p == "/3.json" else {})) as server:
            web = quick()
            for n in range(6):
                web.page(f"{server.address}/{n}.json", 0, NEVER)
            self.assertLessEqual(len(server.connections), 2)

    def test_stopping_does_not_wait_for_the_pause_to_end(self):
        with Server(lambda p: error(404) if p == "/robots.txt" else Reply(status=429, headers={"Retry-After": "60"})) as server:
            stop = threading.Event()
            threading.Timer(0.3, stop.set).start()
            start = time.monotonic()
            with self.assertRaises(Stopped):
                quick().page(server.address + "/a.json", 3, stop)
            self.assertLess(time.monotonic() - start, 2)

    def test_reads_compressed_answers_and_follows_redirects(self):
        def answer(path):
            if path == "/old.json":
                return Reply(status=301, headers={"Location": "/new.json?a=1"})
            return Reply(gzip.compress("{\"a\": \"탱크\"}".encode()), headers={"Content-Encoding": "gzip"}) if path == "/new.json?a=1" else error(404)
        with Server(answer) as server:
            got = quick().page(server.address + "/old.json", 0, NEVER)
            self.assertEqual((got.text, got.url), ('{"a": "탱크"}', server.address + "/new.json?a=1"))
            self.assertIn("gzip", server.requests[-1][2]["Accept-Encoding"])

    def test_knows_whether_a_refusal_is_the_forums_own(self):
        own = json.dumps({"errors": ["The requested URL or resource could not be found."], "error_type": "not_found"}).encode()
        guard = {"type": "https://developers.cloudflare.com/support/", "title": "Error 1020: Access denied", "status": 403, "error_code": 1020}
        packed = {"Content-Encoding": "gzip"}
        cases = {"/own": (Reply(own, 404), False), "/packed": (Reply(gzip.compress(own), 403, headers=packed), False),
                 "/login": (Reply({"error_type": "not_logged_in"}, 403), False), "/guard": (Reply(guard, 403), True),
                 "/page": (Reply("<html>no</html>", 403, "text/html"), True), "/empty": (Reply(status=404), True), "/list": (Reply(["errors"], 410), True),
                 "/badly-packed": (Reply(b"\x1f\x8bnot packed", 401, headers=packed), True), "/bottomless": (Reply("[" * 60000, 403), True)}
        with Server(lambda p: cases[p][0] if p in cases else error(404)) as server:
            web = quick()
            for path, (_, foreign) in cases.items():
                with self.subTest(path):
                    with self.assertRaises(WebError) as e:
                        web.page(server.address + path, 0, NEVER)
                    self.assertEqual(e.exception.foreign, foreign)

    def test_the_pause_that_robots_txt_asks_for_holds_for_files_too(self):
        robots = "User-agent: *\nCrawl-delay: 0.3\n"
        with tempfile.TemporaryDirectory() as folder, Server(lambda p: Reply(robots, kind="text/plain") if p == "/robots.txt" else Reply(PNG, kind="image/png") if p.endswith(".png") else Reply({})) as server:
            web = quick()
            web.page(server.address + "/x.json", 0, NEVER)
            for name in ("a", "b"):
                web.file(f"{server.address}/{name}.png", Path(folder) / name, 1000, NEVER)
            times = [t for p, t, _ in server.requests if p.endswith(".png")]
        self.assertGreaterEqual(times[1] - times[0], 0.25)

    def test_a_redirect_does_not_lead_where_robots_txt_says_not_to(self):
        def answer(path):
            if path == "/robots.txt":
                return Reply("User-agent: *\nDisallow: /secret/\n", kind="text/plain")
            if path.startswith("/open"):
                return Reply(status=302, headers={"Location": "/secret/a"})
            return Reply({})
        with tempfile.TemporaryDirectory() as folder, Server(answer) as server:
            web = quick()
            with self.assertRaises(NotAllowed):
                web.page(server.address + "/open.json", 0, NEVER)
            with self.assertRaises(NotAllowed):
                web.file(server.address + "/open.png", Path(folder) / "a", 1000, NEVER)
            self.assertEqual([p for p in server.paths if p.startswith("/secret/")], [])

    def test_respects_robots_txt(self):
        with Server(lambda p: Reply("User-agent: *\nDisallow: /secret/\n", kind="text/plain") if p == "/robots.txt" else Reply({})) as server:
            web = quick()
            web.page(server.address + "/open.json", 0, NEVER)
            with self.assertRaises(NotAllowed):
                web.page(server.address + "/secret/a.json", 0, NEVER)
            self.assertEqual(server.paths, ["/robots.txt", "/open.json"])


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def test_a_fitting_ending_and_strange_addresses(self):
        with Server(lambda p: Reply(PNG, kind="image/webp" if "webp" in p else "image/png")) as server:
            web, save = quick(), lambda url, name: web.file(server.address + url, self.path / name, 1000, NEVER).name
            self.assertEqual(save("/pic.JPG?x=1", "1"), "1.jpg")
            self.assertEqual(save("/webp/no-ending", "2"), "2.webp")
            self.assertEqual(save("/탱크 1.png", "3"), "3.png")
            self.assertEqual(save("/a%20b.png", "4"), "4.png")
            self.assertIn("/%ED%83%B1%ED%81%AC%201.png", server.paths)
            self.assertIn("/a%20b.png", server.paths)
            self.assertEqual((self.path / "1.jpg").read_bytes(), PNG)

    def test_a_file_is_on_the_disk_before_it_gets_its_name(self):
        done, fsync, rename = [], os.fsync, os.replace
        with Server(lambda p: Reply(PNG, kind="image/png")) as server, patch("os.fsync", lambda f: (done.append("on the disk"), fsync(f))), patch("os.replace", lambda a, b: (done.append("named"), rename(a, b))):
            quick().file(server.address + "/a.png", self.path / "a", 1000, NEVER)
        self.assertEqual(done, ["on the disk", "named"])

    def test_too_big_files_and_error_pages_leave_nothing_behind(self):
        with Server(lambda p: Reply(b"x" * 5000, kind="image/png") if p == "/big.png" else Reply("<html>removed</html>", kind="text/html; charset=utf-8")) as server:
            with self.assertRaises(TooBig):
                quick().file(server.address + "/big.png", self.path / "a", 1000, NEVER)
            with self.assertRaises(WebError) as e:              # "please sign in", "not in your country"
                quick().file(server.address + "/other.png", self.path / "b", 1000, NEVER)
            self.assertEqual((e.exception.status, list(self.path.iterdir())), (403, []))

    def test_only_imgur_shows_a_picture_to_say_that_one_is_gone(self):
        answer = lambda p: Reply(status=302, headers={"Location": "/removed.png"}) if p == "/abc.png" else Reply(PNG, kind="image/png")
        real = socket.getaddrinfo
        here = lambda host, *a, **k: real("127.0.0.1" if str(host).endswith("imgur.com") else host, *a, **k)
        with Server(answer) as server, patch("forumkeeper.web.getproxies", dict), patch("socket.getaddrinfo", here):
            port = server.address.rsplit(":", 1)[1]
            for host in ("i.imgur.com", "imgur.com"):
                with self.assertRaises(WebError) as e:
                    quick().file(f"http://{host}:{port}/abc.png", self.path / "a", 1000, NEVER)
                self.assertEqual((e.exception.status, list(self.path.iterdir())), (410, []))
            for n, host in enumerate(("127.0.0.1", "localhost")):
                quick().file(f"http://{host}:{port}/abc.png", self.path / str(n), 1000, NEVER)
        self.assertEqual(sorted(p.name for p in self.path.iterdir()), ["0.png", "1.png"])

    def test_leaves_out_files_that_could_run_when_opened(self):
        with Server(lambda p: Reply("<svg onload='alert(1)'/>", kind="image/svg+xml" if "kind" in p else "image/png")) as server:
            for name in ("/kind", "/kind.png", "/a.svg", "/a.SVG?x=1"):
                with self.assertRaises(WebError) as e:
                    quick().file(server.address + name, self.path / "a", 1000, NEVER)
                self.assertEqual((e.exception.status, list(self.path.iterdir())), (UNSAFE, []), name)

    def test_a_post_cannot_reach_into_the_home_network(self):
        web = Web(page_gap=0, file_gap=0, backoff=0.005)
        with Server(lambda p: Reply(PNG, kind="image/png")) as router:
            for address in (router.address, router.address.replace("127.0.0.1", "localhost")):
                with self.assertRaises(WebError) as e:
                    web.file(address + "/cgi-bin/reboot.png", self.path / "a", 1000, NEVER)
                self.assertEqual((e.exception.status, router.paths), (403, []))
            # A forum that is in the same network itself is another matter.
            with Server(lambda p: Reply("{}")) as forum:
                web.page(forum.address + "/site.json", 0, NEVER)
                self.assertEqual(web.file(router.address + "/a.png", self.path / "a", 1000, NEVER).name, "a.png")

    def test_a_forum_on_the_internet_cannot_send_us_into_the_home_network(self):
        with Server(lambda p: Reply(PNG, kind="image/png") if p.endswith(".png") else Reply({"title": "Router"})) as router, \
                Server(lambda p: error(404) if p == "/robots.txt" else Reply(status=302, headers={"Location": router.address + "/reboot"})) as forum:
            web = Web(page_gap=0, file_gap=0, backoff=0.005)
            web.page(router.address + "/site.json", 0, NEVER)          # a forum at home, seen before: its connection stays open
            asked = len(router.paths)
            out, real = int(forum.address.rsplit(":", 1)[1]), socket.socket.getpeername

            def far_away(sock):                 # this server counts as one on the internet
                address = real(sock)
                return ("8.8.8.8", address[1]) if address[1] == out else address
            with patch.object(_Socket, "getpeername", far_away):
                with self.assertRaises(WebError) as e:
                    web.page(forum.address + "/x.json", 0, NEVER)
                self.assertEqual((e.exception.status, e.exception.foreign, len(router.paths)), (403, True, asked))
                with self.assertRaises(WebError):
                    web.file(router.address + "/a.png", self.path / "a", 1000, NEVER)
                self.assertEqual(len(router.paths), asked)

    def test_a_redirected_request_waits_for_its_turn_too(self):
        with Server(lambda p: Reply(status=302, headers={"Location": "/a.png"}) if p.startswith("/short/") else Reply(PNG, kind="image/png")) as server:
            web = Web(page_gap=0, file_gap=0.15, backoff=0.005)
            web.at_home = True
            for n in range(3):
                web.file(f"{server.address}/short/{n}", self.path / str(n), 1000, NEVER)
            times = sorted(t for _, t, _ in server.requests)
            self.assertEqual(len(times), 6)
            for a, b in zip(times, times[1:]):
                self.assertGreater(b - a, 0.12)

    def test_who_waits_for_a_turn_heeds_a_pause_that_was_asked_for_meanwhile(self):
        answers = [Reply(status=429, headers={"Retry-After": "1"})]
        with Server(lambda p: answers.pop() if answers else Reply(PNG, kind="image/png")) as server:
            web = Web(page_gap=0, file_gap=0.3, backoff=0.005)
            web.at_home = True
            web._server(server.address).answers = True          # so that the file is asked for again
            threads = [threading.Thread(target=web.file, args=(f"{server.address}/{n}.png", self.path / str(n), 1000, NEVER)) for n in range(3)]
            [t.start() for t in threads], [t.join() for t in threads]
            first, *others = sorted(t for _, t, _ in server.requests)
            self.assertEqual(len(others), 3)
            self.assertGreater(min(others) - first, 0.95)

    def test_a_dead_host_is_given_up_quickly_and_only_once(self):
        web, dead = quick(), dead_address()
        with self.assertRaises(WebError) as e:
            web.file(dead + "/1.png", self.path / "1", 1000, NEVER)
        self.assertEqual(e.exception.status, 0)
        start = time.monotonic()
        for n in range(50):
            with self.assertRaises(WebError):
                web.file(f"{dead}/{n}.png", self.path / "x", 1000, NEVER)
        self.assertLess(time.monotonic() - start, 0.5)

    def test_a_server_that_stops_in_the_middle_does_not_block_forever(self):
        with Server(lambda p: Reply(b"x" * 5000, kind="image/png", hang=True)) as server:
            web = quick()
            web.silence = 0.3
            start = time.monotonic()
            with self.assertRaises(WebError):
                web.file(server.address + "/a.png", self.path / "a", 100000, NEVER)
            self.assertLess(time.monotonic() - start, 5)
            self.assertEqual(list(self.path.iterdir()), [])


class Stopping(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def stops(self, web, work, after=0.4):
        """work(stop) waits for a server, and pressing Stop ends that within a second."""
        stop = threading.Event()
        thread, got = background(lambda: work(stop))
        time.sleep(after)
        self.assertEqual(got, [])           # it is really waiting
        start = time.monotonic()
        stop.set()
        web.hang_up(stop)
        thread.join(3)
        self.assertEqual([type(x) for x in got], [Stopped], got)
        self.assertLess(time.monotonic() - start, 1)
        return got

    def test_a_server_that_says_nothing(self):
        with Raw() as server:
            web = quick()
            self.stops(web, lambda stop: web.file(server.address + "/a.png", self.path / "a", 1000, stop))
            self.stops(web, lambda stop: web.page(server.address + "/a.json", 3, stop))

    def test_a_server_that_sends_one_byte_at_a_time(self):
        for what, at_once in (("the headers", 0), ("the file", len(HEAD % 100000))):
            with self.subTest(what), Raw(drip(HEAD % 100000 + b"x" * 1000, at_once)) as server:
                web = quick()
                self.stops(web, lambda stop: web.file(server.address + "/a.png", self.path / "a", 100000, stop), 0.7)
                self.assertEqual(list(self.path.iterdir()), [])

    def test_the_look_up_of_a_name(self):
        looking, real = threading.Event(), socket.getaddrinfo

        def slow(host, *more, **named):         # Windows can take 15 seconds to say that there is no such name
            if host == "long-gone.invalid":
                looking.wait(5)
                raise socket.gaierror(11001, "getaddrinfo failed")
            return real(host, *more, **named)
        with patch("socket.getaddrinfo", slow):
            web = quick()
            self.addCleanup(looking.set)
            self.stops(web, lambda stop: web.file("http://long-gone.invalid/a.png", self.path / "a", 1000, stop))
            looking.set()
            with self.assertRaises(WebError) as e:          # and without Stop its answer is heard
                web.file("http://long-gone.invalid/a.png", self.path / "a", 1000, NEVER)
            self.assertEqual(e.exception.status, 0)

    def test_the_greeting_of_a_secure_connection(self):
        with Raw() as server:
            web = quick()
            self.stops(web, lambda stop: web.file(f"https://127.0.0.1:{server.port}/a.png", self.path / "a", 1000, stop))

    def test_a_proxy_that_says_nothing(self):
        with Raw() as server, patch("forumkeeper.web.proxy_bypass", lambda host: False), \
                patch("forumkeeper.web.getproxies", lambda: {"http": server.address, "https": server.address}):
            web = quick()
            for url in ("http://forum.example/a.png", "https://forum.example/a.png"):
                with self.subTest(url):
                    self.stops(web, lambda stop: web.file(url, self.path / "a", 1000, stop))

    def test_a_connection_that_is_still_being_made(self):
        with Raw() as server, patch("forumkeeper.web.select", SimpleNamespace(select=never_connected)):
            web = quick()
            self.stops(web, lambda stop: web.file(server.address + "/a.png", self.path / "a", 1000, stop))

    def test_only_the_requests_of_its_own_job(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with Server(lambda p: release.wait(10) and Reply(PNG, kind="image/png")) as server:
            web, mine, other = quick(), threading.Event(), threading.Event()
            jobs = [background(lambda n=n: web.file(f"{server.address}/{n}.png", self.path / str(n), 1000, mine)) for n in range(8)]
            thread, got = background(lambda: web.file(server.address + "/other.png", self.path / "other", 1000, other))
            for _ in range(100):
                if len(server.requests) == 9:
                    break
                time.sleep(0.02)
            self.assertEqual(len(server.requests), 9)
            start = time.monotonic()
            mine.set()
            web.hang_up(mine)
            for job, _ in jobs:
                job.join(max(0, start + 1 - time.monotonic()))
            self.assertEqual([[type(x) for x in g] for _, g in jobs], [[Stopped]] * 8)
            self.assertEqual(got, [])
            release.set()
            thread.join(3)
            self.assertEqual([x.name for x in got], ["other.png"])

    def test_the_connection_of_a_stopped_request_is_closed(self):
        closed = threading.Event()

        def talk(peer, done):
            peer.sendall(HEAD % len(PNG) + PNG)
            peer.recv(65536)            # the second request, which gets no answer
            if not peer.recv(65536):
                closed.set()

        with Raw(talk) as server:
            web = quick()
            web.file(server.address + "/a.png", self.path / "a", 1000, NEVER)
            self.stops(web, lambda stop: web.file(server.address + "/b.png", self.path / "b", 1000, stop))
            self.assertTrue(closed.wait(2))

    def test_also_a_connection_that_the_server_wanted_closed(self):
        closed = threading.Event()

        def talk(peer, done):
            peer.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: image/png\r\nContent-Length: 1000\r\n\r\n")
            try:
                peer.recv(65536)
            except ConnectionError:
                pass
            closed.set()

        with Raw(talk) as server:
            web = quick()
            got = self.stops(web, lambda stop: web.file(server.address + "/a.png", self.path / "a", 10000, stop))
            self.assertTrue(closed.wait(2), got)         # got still holds the exception, so nothing was merely forgotten

    def test_a_connection_that_waits_for_the_next_job_is_left_alone(self):
        with Server(lambda p: Reply(PNG, kind="image/png")) as server:
            web, first = quick(), threading.Event()
            web.file(server.address + "/a.png", self.path / "a", 1000, first)
            first.set()
            web.hang_up(first)
            web.file(server.address + "/b.png", self.path / "b", 1000, NEVER)
            self.assertEqual(len(server.connections), 1)

    def test_another_jobs_robots_txt_is_not_waited_for(self):
        with Raw() as server:
            web, first = quick(), threading.Event()
            thread, got = background(lambda: web.page(server.address + "/a.json", 0, first))
            time.sleep(0.3)             # by now it is the one that reads robots.txt
            self.stops(web, lambda stop: web.page(server.address + "/b.json", 0, stop))
            self.assertEqual(got, [])
            first.set()
            web.hang_up(first)
            thread.join(3)

    def test_what_goes_wrong_while_stopping_is_not_the_servers_fault(self):
        web, stop, url = quick(), threading.Event(), "http://127.0.0.1:9/a.json"

        def cut(*_):
            stop.set()
            raise ConnectionResetError

        with patch.object(web, "_open", cut), self.assertRaises(Stopped):
            web.page(url, 0, stop)
        self.assertFalse(web._server(url).dead)


class Patience(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def test_gives_up_on_a_server_that_is_too_slow(self):
        def talk(peer, done):           # not one byte at a time: some virus scanners hold those back, and then even the headers may come late
            peer.sendall(HEAD % 100000)
            done.wait(20)

        with Raw(talk) as server:
            web = Web(page_gap=0, file_gap=0, backoff=0.005, slow_after=0.5)
            web.at_home = True
            start = time.monotonic()
            with self.assertRaises(WebError) as e:
                web.file(server.address + "/a.png", self.path / "a", 100000, NEVER)
            self.assertEqual((e.exception.status, list(self.path.iterdir())), (0, []))
            self.assertLess(time.monotonic() - start, 5)

    def test_a_server_that_pauses_is_waited_for(self):
        def talk(peer, done):
            peer.sendall(HEAD % 4000)
            for _ in range(4):
                done.wait(0.5)
                peer.sendall(b"x" * 1000)
            done.wait(20)

        with Raw(talk) as server:
            self.assertEqual(quick().file(server.address + "/a.png", self.path / "a", 100000, NEVER).stat().st_size, 4000)

    def test_only_the_average_speed_counts(self):
        fast, slow = _Request(NEVER, 1, Web(slow_after=0.2)), _Request(NEVER, 1, Web(slow_after=0.2))
        slow.receive(lambda: 100)
        for _ in range(4):
            fast.receive(lambda: 500)           # well over 1000 bytes a second
            time.sleep(0.1)
        fast.receive(lambda: 1)
        with self.assertRaises(OSError):
            slow.receive(lambda: 100)

    def test_all_addresses_of_a_name_share_one_time_limit(self):
        with Raw() as server, patch("socket.getaddrinfo", addresses(server.port, server.port, server.port)), \
                patch("forumkeeper.web.select", SimpleNamespace(select=never_connected)):
            web = quick()
            web.silence, web.connect, web.connect_all = 3, 0.5, 0.7
            start = time.monotonic()
            with self.assertRaises(WebError) as e:
                web.file(server.address + "/a.png", self.path / "a", 1000, NEVER)
            self.assertEqual(e.exception.status, 0)
            self.assertTrue(1.3 < time.monotonic() - start < 2.3, time.monotonic() - start)          # two tries of 0.7 s, not of 1.5 s

    def test_the_next_address_is_tried_when_one_refuses(self):
        with Server(lambda p: Reply(PNG, kind="image/png")) as server:
            ports = [int(a.rsplit(":", 1)[1]) for a in (dead_address(), server.address)]
            unknown = (9999, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 1))          # a kind of network that this PC does not have
            with patch("socket.getaddrinfo", lambda *a, **k: [unknown, *addresses(*ports)()]):
                self.assertEqual(quick().file(server.address + "/a.png", self.path / "a", 1000, NEVER).name, "a.png")


class StrangeAnswersAndAddresses(unittest.TestCase):
    NOWHERE = ("https:///x.png", "http://[::1", "https://a:99999/x", "http://a:x/", "http://a:0/x", "http://" + "a" * 70 + ".com/x.png", "http://" + "abcdefg." * 40 + "com/x.png",
               "http://a..b/x.png", "http://\ue000.com/x.png", "http://exa mple.com/x.png", "mailto:someone@example.com", "ftp://example.com/x.png", "http://example.com/\ud800.png")

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def test_addresses_that_lead_nowhere(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("something was sent")):
            for url in self.NOWHERE:
                for status, ask in ((404, lambda: quick().file(url, self.path / "a", 1000, NEVER)), (0, lambda: quick().page(url, 0, NEVER))):
                    with self.subTest(url=ascii(url), status=status):
                        with self.assertRaises(WebError) as e:
                            ask()
                        self.assertEqual(e.exception.status, status)

    def test_unusual_but_sound_addresses_are_tried(self):
        with patch("socket.getaddrinfo", side_effect=OSError("asked")):
            for url in ("https://b\u00fccher.example/x.png", "https://a_b.example./x.png", "http://[::1]:1/x.png", "http://user@example.com:8080/x.png", "HTTPS://Example.COM/x.png"):
                with self.subTest(url=ascii(url)):
                    with self.assertRaises(WebError) as e:
                        quick().file(url, self.path / "a", 1000, NEVER)
                    self.assertEqual(e.exception.status, 0)

    def test_a_redirect_to_nowhere(self):
        for target in ("http://[::1", "https:///x.png", "ftp://127.0.0.1:1/x.png", "http://a..b/x.png", "https://a:99999/x"):
            with self.subTest(target), Server(lambda p: error(404) if p == "/robots.txt" else Reply(status=302, headers={"Location": target})) as server:
                for status, ask in ((404, lambda: quick().file(server.address + "/a.png", self.path / "a", 1000, NEVER)), (0, lambda: quick().page(server.address + "/a.json", 0, NEVER))):
                    with self.assertRaises(WebError) as e:
                        ask()
                    self.assertEqual(e.exception.status, status)

    def test_a_length_that_is_nonsense(self):
        for length in (b"abc", b"-5", b"1e3", b""):
            head = b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: " + length + b"\r\n\r\n"
            with self.subTest(length), Raw(lambda peer, done: peer.sendall(head + PNG)) as server:
                with self.assertRaises(WebError) as e:
                    quick().file(server.address + "/a.png", self.path / "a", 1000, NEVER)
                self.assertEqual((e.exception.status, list(self.path.iterdir())), (0, []))

    def test_half_a_compressed_answer_is_not_a_whole_one(self):
        half = gzip.compress(str(list(range(2000))).encode())[:-20]
        with Server(lambda p: error(404) if p == "/robots.txt" else Reply(half, headers={"Content-Encoding": "gzip"})) as server:
            with self.assertRaises(WebError) as e:
                quick().page(server.address + "/a.json", 0, NEVER)
            self.assertEqual(e.exception.status, 0)

    def test_a_socks_proxy_is_passed_by(self):
        socks = {"http": "socks4://127.0.0.1:1", "https": "socks4://127.0.0.1:1"}
        with patch("forumkeeper.web.proxy_bypass", lambda host: False), patch("forumkeeper.web.getproxies", lambda: socks), \
                Server(lambda p: Reply(PNG, kind="image/png")) as server:
            self.assertEqual(quick().file(server.address + "/a.png", self.path / "a", 1000, NEVER).name, "a.png")
            self.assertEqual(server.paths, ["/a.png"])

    def test_an_http_proxy_is_used(self):
        with Server(lambda p: Reply(PNG, kind="image/png")) as proxy:
            for named in (proxy.address, proxy.address.partition("//")[2]):
                with patch("forumkeeper.web.proxy_bypass", lambda host: False), patch("forumkeeper.web.getproxies", lambda: {"http": named}):
                    quick().file("http://forum.example/a.png", self.path / "a", 1000, NEVER)
            self.assertEqual(proxy.paths, ["http://forum.example/a.png"] * 2)

    def test_two_threads_reaching_for_the_last_open_connection(self):
        class Taken(list):
            def __bool__(self):
                return True             # another thread took it right after we looked

        with Server(lambda p: Reply(PNG, kind="image/png")) as server:
            web = quick()
            web._server(server.address).idle = Taken()
            self.assertEqual(web.file(server.address + "/a.png", self.path / "a", 1000, NEVER).name, "a.png")


class RobotsTxt(unittest.TestCase):
    TEXT = ("User-agent: *\nDisallow: /admin/\nDisallow: /u/\nDisallow: /search\nDisallow: /t/*/*.rss\nDisallow: /*?api_key*\nAllow: /u/public\n"
            "Crawl-delay: 2\n\nUser-agent: BadBot\nDisallow: /\n")

    def test_the_longest_rule_decides(self):
        robots = Robots(self.TEXT)
        for path, allowed in (("/t/5.json", True), ("/u/someone.json", False), ("/u/public", True), ("/search?q=x", False), ("/t/name/5.rss", False),
                              ("/latest.json?api_key=1", False), ("/latest.json?page=1", True), ("/", True)):
            self.assertEqual(robots.allows(path), allowed, path)
        self.assertEqual(robots.delay, 2)

    def test_groups_and_endings(self):
        self.assertFalse(Robots("User-agent: BadBot\nUser-agent: ForumKeeper\nDisallow: /\n\nUser-agent: *\nDisallow:\n").allows("/t/1.json"))
        ending = Robots("User-agent: *\r\nDisallow: /*.json$ # no data\r\n")
        self.assertFalse(ending.allows("/t/1.json"))
        self.assertTrue(ending.allows("/t/1.json?page=1"))
        self.assertTrue(Robots("").allows("/anything"))
