"""Downloads slowly on purpose: a pause between requests to the same server, a longer one when it is busy."""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import select
import socket
import ssl
import threading
import time
import zlib
from contextlib import suppress
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import partial
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass

from . import __version__
from .files import replace

NAME = "ForumKeeper"
AGENT = f"{NAME}/{__version__} (+https://github.com/leewonseok123/discourse-keeper)"
SLICE = 0.2     # Windows cannot interrupt a wait from outside, so we wait this long at a time and look whether Stop was pressed
_now = threading.local()        # .request is what this thread is asking a server for at the moment


class WebError(Exception):
    """The server said no (its status code) or did not answer at all (0)."""

    def __init__(self, status: int, url: str, reason: object = "", foreign: bool = False):
        super().__init__(f"{status or 'no answer'}: {url} {reason}".strip())
        self.status = status
        self.foreign = foreign      # a refusal that is not the forum's own answer, so perhaps it is from a guard in front of the forum


UNSAFE = 415
GATES = (502, 504, *range(520, 525))    # what a gate in front of a server says when it cannot get an answer through it


class NotAllowed(Exception):
    """robots.txt asks programs not to read this address."""


class TooBig(Exception):
    pass


class Stopped(Exception):
    """Somebody pressed Stop."""


class CannotWrite(Exception):
    """The disk is full, or something else on this PC keeps us from writing."""


class _Busy(Exception):
    def __init__(self, status: int, pause: float | None):
        self.status, self.pause = status, pause


@dataclass
class Answer:
    text: str
    url: str        # the address after any redirects


class _Server:
    def __init__(self):
        self.lock = threading.Lock()
        self.robots_lock = threading.Lock()
        self.next = 0.0             # when the next request may start
        self.rest = 0.0             # until when it asked to be left alone
        self.robots: Robots | None = None
        self.answers = False        # it has answered at least once
        self.dead = False           # it never did, so do not wait for it again
        self.idle: list = []        # open connections that can be used again


class _Request:
    """One request of one thread: what stops it, and how patient it is with the server."""

    def __init__(self, stop: threading.Event, quiet: float, web: Web):
        self.stop, self.quiet = stop, quiet
        self.slow_after, self.slowest = web.slow_after, web.slowest
        self.since, self.got = 0.0, 0       # when the first byte came, and how many came since

    def wait(self, work, *values):
        """Calls work, which waits at most SLICE, again and again until it is done, stopped or silent for too long."""
        end = time.monotonic() + self.quiet
        while True:
            if self.stop.is_set():
                raise Stopped
            # Looked at while waiting too: a virus scanner may hold back what has arrived until there is all of it.
            passed = time.monotonic() - self.since if self.since else 0
            if passed > self.slow_after and self.got < passed * self.slowest:
                raise OSError("the server sends too slowly")
            try:
                return work(*values)
            except TimeoutError:
                if time.monotonic() >= end:
                    raise

    def receive(self, work, *values) -> int:
        count = self.wait(work, *values)
        self.since = self.since or time.monotonic()
        self.got += count
        return count


class _Socket(socket.socket):
    def recv_into(self, *values):
        return _now.request.receive(super().recv_into, *values)


class _SecureSocket(ssl.SSLSocket):
    def recv_into(self, *values):
        return _now.request.receive(super().recv_into, *values)

    def do_handshake(self, *values):
        _now.request.wait(super().do_handshake, *values)


def _addresses(address, stop: threading.Event) -> list:
    """socket.getaddrinfo, without making Stop wait for it: Windows can take 15 seconds to say that there is no such name."""
    found: list = []

    def look():
        try:
            found.append(socket.getaddrinfo(*address, type=socket.SOCK_STREAM))
        except BaseException as e:
            found.append(e)
    thread = threading.Thread(target=look, daemon=True)         # left behind after Stop, it does not keep the program open
    thread.start()
    while thread.is_alive():
        thread.join(SLICE)
        if stop.is_set():
            raise Stopped
    if isinstance(found[0], BaseException):
        raise found[0]
    return found[0]


