"""Turns the HTML of a post into HTML for a saved page.

Only known tags and attributes are written, and every text and address is escaped anew,
so nothing in a post can run code or load anything from the internet.
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from typing import Callable, NamedTuple
from urllib.parse import unquote, urljoin, urlsplit


class File(NamedTuple):
    kind: str               # "picture", "emoji" or "other"
    url: str
    smaller: str = ""       # a reduced copy, in case the full size cannot be had
    short: str = ""         # how the forum calls it in the text that people typed: upload://{short}.png


ALLOWED = set("a abbr article aside audio b bdi bdo big blockquote br caption center cite code col colgroup dd del details dfn div dl dt em figcaption figure "
              "h1 h2 h3 h4 h5 h6 header hr i img ins kbd li mark ol p pre q rp rt ruby s samp section small span strike strong sub summary sup table tbody td "
              "tfoot th thead time tr tt u ul var video wbr".split())
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
LEFT_OUT = set("script style svg math object noscript template select textarea title head iframe canvas".split())      # with everything inside
ATTRIBUTES = set("class title alt width height colspan rowspan start value reversed open lang dir datetime".split())
STYLE = re.compile(r"\s*(color|background-color|text-align|font-size|clear)\s*:\s*([#\w\s.,%-]+|(rgb|hsl)a?\([\d\s.,%/]+\))\s*", re.I)
SOUND = re.compile(r"\.(mp3|ogg|oga|wav|m4a|opus|flac)(\?|$)", re.I)
UPLOADED_PICTURE = re.compile(r"/(original/\dX|uploads)/[^?#]+\.(png|jpe?g|gif|webp|avif|bmp)(\?|#|$)", re.I)


class _Reader(HTMLParser):
    """Knows how to leave out an element with everything inside it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipping, self.depth = "", 0

    def parse_marked_section(self, i, report=1):        # the original gives up with an error at some of these
        return self.parse_bogus_comment(i)

    def skip(self, tag):
        if tag not in VOID:
            self.skipping, self.depth = tag, 1

    def handle_starttag(self, tag, attrs):
        if self.skipping:
            self.depth += tag == self.skipping
            return
        a = {k: v or "" for k, v in reversed(attrs)}        # when an attribute is there twice, the first one counts
        self.start(tag, a, set(a.get("class", "").split()))

    def handle_endtag(self, tag):
        if self.skipping:
            self.depth -= tag == self.skipping
            if not self.depth:
                self.skipping = ""
        else:
            self.end(tag)

    def handle_data(self, data):
        if not self.skipping:
            self.text(data)

    def read(self, html: str) -> str:
        self.feed(html)
        self.close()
        return "".join(self.out)


class _Writer(_Reader):
    def __init__(self, forum, file, page, polls):
        super().__init__()
        self.forum, self.file, self.page, self.polls = forum, file, page, polls
        self.open: list[str] = []
        self.full_size = ""         # inside a link to the full-size version of a picture
        self.played = False         # inside a video or sound that was already written
        self.in_media = False       # inside a video or sound that names its address in a <source>
        self.quoted = ""            # the saved post that the quote we are in was taken from

    def text(self, data):
        self.out.append(escape(data, quote=False))

    def start(self, tag, a, classes):
        address = lambda key: absolute(a.get(key, ""), self.forum)
        if tag == "iframe":
            to = address("src")
            if to:
                self.out.append(f'<p><a href="{escape(to)}">{escape(to)}</a></p>')
            self.skip(tag)
        elif tag in LEFT_OUT or classes & {"quote-controls", "hashtag-icon-placeholder"} or ("meta" in classes and self.full_size):
            self.skip(tag)
        elif "poll" in classes and a.get("data-poll-name") in self.polls:
            self.out.append(self.polls[a["data-poll-name"]])
            self.skip(tag)
        elif tag == "div" and a.get("data-video-src"):
            self.media(address("data-video-src"))
            self.skip(tag)
        elif tag in ("video", "audio"):         # the address is on the tag itself or on a <source> inside it
            if address("src"):
                self.media(address("src"), tag)
                self.skip(tag)
            else:
                self.in_media = True
        elif tag == "source":
            if self.in_media:           # one in a <picture> only offers other forms of the <img> next to it
                if not self.played:
                    self.media(address("src"))
                self.played = True
        elif tag == "img":
            self.picture(a, classes)
        elif tag == "a":
            if self.played:                     # only there for old browsers
                self.skip(tag)
                return
            to = address("href")
            if "lightbox" in classes and to:
                self.full_size = to             # the picture inside makes the link
                return
            if not to:
                self.write("a", a)
                return
            here = self.file(File("other", to, "", short_url(to))) if "attachment" in classes else self.file(File("picture", to)) if UPLOADED_PICTURE.search(to) else None
            self.write("a", a, f' href="{escape(here or self.page(to) or to)}"')
        elif tag == "font":
            self.write("span", {"style": f"color:{a.get('color', '')}"})
            self.open[-1] = tag
        elif tag in ALLOWED:
            self.write(tag, a)
            if tag == "aside" and "quote" in classes and a.get("data-topic"):
                self.quoted = self.page(f"{self.forum}/t/{a['data-topic']}/{a.get('data-post', '')}") or ""
            elif self.quoted and "title" in classes:
                self.out.append(f'<a class="jump" href="{escape(self.quoted)}">↑</a>')
                self.quoted = ""

    def end(self, tag):
        if tag == "a":
            self.full_size = ""
        elif tag in ("video", "audio"):
            self.played = self.in_media = False
        if tag in self.open:
            while True:
                closed = self.open.pop()
                self.out.append("</span>" if closed == "font" else f"</{closed}>")
                if closed == tag:
                    break

    def read(self, html):
        super().read(html)
        while self.open:
            self.end(self.open[-1])
        return "".join(self.out)

    def write(self, tag, a, more=""):
        self.out.append(f"<{tag}{more}{attributes(a)}>")
        if tag not in VOID:
            self.open.append(tag)

    def picture(self, a, classes):
        shown = absolute(a.get("src", ""), self.forum)
        if classes & {"avatar", "site-icon"} or not (shown or self.full_size):
            return
        if "emoji" in classes:
            icon = self.file(File("emoji", shown))
            self.out.append(f'<img src="{escape(icon)}"{attributes(a)}>' if icon else escape(a.get("alt", "")))
            return
        url = self.full_size or shown
        saved = self.file(File("picture", url, shown if shown != url else "", a.get("data-base62-sha1", "")))
        in_link = "a" in self.open
        if not saved:
            self.out.append(f'<span class="not-saved">{escape(short_name(url))}</span>' if in_link else f'<a class="not-saved" href="{escape(url)}">{escape(short_name(url))}</a>')
            return
        image = f'<img src="{escape(saved)}" loading="lazy"{attributes(a)}>'
        self.out.append(image if in_link else f'<a class="picture" href="{escape(saved)}">{image}</a>')

    def media(self, url, tag=""):
        if not url:
            return
        tag = tag or ("audio" if SOUND.search(url) else "video")
        saved = self.file(File("other", url))
        self.out.append(f'<{tag} controls preload="metadata" src="{escape(saved)}"></{tag}>' if saved else f'<a class="not-saved" href="{escape(url)}">{escape(short_name(url))}</a>')


