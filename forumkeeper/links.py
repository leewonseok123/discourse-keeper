"""Finds out what a pasted link points to."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit


@dataclass(frozen=True)
class Link:
    base: str                       # the forum's own address, without a slash at the end
    kind: str                       # "topic", "person", "section", "tag" or "forum"
    id: int = 0                     # number of the topic or section, 0 if the address has none
    name: str = ""                  # name of the person, tag or section as written in the address
    topics: tuple[int, ...] = ()    # every topic number, when several links were pasted at once


# The first of these in an address marks where the forum's own address ends.
MARKERS = {"t", "c", "tag", "tags", "u", "users", "g", "latest", "top", "new", "unread", "hot", "categories", "search", "about", "faq",
           "posted", "bookmarks", "badges", "tos", "privacy", "guidelines", "login", "my"}


def understand(text: str) -> tuple[Link | str | None, int]:
    """What somebody typed or pasted: a link, or otherwise a person's name. Also how many of several links had to be left out."""
    text = text.strip()
    if "/" in text or re.match(r"(www|forums?|community|discuss|discourse|meta|talk)\.\w", text, re.I):
        return parse(text)
    return text.lstrip("@") or None, 0


def parse(text: str) -> tuple[Link | None, int]:
    """Finds the address in a text. Several topic links of one forum become one link with all of them."""
    words = text.split()
    if not re.search("https?://", text, re.I) and len(words) == 1 and re.fullmatch(r"[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", words[0]):
        return _parse_one("https://" + words[0]), 0
    links = [_parse_one(a) for a in re.findall(r"https?://[^\s<>\"\])]+", text, re.I)]
    topics = [link for link in links if link and link.kind == "topic"]
    first = topics[0] if topics else next(filter(None, links), None)
    if not topics:
        return first, max(0, len(links) - 1)
    ids = tuple(dict.fromkeys(link.id for link in topics if link.base == first.base))
    return Link(first.base, "topic", first.id, "", ids), sum(1 for link in links if not link or link.kind != "topic" or link.base != first.base)


def _parse_one(address: str) -> Link | None:
    try:
        parts = urlsplit(address)
        if not parts.hostname:
            return None
        parts.port      # raises ValueError if it is not a number
    except ValueError:
        return None
    path = [unquote(p) for p in parts.path.split("/") if p]
    if path:
        path[-1] = re.sub(r"\.(json|rss)$", "", path[-1])
    mark = next((i for i, p in enumerate(path) if p in MARKERS), len(path))
    base = f"{parts.scheme.lower()}://{parts.netloc.lower()}" + "".join("/" + quote(p) for p in path[:mark])
    what, rest = (path[mark], path[mark + 1:]) if mark < len(path) else ("", [])

    if what == "t":
        id = next((n for n in map(_number, rest[:2]) if n), 0)
        return Link(base, "topic", id, "", (id,)) if id else None
    if what == "c":
        rest = rest[:rest.index("l")] if "l" in rest else rest
        id = next((n for n in map(_number, reversed(rest)) if n), 0)
        name = next((p for p in reversed(rest) if not _number(p) and p not in ("none", "all")), "")
        if id or name:
            return Link(base, "section", id, name)
    if what in ("u", "users") and rest:
        return Link(base, "person", 0, rest[0])
    if what in ("tag", "tags") and rest:
        if rest[0] != "c":
            return Link(base, "tag", 0, rest[0])
        # A tag inside a section. At the end may stand how the list was sorted (/l/latest, /l/top) or filtered (/none), which only
        # the place tells apart from a tag that is called so.
        if len(rest) > 3 and rest[-2] == "l":
            rest = rest[:-2]
        if len(rest) > 2 and rest[-1] == "none" and not _number(rest[-2]):
            rest = rest[:-1]
        return Link(base, "tag", next((n for n in map(_number, reversed(rest[:-1])) if n), 0), rest[-1])
    return Link(base, "forum")


def _number(part: str) -> int:
    return int(part) if re.fullmatch(r"[0-9]{1,18}", part) else 0