def _dial(address, timeout=None, source=None, *, within: float) -> _Socket:
    """socket.create_connection, but with one time limit for all addresses of a name together, and Stop is noticed."""
    request, end = _now.request, time.monotonic() + within
    problem = OSError("no address")
    for family, kind, protocol, _, place in _addresses(address, request.stop):
        if time.monotonic() >= end:
            break
        sock = None
        try:
            sock = _Socket(family, kind, protocol)
            sock.setblocking(False)
            try:
                sock.connect(place)
            except BlockingIOError:
                pass
            last = min(end, time.monotonic() + request.quiet)
            while not any(select.select((), (sock,), (sock,), SLICE)):      # Windows reports a refusal in the third list
                if request.stop.is_set():
                    raise Stopped
                if time.monotonic() >= last:
                    raise TimeoutError("no connection")
            if code := sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                raise OSError(code, os.strerror(code))
            sock.settimeout(SLICE)
            return sock
        except BaseException as e:
            if sock:
                sock.close()
            if not isinstance(e, OSError):
                raise
            problem = e
    raise problem


class Web:
    def __init__(self, page_gap=1.0, file_gap=0.3, backoff=2.0, silence=25.0, slow_after=30.0, slowest=1000.0):
        self.page_gap, self.file_gap, self.backoff = page_gap, file_gap, backoff
        self.silence = silence      # how long a server may say nothing
        self.slow_after, self.slowest = slow_after, slowest     # after so many seconds it must average so many bytes a second
        self.connect, self.connect_all = 10.0, 15.0     # seconds for one address of a server to pick up, and for all of them
        self.on_wait = lambda host, seconds: None
        self.at_home = False        # the forum itself is in this network, not on the internet
        self._servers: dict[str, _Server] = {}
        self._lock = threading.Lock()
        self._tls = ssl.create_default_context()        # the certificates that Windows knows
        self._tls.sslsocket_class = _SecureSocket
        bundled = Path(__file__).with_name("cacert.pem")    # and those a fresh Windows has not fetched yet
        if bundled.exists():
            self._tls.load_verify_locations(str(bundled))

    # Pages and files

    def page(self, url: str, retries: int, stop: threading.Event, gates: int | None = None) -> Answer:
        """Reads one address of a forum. gates: fewer retries when a gate in front of it cannot get the answer through."""
        if not _sound(url):
            raise WebError(0, url)
        robots = self._robots_of(url, retries, stop)
        if not robots.allows(_path(url)):
            raise NotAllowed(url)
        return self._retry(url, self.page_gap, retries, stop, lambda: self._text(url, "application/json", stop), gates)

    def file(self, url: str, path: Path, most_bytes: int, stop: threading.Event) -> Path:
        """Saves a picture or other file under a name whose ending fits the content."""
        if not _sound(url):
            raise WebError(404, url)        # there is nothing that could ever be fetched
        server = self._server(url)
        if server.dead:
            raise WebError(0, url)
        if server.robots and not server.robots.allows(_path(url)):
            raise NotAllowed(url)

        def load() -> Path:
            with self._open(url, "*/*", stop, self.file_gap) as reply:
                kind = (reply.headers.get_content_type() if reply.headers.get("Content-Type") else "").lower()
                host = urlsplit(reply.url).hostname or ""
                if (host == "imgur.com" or host.endswith(".imgur.com")) and reply.url.endswith("/removed.png"):      # its "deleted" picture
                    raise WebError(410, url)
                if kind == "text/html":         # a page instead of a file: sign in, not in your country, and so on
                    raise WebError(403, url)
                ending = _ending(url, kind)
                if ending == ".svg" or kind == "image/svg+xml":         # can contain a program, which would run when somebody opens the file
                    raise WebError(UNSAFE, url)
                target = path.with_name(path.name + ending)
                part = target.with_name(target.name + ".part")
                blocks = reply.blocks(most_bytes, stop)
                try:
                    with _here(open, part, "wb") as f:
                        while block := next(blocks, None):
                            _here(f.write, block)
                        _here(f.flush)
                        _here(os.fsync, f.fileno())         # or a power cut could leave an empty file under the right name
                    _here(replace, part, target)
                finally:
                    with suppress(OSError):         # a virus scanner may hold it; that must not hide what went wrong before
                        part.unlink(missing_ok=True)
                return target

        # Old posts are full of pictures on servers that are long gone, so be patient only with one that has answered.
        return self._retry(url, self.file_gap, 3 if server.answers else 1, stop, load)

    def forget_silent_servers(self) -> None:
        """Gives servers that never answered another chance."""
        for server in list(self._servers.values()):
            server.dead = False

    def hang_up(self, stop: threading.Event) -> None:
        """Ends the requests that belong to this event at once, so that nobody waits for a slow server after pressing Stop."""
        stop.set()      # every wait looks at its own event each SLICE seconds, so the requests of other jobs go on

    def _text(self, url: str, accept: str, stop: threading.Event) -> Answer:
        with self._open(url, accept, stop, self.page_gap) as reply:
            return Answer(b"".join(reply.blocks(300_000_000, stop)).decode("utf-8", "replace").lstrip("\ufeff"), reply.url)

    def _robots_of(self, url: str, retries: int, stop: threading.Event) -> Robots:
        server = self._server(url)
        while not server.robots_lock.acquire(timeout=SLICE):        # somebody else is reading it, perhaps for another job
            if stop.is_set():
                raise Stopped
        try:
            if not server.robots:
                address = urljoin(url, "/robots.txt")
                try:
                    text = self._retry(address, self.page_gap, retries, stop, lambda: self._text(address, "text/plain", stop)).text
                except WebError as e:
                    if not 400 <= e.status < 500:
                        raise
                    text = ""           # no robots.txt: nothing is off limits
                server.robots = Robots(text)
            return server.robots
        finally:
            server.robots_lock.release()

    # Waiting and trying again

    def _server(self, url: str) -> _Server:
        with self._lock:
            return self._servers.setdefault(urlsplit(url).netloc.lower(), _Server())

    def _retry(self, url, gap, retries, stop, work, gates=None):
        server = self._server(url)
        attempt = 0
        while True:
            attempt += 1
            self._turn(server, gap, stop)
            busy = False
            try:
                return work()
            except _Busy as e:
                busy = True
                # An error of its own (500) rarely goes away by waiting; "too many requests" and "overloaded" do.
                most = min(retries, 3) if e.status == 500 else min(retries, gates) if e.status in GATES and gates is not None else retries
                if attempt > most:
                    raise WebError(e.status, url) from None
                pause = e.pause
            except (OSError, http.client.HTTPException, ValueError, zlib.error) as e:
                if stop.is_set():
                    raise Stopped from None     # what goes wrong while stopping says nothing about the server
                if attempt > retries:
                    if not server.answers:
                        server.dead = True
                    raise WebError(0, url, e) from None
                pause = None
            if pause is None:
                pause = min(60, self.backoff * 2 ** (attempt - 1))
            with server.lock:
                server.next = max(server.next, time.monotonic() + pause)
                if busy:            # it said so itself, so those that already wait for their turn have to hear it
                    server.rest = max(server.rest, time.monotonic() + pause)
            if pause >= 1:
                self.on_wait(urlsplit(url).hostname, round(pause))
            _sleep(pause, stop)

    def _turn(self, server: _Server, gap: float, stop: threading.Event) -> None:
        """Waits until a server may be asked again."""
        gap = max(gap, server.robots.delay) if server.robots else gap      # what its robots.txt asks for holds for files too
        while True:
            with server.lock:
                start = max(time.monotonic(), server.next, server.rest)
                server.next = start + gap
            _sleep(start - time.monotonic(), stop)
            if server.rest <= time.monotonic():         # else it asked for a pause while we were waiting: line up again
                return

    # Connections

    def _mind_the_home(self, conn: http.client.HTTPConnection, url: str, accept: str, hop: int) -> None:
        """A post, or a forum that sends us elsewhere, must not make this PC talk to the router or the printer next to it."""
        if accept != "*/*" and not hop:         # the forum that was named: one in the home network is the user's own affair
            self.at_home = conn.inside
        elif conn.inside and not self.at_home:
            raise WebError(403, url, "an address in the home network", foreign=True)

    def _open(self, url: str, accept: str, stop: threading.Event, gap: float) -> _Reply:
        for hop in range(6):
            server = self._server(url)
            if hop:
                self._turn(server, gap, stop)
            headers = {"User-Agent": AGENT, "Accept": accept, "Accept-Encoding": "gzip" if accept != "*/*" else "identity"}
            try:
                conn = server.idle.pop()
            except IndexError:          # none is waiting; other threads take from the same list
                conn = None
            _now.request = _Request(stop, self.silence, self)
            try:
                if conn:
                    self._mind_the_home(conn, url, accept, hop)
                raw = self._ask(conn, url, headers) if conn else None
            except (OSError, http.client.HTTPException):
                conn.close()            # the server had closed it in the meantime
                raw = None
            except BaseException:
                conn.close()
                raise
            if raw is None:
                conn = self._connect(url)
                _now.request = _Request(stop, self.connect, self)
                try:
                    conn.connect()
                    _now.request.quiet = self.silence
                    conn.inside = not getattr(conn, "through_proxy", False) and not ipaddress.ip_address(conn.sock.getpeername()[0].split("%")[0]).is_global
                    self._mind_the_home(conn, url, accept, hop)
                    raw = self._ask(conn, url, headers)
                except BaseException:
                    conn.close()
                    raise
            server.answers = True       # an error page is an answer too
            reply = _Reply(raw, conn, server, url)
            if raw.status in (301, 302, 303, 307, 308) and raw.headers.get("Location"):
                with reply:
                    raw.read(65536)
                try:
                    url = urljoin(url, raw.headers["Location"])
                except ValueError:
                    url = raw.headers["Location"]       # which is not sound either
                if not _sound(url):
                    raise WebError(404 if accept == "*/*" else 0, url)
                robots = self._server(url).robots
                if robots and _path(url) != "/robots.txt" and not robots.allows(_path(url)):
                    raise NotAllowed(url)       # a redirect must not lead where robots.txt says not to go
                continue
            if raw.status == 200:
                return reply
            with reply:
                body = raw.read(65536)
            if raw.status == 429 or raw.status >= 500:
                raise _Busy(raw.status, _seconds(raw.headers.get("Retry-After")))
            raise WebError(raw.status, url, foreign=not _from_forum(body, raw.headers))
        raise WebError(310, url, "too many redirects")

    def _ask(self, conn, url: str, headers: dict) -> http.client.HTTPResponse:
        parts = urlsplit(url)
        full = f"http://{parts.netloc}" if getattr(conn, "through_proxy", False) and parts.scheme == "http" else ""
        conn.request("GET", full + _path(url), headers=headers)
        return conn.getresponse()

    def _connect(self, url: str) -> http.client.HTTPConnection:
        parts = urlsplit(url)
        host = parts.hostname.encode("idna").decode("ascii") if not parts.hostname.isascii() else parts.hostname
        secure = parts.scheme == "https"
        port = parts.port or (443 if secure else 80)
        proxy = None if proxy_bypass(host) else getproxies().get(parts.scheme)
        at = urlsplit(proxy if "://" in proxy else "http://" + proxy) if proxy else None
        if at and at.scheme not in ("http", "https"):
            at = None               # Windows also names SOCKS proxies, which http.client cannot talk to
        to = (at.hostname, at.port or 8080) if at else (host, port)
        conn = http.client.HTTPSConnection(*to, context=self._tls) if secure else http.client.HTTPConnection(*to)
        if at:
            if secure:
                conn.set_tunnel(host, port)
            conn.through_proxy = True
        conn._create_connection = partial(_dial, within=self.connect_all)      # http.client's own hook for making the socket
        return conn


