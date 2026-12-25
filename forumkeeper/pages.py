"""Writes the pages that people read.

A page carries its look and its few lines of script inside, so that a topic's folder works wherever it is copied.
Its first lines forbid the browser to load anything from the internet or to run any other script.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from collections import Counter
from html import escape
from pathlib import Path
from urllib.parse import quote

from .files import write
from .forum import Topic
from .posts import File, files_in, plain, render, typed
from .saved import UNSHOWN, Saved

LOOK = Path(__file__).with_name("look")
STYLE = (LOOK / "style.css").read_text(encoding="utf-8")
WORDS = (LOOK / "words.js").read_text(encoding="utf-8")
SEARCH_PART = 4_000_000         # characters in one file for the search


def document(title: str, body: str, script: str, attributes: str = "") -> str:
    script = f"\n{WORDS}{script}"
    allowed = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode()
    policy = f"default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; script-src 'self' 'sha256-{allowed}'; base-uri 'none'; form-action 'none'"
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{escape(title)}</title>\n<style>\n{STYLE}</style>\n</head>\n'
            f"<body{attributes}>\n{body}\n<script>{script}</script>\n</body>\n</html>\n")


def word(key: str, english: str, n: int | None = None) -> str:
    """English text that the page translates when it is opened."""
    return f'<span data-t="{key}"' + (f' data-n="{n}"' if n is not None else "") + f">{english}</span>"


def count(key: str, n: int) -> str:
    return word(key + "N", f"{n:,} {key if n != 1 else {"replies": "reply"}.get(key, key[:-1])}", n)


def moment(iso: str, day: bool = False) -> str:
    return f'<time datetime="{escape(iso)}"{" class=day" if day else ""}>{escape(iso[:10] if day else iso[:16].replace("T", " "))}</time>' if iso else ""


def in_turn(work):
    """The window ([Open]) and the saving thread may write the same files, so they take turns."""
    def alone(saved: Saved, *values) -> None:
        with saved._writing:    # not the lock of the data: writing takes long, and the window keeps counting meanwhile
            work(saved, *values)
    return alone


def not_all_here(saved: Saved, counts: dict) -> str:
    """Says so when the copy is not complete, or when the newest text of a topic is not in it."""
    if not saved.about["finished"]:
        return word("unfinished", "This copy is not complete yet.")
    return count_lost("unreadN", counts["unread"], "topic", "topics", "could not be read") if counts["unread"] else ""


# A topic

@in_turn
def write_topic(saved: Saved, id: int, topic: Topic | None = None) -> None:
    topic = topic or saved.load(id)
    t, files, base = saved.topic(id), saved.files(id), saved.link.base
    script = (LOOK / "topic.js").read_text(encoding="utf-8")
    title = topic.title
    numbers = {p["post_number"] for p in topic.posts}
    author = "" if t["replies"] or not topic.posts else topic.posts[0]["username"]

    def file(f: File) -> str | None:
        stored = files.get(f.url)
        return quote(stored["file"]) if stored and stored["file"] else None

    linked: dict[int, str] = {}         # the other topics that the posts link to, and where this page points for them

    def page(url: str) -> str | None:
        m = re.fullmatch(re.escape(base) + r"/t/(?:(?!\d+(?:/|$))[^/]+/)?(\d{1,18})(?:/(\d{1,18}))?/?(?:[?#].*)?", url)     # Python refuses numbers with thousands of digits
        if not m:
            return None
        to, post = int(m[1]), f"#post_{m[2]}" if m[2] else ""
        if to == id:
            return None if t["replies"] and int(m[2] or 1) not in numbers else post or "#post_1"
        if to not in linked:
            linked[to] = saved.page_of(to)
        return f"../{quote(linked[to])}/index.html{post}" if linked[to] else None        # without a page the link stays with the forum

    tags = [x if isinstance(x, str) else x.get("name", "") for x in topic.data.get("tags") or []]
    facts = [escape(saved.sections.path(t["section"])), escape(", ".join(tags)), count("posts", len(topic.posts)), count("pictures", t["pictures"]) if t["pictures"] else ""]
    lost, small = (sum(1 for f in files.values() if f["kind"] != "emoji" and bool(f["file"]) == has and f["error"] != UNSHOWN and (f["error"] or not has)) for has in (False, True))
    missing = [count_lost("lostN", lost, "picture or file", "pictures or files", "that could not be saved")] if lost else []
    missing += [count_lost("smallN", small, "picture", "pictures", "only in a small version")] if small else []
    missing += [count_lost("lostPostsN", t["missing_posts"], "post", "posts", "that the forum did not show")] if t["missing_posts"] else []
    original = f"{base}/t/{topic.data.get('slug') or '-'}/{id}"
    top = f'<a href="../../index.html">{word("all", "All topics")}</a>' if saved.about["kind"] != "topic" or len(saved.about["ids"]) > 1 else f"<span>{escape(saved.about['forum_title'])}</span>"
    jump = f'<form><label for="go">{word("go", "Go to post")}</label><input id="go" type="number" min="1" max="{topic.posts[-1]["post_number"]}" required></form>' if len(topic.posts) > 20 else ""
    alone = saved.about["kind"] == "topic" and len(saved.about["ids"]) == 1          # this page is the whole copy
    note = not_all_here(saved, saved.counts()) if alone else ""
    body = [f'<main class="topic">\n<nav class="top">{top}{jump}</nav>\n<header>\n<h1>{escape(title)}</h1>\n<p class="facts">', "".join(f"<span>{f}</span>" for f in facts if f), "</p>\n", f"<p>{note}</p>\n" if note else "",
            f'<p>{word("onlyReplies", "Only the replies are saved here, not the whole topic.")} <a href="{escape(original)}">{word("original", "Original")}</a></p>\n' if t["replies"] else "", "</header>"]
    before, seen = 0, Counter()
    for p in topic.posts:
        seen[p["post_number"]] += 1         # a post that is gone may have had the number that another one has now
        anchor = f"post_{p['post_number']}" + (f"_{seen[p['post_number']]}" if seen[p["post_number"]] > 1 else "")
        body.append(_post(p, anchor, author, before, numbers, base, file, page))
        before = p["post_number"]
    body.append(f'<dl>\n<dt>{word("saved", "Saved")}</dt><dd>{moment(saved.about["updated"] or saved.about["created"], day=True)}</dd>\n'
                f'<dt>{word("original", "Original")}</dt><dd><a href="{escape(original)}">{escape(original)}</a></dd>\n'
                f'<dt>{word("archive", "Other copies")}</dt><dd><a href="https://web.archive.org/web/*/{escape(original)}">Internet Archive</a></dd>')
    if missing:
        body.append(f'<dt>{word("missing", "Missing")}</dt><dd><ul>{"".join(f"<li>{m}</li>" for m in missing)}</ul></dd>')
    body.append("</dl>\n</main>")
    write(saved.folder_of(id) / "index.html", document(title, "\n".join(body), script))
    saved.page_links(id, linked)


def count_lost(key: str, n: int, one: str, many: str, rest: str) -> str:
    return word(key, f"{n:,} {one if n == 1 else many} {rest}", n)



def _post(p: dict, anchor: str, author: str, before: int, numbers: set[int], base: str, file, page) -> str:
    n, name, html = p["post_number"], escape(p["username"]), p.get("cooked") or ""
    dropped = [f'<span>{word("postGone", "no longer shown in this topic on the forum")}</span>'] if p.get("gone") else []
    who = [f"<strong>{name}</strong>", *dropped, moment(p.get("created_at") or "")]
    number = f'<a class="number" href="#{anchor}">#{n}</a>'
    if p.get("post_type") == 3:         # "closed this topic" and the like
        deed = (p.get("action_code") or "").split(".")[0].replace("_", " ")
        return f'<article class="deed" id="{anchor}"><div class="who">{"".join(who)}{number}</div><div class="said soft">{escape(deed)} {render(html, base, file, page, {})}</div></article>'
    if author and p["username"] == author and n != 1:
        who.insert(1, f'<span class="owner">{word("author", "topic author")}</span>')
    to = p.get("reply_to_post_number")
    if to and to != before:
        answers = word("replyN", f"reply to {to}", to)
        who.append(f'<a href="#post_{to}">{answers}</a>' if to in numbers else f"<span>{answers}</span>")
    likes = max([a.get("count") or 0 for a in p.get("actions_summary") or [] if a.get("id") == 2] + [p.get("reaction_users_count") or 0])
    if likes:
        who.append(f"<span>{count('likes', likes)}</span>")
    raw = typed(p["raw"], html, base, file) if p.get("raw") else ""
    who += [number, f'<button type="button" class="copy">{word("copy", "Copy text")}</button>']
    polls = {q["name"]: _poll(q, html, base, file, page) for q in p.get("polls") or [] if q.get("name")}
    source = f'<pre class="typed" hidden>\n{escape(raw, quote=False)}</pre>' if raw else ""
    return f'<article id="{anchor}"><div class="who">{"".join(who)}</div><div class="said">{render(html, base, file, page, polls)}</div>{source}</article>'


def _poll(poll: dict, html: str, base: str, file, page) -> str:
    options, voters = poll.get("options") or [], poll.get("voters") or 0
    title = poll.get("title") or ""
    lines = []
    for o in options:
        text, votes = render(o.get("html") or "", base, file, page, {}), o.get("votes")
        if votes is None:           # some votes show their result only later
            lines.append(f"<li>{text}</li>")
        else:
            share = votes / voters if voters else 0
            lines.append(f'<li><div><span>{text}</span><span class="number">{votes:,} ({share:.0%})</span></div><meter value="{share:.3f}"></meter></li>')
    return f'<div class="poll">{f"<h4>{render(title, base, file, page, {})}</h4>" if title else ""}<ol>{"".join(lines)}</ol><p class="soft">{count("voters", voters)}</p></div>'


def write_gone(saved: Saved, id: int) -> None:
    """A page that says so, instead of a link that leads nowhere."""
    t = saved.topic(id)
    original = f"{saved.link.base}/t/{id}"
    body = (f'<main class="topic">\n<nav class="top"><a href="../../index.html">{word("all", "All topics")}</a></nav>\n<header>\n<h1>{escape(t["title"] or str(id))}</h1>\n'
            f'<p>{word("gone", "The forum did not show this topic when Forum Keeper tried to save it. It may have been deleted, or only some people can see it.")}</p>\n</header>\n<dl>\n'
            f'<dt>{word("original", "Original")}</dt><dd><a href="{escape(original)}">{escape(original)}</a></dd>\n'
            f'<dt>{word("archive", "Other copies")}</dt><dd><a href="https://web.archive.org/web/*/{escape(original)}">Internet Archive</a></dd>\n</dl>\n</main>')
    write(saved.folder_of(id) / "index.html", document(t["title"] or str(id), body, ""))


def files_of(saved: Saved, topic: Topic) -> list[File]:
    """Every file that a topic shows, in the order in which they appear."""
    found: dict[str, File] = {}
    for p in topic.posts:
        for html in [p.get("cooked") or ""] + [o.get("html") or "" for q in p.get("polls") or [] for o in q.get("options") or []]:
            for f in files_in(html, saved.link.base):
                found.setdefault(f.url, f)
    return list(found.values())


# The list of topics and the search

def words_of(topic: Topic) -> str:
    return json.dumps([[p["post_number"], p["username"], plain(p["cooked"])] for p in topic.posts if p.get("cooked") and p.get("post_type") != 3], ensure_ascii=False, separators=(",", ":"))


@in_turn
def write_search(saved: Saved) -> None:
    """The words of all posts, in files that a page can load one after the other."""
    folder, part, size, parts = saved.folder / "data" / "search", [], 0, 0

    def finish():
        nonlocal part, size, parts
        parts += 1
        write(folder / f"{parts}.js", "posts([\n" + ",\n".join(part) + "\n]);\n")
        part, size = [], 0

    for id, words in saved.words():
        part.append(f"[{id},{words}]")
        size += len(words)
        if size > SEARCH_PART:
            finish()
    if part:
        finish()
    for old in folder.glob("*.js"):
        if int(old.stem) > parts:
            old.unlink()
    saved.set(search_parts=parts)


@in_turn
def write_index(saved: Saved) -> None:
    a, c, topics = saved.about, saved.counts(), saved.topics()
    if a["kind"] == "topic" and len(topics) == 1 and topics[0]["read"]:         # straight to the topic
        try:
            write_topic(saved, topics[0]["id"])                                 # whose page says whether all of it is here
        except (OSError, sqlite3.Error, MemoryError):
            raise
        except Exception:           # a fault with this one topic: the page that is there stays
            pass
        to = quote(f"topics/{topics[0]['folder']}/index.html")
        write(saved.folder / "index.html", f'<!DOCTYPE html>\n<meta charset="utf-8">\n<meta http-equiv="refresh" content="0; url={to}">\n<title>{escape(topics[0]["title"])}</title>\n<a href="{to}">{escape(topics[0]["title"])}</a>\n')
        return
    where = [escape(a["forum_title"])] + ([escape(saved.sections.path(a["id"]))] if a["kind"] == "section" and a["id"] in saved.sections.all else [])
    facts = where + [count("topics", c["read"] - c["answered"]) if a["kind"] == "person" else count("topics", c["read"]), count("replies", c["replies"]) if c["replies"] else count("posts", c["posts"]), count("pictures", c["pictures"]), f'{word("saved", "Saved")} {moment(a["updated"] or a["created"], day=True)}']
    sections = {t["section"]: saved.sections.path(t["section"]) for t in topics if t["section"]}
    choice = "".join(f'<option value="{id}">{escape(path)}</option>' for id, path in sorted(sections.items(), key=lambda s: s[1]) if path)
    tools = '<input type="search" id="search" placeholder="Search titles and posts">'
    if len(sections) > 1:
        tools += f'<select id="section"><option value="" data-t="sections">All sections</option>{choice}</select>'
    if any(t["replies"] for t in topics):
        tools += '<select id="part"><option value="" data-t="everything">Started or replied</option><option value="started" data-t="started">Started</option><option value="replied" data-t="replied">Replies to others</option></select>'
    newest_first = a["kind"] != "topic"             # for a list of links, the order in which they were given
    rows = []
    for t in sorted(topics, key=lambda t: t["created"], reverse=True) if newest_first else topics:
        if not (t["read"] or t["gone"]):
            continue
        note = f'<span>{escape(sections.get(t["section"], ""))}</span>' if len(sections) > 1 else ""
        mark = "" if t["read"] else '<small data-t="notSaved">not saved</small>'
        rows.append(f'<tr data-id="{t["id"]}" data-section="{t["section"]}"{" data-replied" if t["replies"] else ""}><td><a href="topics/{quote(t["folder"])}/index.html">{escape(t["title"] or str(t["id"]))}</a>{mark}{note}</td>'
                    f'<td class="by">{escape(t["author"])}</td><td class="when" data-v="{t["created"][:19].translate(DIGITS) or 0}">{moment(t["created"], day=True)}</td>'
                    f'<td class="number count" data-v="{t["kept"] if t["read"] else 0}">{format(t["kept"], ",") if t["read"] else ""}</td><td class="number count" data-v="{t["pictures"]}">{t["pictures"] or ""}</td></tr>')
    gone = count_lost("goneN", c["gone"], "topic", "topics", "that the forum did not show") if c["gone"] else ""
    posts = count_lost("lostPostsN", c["missing_posts"], "post", "posts", "that the forum did not show") if c["missing_posts"] else ""
    lost = count_lost("lostN", c["lost"], "picture or file", "pictures or files", "that could not be saved") if c["lost"] else ""
    small = count_lost("smallN", c["all_small"], "picture", "pictures", "only in a small version") if c["all_small"] else ""
    notes = "".join(f"<p>{n}</p>\n" for n in (not_all_here(saved, c), gone, posts, lost, small) if n)
    head = "".join(f'<th class="{cls}" scope="col"{' aria-sort="descending"' if key == "when" and newest_first else ""}><button type="button">{word(key, english)}</button></th>' for cls, key, english in
                   (("", "title", "Topic"), ("by", "by", "Started by"), ("when", "when", "Date"), ("number count", "posts", "Posts"), ("number count", "pictures", "Pictures")))
    body = (f'<main class="list">\n<h1>{escape(a["title"])}</h1>\n<p class="facts">{"".join(f"<span>{f}</span>" for f in facts)}</p>\n{notes}<div class="tools">{tools}</div>\n'
            f'<p class="counts" id="counts" hidden><span id="inTopics"></span><button type="button" id="inPosts"></button></p>\n'
            f'<table class="topics{" one-person" if a["kind"] == "person" else ""}" id="topics">\n<thead><tr>{head}</tr></thead>\n<tbody>\n' + "\n".join(rows) + "\n</tbody>\n</table>\n"
            '<ol class="found" id="found" hidden></ol>\n<button type="button" id="more" hidden data-t="more">Show more</button>\n</main>')
    write(saved.folder / "index.html", document(a["title"], body, (LOOK / "index.js").read_text(encoding="utf-8"), f' data-parts="{a.get("search_parts", 0)}"'))


DIGITS = {ord(c): None for c in "-T:"}


def write_overview(library, even_if_empty: bool = False) -> None:
    """The page that the icon on the desktop opens: everything that was saved, even when the program is long gone."""
    with library.lock:          # the window and the saving thread both write it, and something may be about to be removed
        rows = []
        for s in list(library.all):
            if s.folder.parent == library.root and (s.folder / "index.html").exists():
                c = s.counts()
                note = not_all_here(s, c)
                rows.append(f'<li><a href="{quote(s.folder.name)}/index.html">{escape(s.about["title"])}</a><p class="facts"><span>{escape(s.about["forum_title"])}</span>'
                            f'<span>{count("topics", c["read"])}</span><span>{count("pictures", c["pictures"])}</span><span>{word("saved", "Saved")} {moment(s.about["updated"] or s.about["created"], day=True)}</span></p>'
                            + (f"<p>{note}</p>" if note else "") + "</li>")
        body = f'<main class="list">\n<h1>{word("overview", "Saved forum posts")}</h1>\n<ol class="found">\n' + "\n".join(rows) + "\n</ol>\n</main>"
        if rows or even_if_empty or (library.root / "index.html").exists():
            write(library.root / "index.html", document("Forum Keeper", body, ""))
