"""A small, polite HTTP client: one request at a time per host, robots.txt, retries."""

import email.utils
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

from . import __version__

DEFAULT_USER_AGENT = (
    f"discourse-keeper/{__version__} (+https://github.com/leewonseok123/discourse-keeper)"
)
RETRY_STATUS = {500, 502, 503, 504, 520, 521, 522, 524}


class HttpError(Exception):
    def __init__(self, status, url):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url


class Disallowed(Exception):
    """robots.txt does not allow this URL."""


class TooLarge(Exception):
    pass


def _retry_after(headers, body, attempt):
    value = headers.get("Retry-After") if headers else None
    if value:
        value = value.strip()
        if value.isdigit():
            return float(value)
        try:
            when = email.utils.parsedate_to_datetime(value)
            return max(0.0, when.timestamp() - time.time())
        except (TypeError, ValueError):
            pass
    try:
        wait = json.loads(body or b"{}").get("extras", {}).get("wait_seconds")
        if wait is not None:
            return float(wait)
    except (ValueError, AttributeError):
        pass
    return min(60.0, 2.0 ** attempt)


class Client:
    def __init__(self, base_url, delay=1.0, user_agent=None, respect_robots=True,
                 timeout=30, max_retries=6, log=print):
        parts = urllib.parse.urlsplit(base_url.rstrip("/"))
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"Not a forum address: {base_url}")
        self.base = base_url.rstrip("/")
        self.host = parts.netloc
        self.root = f"{parts.scheme}://{parts.netloc}"
        self.delay = max(0.0, delay)
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.timeout = timeout
        self.max_retries = max_retries
        self.log = log
        self.requests = 0
        self._last = {}
        self.robots = None
        if respect_robots:
            self._load_robots()

    # robots.txt -----------------------------------------------------------
    def _load_robots(self):
        parser = urllib.robotparser.RobotFileParser()
        try:
            status, _, body = self._request(self.root + "/robots.txt", "text/plain")
            text = body.decode("utf-8", "replace") if status == 200 else ""
        except HttpError:
            text = ""
        parser.parse(text.splitlines())
        self.robots = parser
        crawl_delay = parser.crawl_delay(self.user_agent)
        if crawl_delay and float(crawl_delay) > self.delay:
            self.log(f"robots.txt asks for {crawl_delay}s between requests; using that.")
            self.delay = float(crawl_delay)

    def allowed(self, url):
        if self.robots is None:
            return True
        if urllib.parse.urlsplit(url).netloc != self.host:
            return True  # robots.txt of the forum only covers the forum's own host
        return self.robots.can_fetch(self.user_agent, url)

    # low level ------------------------------------------------------------
    def absolute(self, path_or_url, params=None):
        if path_or_url.startswith(("http://", "https://")):
            url = path_or_url
        else:
            url = self.base + "/" + path_or_url.lstrip("/")
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        return url

    def _wait_turn(self, host):
        last = self._last.get(host)
        if last is not None:
            remaining = self.delay - (time.monotonic() - last)
            if remaining > 0:
                time.sleep(remaining)
        self._last[host] = time.monotonic()

    def _open(self, url, accept):
        req = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Accept": accept,
        })
        self._wait_turn(urllib.parse.urlsplit(url).netloc)
        self.requests += 1
        return urllib.request.urlopen(req, timeout=self.timeout)

    def _request(self, url, accept):
        """Return (status, headers, body). Retries busy/temporary errors."""
        attempt = 0
        while True:
            try:
                with self._open(url, accept) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as err:
                body = err.read() if hasattr(err, "read") else b""
                if err.code == 429 or err.code in RETRY_STATUS:
                    attempt += 1
                    if attempt > self.max_retries:
                        raise HttpError(err.code, url) from None
                    wait = _retry_after(err.headers, body, attempt) if err.code == 429 \
                        else min(60.0, 2.0 ** attempt)
                    wait += random.uniform(0, 0.1 * wait)
                    self.log(f"  server said {err.code}, waiting {wait:.0f}s ({attempt}/{self.max_retries})")
                    time.sleep(wait)
                    continue
                raise HttpError(err.code, url) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
                attempt += 1
                if attempt > self.max_retries:
                    raise HttpError(0, url) from err
                wait = min(60.0, 2.0 ** attempt)
                self.log(f"  network error ({err}), retrying in {wait:.0f}s")
                time.sleep(wait)

    # public ---------------------------------------------------------------
    def get_json(self, path_or_url, params=None):
        url = self.absolute(path_or_url, params)
        if not self.allowed(url):
            raise Disallowed(url)
        _, _, body = self._request(url, "application/json")
        return json.loads(body.decode("utf-8"))

    def download(self, url, dest_without_ext, max_bytes):
        """Save url to dest_without_ext + extension. Returns the final path."""
        if not self.allowed(url):
            raise Disallowed(url)
        attempt = 0
        while True:
            try:
                return self._download_once(url, dest_without_ext, max_bytes)
            except urllib.error.HTTPError as err:
                if err.code in RETRY_STATUS or err.code == 429:
                    attempt += 1
                    if attempt > self.max_retries:
                        raise HttpError(err.code, url) from None
                    time.sleep(_retry_after(err.headers, b"", attempt))
                    continue
                raise HttpError(err.code, url) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
                attempt += 1
                if attempt > self.max_retries:
                    raise HttpError(0, url) from err
                time.sleep(min(60.0, 2.0 ** attempt))

    def _download_once(self, url, dest_without_ext, max_bytes):
        with self._open(url, "*/*") as resp:
            length = resp.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise TooLarge(url)
            ext = guess_extension(url, resp.headers.get("Content-Type", ""))
            final = str(dest_without_ext) + ext
            tmp = final + ".part"
            size = 0
            try:
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > max_bytes:
                            raise TooLarge(url)
                        fh.write(chunk)
                os.replace(tmp, final)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return final


KNOWN_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp", ".ico",
             ".pdf", ".zip", ".txt", ".mp4", ".webm", ".mp3", ".ogg", ".json", ".csv"}
TYPE_EXT = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
    "image/svg+xml": ".svg", "image/avif": ".avif", "image/bmp": ".bmp",
    "application/pdf": ".pdf", "application/zip": ".zip", "video/mp4": ".mp4",
}


def guess_extension(url, content_type):
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    if ext in KNOWN_EXT:
        return ext
    return TYPE_EXT.get(content_type.split(";")[0].strip().lower(), ".bin")