class _Reply:
    """An answer whose connection goes back to the server's list once everything was read."""

    def __init__(self, raw, conn, server: _Server, url: str):
        self.raw, self.conn, self.server, self.url, self.headers = raw, conn, server, url, raw.headers

    def blocks(self, most_bytes: int, stop: threading.Event):
        if self.raw.length is None and not self.raw.chunked and self.headers.get("Content-Length") is not None:
            raise http.client.HTTPException("the length is no number, so nobody can tell where the answer ends")
        if (self.raw.length or 0) > most_bytes:
            raise TooBig(self.url)
        unpack = zlib.decompressobj(31) if self.headers.get("Content-Encoding", "").lower() == "gzip" else None
        total = 0
        while True:
            block = self.raw.read(65536)
            if stop.is_set():
                raise Stopped
            if not block:
                if self.raw.length or (unpack and not unpack.eof):      # the connection or the packed text ended too early
                    raise http.client.IncompleteRead(b"", self.raw.length)
                return
            block = unpack.decompress(block) if unpack else block
            total += len(block)
            if total > most_bytes:
                raise TooBig(self.url)
            yield block

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.raw.isclosed() and not self.raw.will_close and len(self.server.idle) < 8:
            self.server.idle.append(self.conn)
        else:
            self.raw.close()        # an answer with "Connection: close" holds the socket by itself
            self.conn.close()