class _Words(_Reader):
    def start(self, tag, a, classes):
        if tag in LEFT_OUT or classes & {"quote", "poll", "meta"}:
            self.skip(tag)
        else:
            self.end(tag)

    def end(self, tag):
        if tag not in ("a", "b", "i", "em", "strong", "span", "code", "u", "s"):
            self.out.append(" ")

    def text(self, data):
        self.out.append(data)


def render(html: str, forum: str, file: Callable[[File], str | None], page: Callable[[str], str | None], polls: dict[str, str]) -> str:
    """file: where the saved copy of a file is, or None. page: the same for an address of the forum. polls: ready-made HTML with the votes, by name."""
    html = _Writer(forum, file, page, polls).read(html)
    while (tidy := re.sub(r"<(div|p)( [^>]*)?>\s*</\1>", "", html)) != html:         # empty boxes only leave gaps
        html = tidy
    return html


def files_in(html: str, forum: str) -> list[File]:
    """The files a post shows, in the order in which they appear."""
    found: dict[str, File] = {}
    render(html, forum, lambda f: found.setdefault(f.url, f) and None, lambda url: None, {})
    return list(found.values())


def plain(html: str) -> str:
    """The words of a post without quotes, votes and labels, for searching."""
    return " ".join(_Words().read(html).split())


def typed(raw: str, html: str, forum: str, file: Callable[[File], str | None]) -> str:
    """What the author typed, with the names of the saved files in place of addresses that only the forum understands."""
    names = {f.short: file(f) for f in files_in(html, forum) if f.short}
    return re.sub(r"!?\[([^\]|]*)[^\]]*\]\(upload://(\w+)[^)\s]*[^)]*\)", lambda m: f"[{names.get(m[2]) or m[1]}]", raw)


def attributes(a: dict) -> str:
    kept = [f' {k}="{escape(v)}"' for k, v in a.items() if k in ATTRIBUTES]
    style = ";".join(s.strip() for s in a.get("style", "").split(";") if STYLE.fullmatch(s))
    return "".join(kept) + (f' style="{escape(style)}"' if style else "")


def absolute(address: str, forum: str) -> str:
    """The full address, or "" if it is not one that a page may link to."""
    # Read it the way a browser does, or "java\nscript:" would look harmless here and run there.
    address = re.sub(r"[\t\r\n]", "", address).strip("".join(map(chr, range(0x21)))).replace(" ", "%20")
    if not address or address.startswith("#"):
        return ""
    try:
        full = urljoin(forum + "/", address)
        return full if urlsplit(full).scheme in ("http", "https", "mailto") else ""
    except ValueError:
        return ""


def short_url(url: str) -> str:
    found = re.search(r"/uploads/short-url/(\w+)", url)
    return found[1] if found else ""


def short_name(url: str) -> str:
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or urlsplit(url).netloc
    return name if len(name) <= 60 else "…" + name[-40:]