class Robots:
    """A site's robots.txt: which addresses it does not want programs to read (RFC 9309)."""

    def __init__(self, text: str):
        groups: dict[str, list[tuple[str, bool]]] = {}
        delays: dict[str, float] = {}
        names: list[str] = []
        in_rules = False
        for line in text.splitlines():
            key, colon, value = line.split("#")[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not colon:
                continue
            if key == "user-agent":
                if in_rules:
                    names, in_rules = [], False
                names.append(value.lower())
                groups.setdefault(value.lower(), [])
                continue
            in_rules = True
            for name in names:
                if key in ("allow", "disallow") and value:
                    groups[name].append((value, key == "allow"))
                elif key == "crawl-delay" and re.fullmatch(r"\d+(\.\d+)?", value):
                    delays[name] = min(60.0, float(value))
        ours = NAME.lower() if NAME.lower() in groups else "*"
        self.rules = [(rule, re.compile(re.escape(rule[:-1] if rule.endswith("$") else rule).replace(r"\*", ".*") + ("$" if rule.endswith("$") else "")), allow)
                      for rule, allow in groups.get(ours, [])]
        self.delay = delays.get(ours, 0.0)

    def allows(self, path: str) -> bool:
        """The longest rule that fits decides; when two are equally long, "allow" does."""
        fits = [(len(rule), allow) for rule, pattern, allow in self.rules if pattern.match(path)]
        return max(fits)[1] if fits else True


ENDINGS = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", "image/avif": ".avif", "image/svg+xml": ".svg",
           "image/bmp": ".bmp", "image/x-icon": ".ico", "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov", "audio/mpeg": ".mp3",
           "audio/ogg": ".ogg", "audio/wav": ".wav", "application/pdf": ".pdf", "application/zip": ".zip", "application/x-7z-compressed": ".7z",
           "application/vnd.rar": ".rar", "text/plain": ".txt"}


def _here(work, *values):
    """Something on this PC, whose errors must not be taken for errors of the server."""
    try:
        return work(*values)
    except OSError as e:
        raise CannotWrite(e) from e


def _from_forum(body: bytes, headers) -> bool:
    """Whether a refusal is the forum's own answer: it explains itself in "errors" or "error_type". Guards answer with pages, or with other data."""
    try:
        if headers.get("Content-Encoding", "").lower() == "gzip":
            body = zlib.decompressobj(31).decompress(body, 65536)
        answer = json.loads(body)
    except (ValueError, RecursionError, zlib.error):
        return False
    return isinstance(answer, dict) and ("errors" in answer or "error_type" in answer)


def _ending(url: str, kind: str) -> str:
    own = Path(urlsplit(url).path).suffix.lower().replace(".jpeg", ".jpg")
    return own if own in ENDINGS.values() or own in (".blk", ".csv", ".log", ".json") else ENDINGS.get(kind, ".bin")


def _sound(url: str) -> bool:
    """Whether the address can be asked for at all; old posts have all sorts of them."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _path(url)
        if parts.port == 0:
            return False
        if ":" not in host:         # urlsplit has already looked at addresses with colons, those in brackets
            host = host.encode("idna").decode("ascii")
            if len(host) > 253 or not re.fullmatch(r"[\w-]+(\.[\w-]+)*\.?", host, re.ASCII):
                return False
    except ValueError:              # UnicodeError is one too
        return False
    return parts.scheme in ("http", "https")


def _path(url: str) -> str:
    """The part after the server's name, with everything encoded that a request must not contain as it is."""
    parts = urlsplit(url)
    return quote(parts.path or "/", safe="/%:@!$&'()*+,;=~") + ("?" + quote(parts.query, safe="/%:@!$&'()*+,;=~?[]") if parts.query else "")


def _seconds(retry_after: str | None) -> float | None:
    if not retry_after:
        return None
    try:
        seconds = float(retry_after)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
        except (TypeError, ValueError):
            return None
    return min(600.0, max(0.0, seconds))


def _sleep(seconds: float, stop: threading.Event) -> None:
    if stop.is_set() or (seconds > 0 and stop.wait(seconds)):
        raise Stopped
