"""Reads a Discourse forum through the public addresses that its own pages use."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from enum import Enum
from urllib.parse import quote, urljoin, urlsplit

from .links import Link
from .web import NotAllowed, Web, WebError


class Problem(Enum):
    NO_ANSWER = "no internet, or the server is gone"
    TROUBLE = "the server answers, but only with errors"
    NOT_A_FORUM = "no Discourse forum at this address"
    NEEDS_LOGIN = "only members can read this forum"
    BLOCKED = "the site keeps programs out"
    NOT_FOUND = "deleted, private or never there"
    NO_SUCH_PERSON = "nobody has this name, or the profile is hidden"     # forums do not say which


class ForumError(Exception):
    def __init__(self, problem: Problem, cause: Exception | None = None):
        super().__init__(problem.value + (f" ({cause})" if cause else ""))
        self.problem = problem
        self.status = getattr(cause, "status", 0)


@dataclass
class Section:
    id: int
    name: str
    slug: str
    parent: int         # 0 for a section at the top
    topics: int         # without the sections inside it
    posts: int


class Sections:
    """The sections of a forum, made from its answer to /site.json."""

    def __init__(self, site: dict):
        self.all = {c["id"]: Section(c["id"], c["name"], c.get("slug") or "", c.get("parent_category_id") or 0, c.get("topic_count") or 0, c.get("post_count") or 0)
                    for c in site.get("categories", [])}

    def inside(self, id: int) -> list[Section]:
        return [s for s in self.all.values() if (s.parent if s.parent in self.all else 0) == id]

    def tree(self, id: int = 0, level: int = 0):
        """Every section with its level, each followed by the ones inside it."""
        for s in self.inside(id):
            yield s, level
            yield from self.tree(s.id, level + 1)

    def path(self, id: int) -> str:
        """Such as: Suggestions › Ground"""
        s = self.all.get(id)
        return "" if not s else f"{self.path(s.parent)} › {s.name}" if s.parent in self.all else s.name

    def size(self, id: int) -> tuple[int, int]:
        """Topics and posts in a section and the sections inside it; 0 stands for the whole forum."""
        parts = ([self.all[id]] if id in self.all else []) + [s for s, _ in self.tree(id)]
        return sum(s.topics for s in parts), sum(s.posts for s in parts)


@dataclass
class TopicInfo:
    """A line in a list of topics."""
    id: int
    title: str = ""
    posts: int = 0              # 0 if the list does not say
    last_post: str = ""
    created: str = ""
    replies: tuple[int, ...] = ()       # the person only answered here: the numbers of these posts, which are all we save of the topic
    section: int = 0


# What we keep of the forum's answers: what the pages show. The rest is about the writers (account numbers, battles, last visits) and none of our business.
TOPIC_FIELDS = "id title slug category_id tags created_at last_posted_at posts_count closed missing_posts".split()
POST_FIELDS = "id post_number post_type action_code username created_at cooked raw reply_to_post_number reaction_users_count user_deleted cooked_hidden".split()


def _kept(topic: dict) -> dict:
    kept = {k: topic[k] for k in TOPIC_FIELDS if k in topic}
    kept["post_stream"] = {"posts": []}
    for p in topic["post_stream"]["posts"]:
        post = {k: p[k] for k in POST_FIELDS if p.get(k) is not None}
        post.setdefault("username", "")         # a forum may leave the name of a writer empty
        post["actions_summary"] = [{"id": 2, "count": a["count"]} for a in p.get("actions_summary") or [] if a.get("id") == 2 and a.get("count")]
        post["polls"] = [{**{k: q.get(k) for k in ("name", "title", "voters")}, "options": [{k: o.get(k) for k in ("html", "votes")} for o in q.get("options") or []]}
                         for q in p.get("polls") or []]
        kept["post_stream"]["posts"].append(post)
    return kept


class Topic:
    """A topic with all its posts, in the form of the forum's own answer to /t/{id}.json."""

    def __init__(self, data: dict):
        self.data = data
        self.id: int = data["id"]
        self.title: str = data["title"]
        self.posts: list[dict] = data["post_stream"]["posts"]
        self.missing_posts: int = data.get("missing_posts", 0)


class Forum:
    def __init__(self, web: Web, base: str, title: str = "", retries: int = 2):
        self.web, self.base, self.title, self.retries = web, base, title, retries
        self.sections = Sections({})

    @staticmethod
    def open(web: Web, address: str, stop: threading.Event, retries: int = 2) -> Forum:
        """Finds the forum at an address, or says why there is none."""
        root = "{0.scheme}://{0.netloc}".format(urlsplit(address))
        for base in dict.fromkeys((address, root)):
            forum = Forum(web, base, retries=retries)
            try:
                answer = web.page(base + "/site/basic-info.json", forum.retries, stop)
                info = json.loads(answer.text)
                forum.title = info["title"]
            except NotAllowed as e:
                raise ForumError(Problem.BLOCKED, e) from None
            except WebError as e:
                if e.status in (401, 403):
                    raise ForumError(Problem.BLOCKED, e) from None
                if e.status == 0 or e.status >= 500 or e.status == 429:
                    raise ForumError(Problem.NO_ANSWER if e.status == 0 else Problem.TROUBLE, e) from None
                continue
            except (ValueError, KeyError, TypeError):
                continue
            if info.get("login_required"):
                raise ForumError(Problem.NEEDS_LOGIN)
            forum.base = answer.url.replace("/site/basic-info.json", "")        # http may have led to https
            return forum
        raise ForumError(Problem.NOT_A_FORUM)

    def _get(self, path: str, stop: threading.Event, missing: Problem = Problem.NOT_FOUND, gates: int | None = None) -> dict:
        try:
            answer = json.loads(self.web.page(self.base + path, self.retries, stop, gates).text)
        except NotAllowed as e:
            raise ForumError(Problem.BLOCKED, e) from None
        except WebError as e:
            if e.status == 0:
                problem = Problem.NO_ANSWER
            elif e.status in (401, 403, 404, 410) and not e.foreign:    # the forum itself says no
                problem = missing
            else:       # what a guard in front of the forum says tells nothing about what is there
                problem = Problem.BLOCKED if e.status in (401, 403) else Problem.TROUBLE
            raise ForumError(problem, e) from None
        except ValueError as e:                 # a notice for people instead of data
            raise ForumError(Problem.TROUBLE, e) from None
        if not isinstance(answer, dict):
            raise ForumError(Problem.TROUBLE)
        return answer

    def read_sections(self, stop: threading.Event) -> Sections:
        self.sections = Sections(self._get("/site.json", stop))
        return self.sections

    def peek(self, id: int, stop: threading.Event) -> dict:
        """The beginning of a topic: its title, its author, how many posts it has."""
        return self._get(f"/t/{id}.json", stop)

    def most_used_tags(self, section: Link, stop: threading.Event) -> list[str]:
        page = self._get(f"/c/{section.id}.json", stop)["topic_list"]
        return [t if isinstance(t, str) else t["name"] for t in page.get("top_tags") or []]

    def list_topics(self, what: Link, replies: bool, found, stop: threading.Event) -> list[TopicInfo]:
        """Every topic of a section, tag or person. found(n) is told how many are known so far.

        replies: for a person, also what they answered in the topics of others.
        """
        if what.kind == "topic":
            found(len(what.topics))
            return [TopicInfo(id) for id in what.topics]

        name, section = quote(what.name, safe=""), what.id
        if what.kind == "section" and not section:          # an old link without a number
            section = next((s.id for s in (self.sections.all or self.read_sections(stop).all).values() if s.slug == what.name), 0)
            if not section:
                raise ForumError(Problem.NOT_FOUND)
        # Oldest first, so that new topics do not shift the pages while we read. Newer forums give up to 100 topics at once.
        order = "?order=created&ascending=true&per_page=100"
        path = {"section": f"/c/{section}.json{order}", "tag": f"/tags/c/{section}/{name}.json{order}" if section else f"/tag/{name}.json{order}",
                "person": f"/topics/created-by/{name}.json"}[what.kind]
        missing = Problem.NO_SUCH_PERSON if what.kind == "person" else Problem.NOT_FOUND

        topics: dict[int, TopicInfo] = {}
        while path:
            page = self._get(path, stop, missing).get("topic_list")
            if not isinstance(page, dict) or "topics" not in page:      # half a list must never pass for all of it
                raise ForumError(Problem.TROUBLE)
            for t in page["topics"]:
                topics.setdefault(t["id"], TopicInfo(t["id"], t["title"], t.get("posts_count") or 0, t.get("last_posted_at") or "", t.get("created_at") or ""))
            found(len(topics))
            more = page.get("more_topics_url")
            path = self._list_address(more) if more and page["topics"] else ""

        if what.kind == "person" and replies:
            topics |= {t.id: t for t in self.list_replies(what.name, topics, lambda replies, others: found(len(topics) + others), stop)}
        return list(topics.values())

    def list_replies(self, name: str, own, found, stop: threading.Event) -> list[TopicInfo]:
        """What a person answered in the topics of others. own: the person's topics. found(replies, topics) is told how many are known so far."""
        answered: dict[int, TopicInfo] = {}
        offset = 0
        while True:
            rows = self._get(f"/user_actions.json?username={quote(name, safe='')}&filter=5&limit=100&offset={offset}", stop, Problem.NO_SUCH_PERSON).get("user_actions")
            if rows is None:            # only an empty list says that there are no more
                raise ForumError(Problem.TROUBLE)
            if not rows:
                break
            for r in rows:
                if r["topic_id"] not in own and r.get("post_id"):
                    info = answered.setdefault(r["topic_id"], TopicInfo(r["topic_id"], r.get("title") or "", section=r.get("category_id") or 0))
                    if r["post_id"] not in info.replies:
                        info.replies = tuple(sorted((*info.replies, r["post_id"])))
            offset += len(rows)
            found(sum(len(t.replies) for t in answered.values()), len(answered))
        return list(answered.values())

    def find_person(self, typed: str, stop: threading.Event) -> str | None:
        """The name as the forum writes it. The forum itself says "not found" as soon as a capital letter is different."""
        exact = typed.strip().lstrip("@").strip()
        name = re.sub(r"[\s_]+", "_", exact).strip("_-")
        name = re.sub(r"@(psn|live)$", r"-\1", name, flags=re.I)
        parts = re.split(r"([_.-])", name)
        first = [] if re.search(r"\s", exact) else [exact]          # as typed: a name may begin with "_", but never has a space
        for form in dict.fromkeys((*first, name, name[:1].upper() + name[1:], name.lower(), name.capitalize(), "".join(p.capitalize() for p in parts), name.upper())):
            try:
                if form:
                    self._get(f"/topics/created-by/{quote(form, safe='')}.json", stop)
                    return form
            except ForumError as e:
                if e.problem != Problem.NOT_FOUND:
                    raise
        return None

    def _list_address(self, more: str) -> str:
        """The forum names the next page for people (/c/ground/5?page=1). Programs ask for /c/ground/5.json?page=1."""
        parts = urlsplit(urljoin(self.base + "/", more))
        path = parts.path[len(urlsplit(self.base).path):]
        return path + ("" if path.endswith(".json") else ".json") + ("?" + parts.query if parts.query else "")

    def read_topic(self, id: int, stop: threading.Event) -> Topic:
        """Reads a topic with every post in it, each also as its author typed it ("raw")."""
        data = self._get(f"/t/{id}.json?include_raw=1", stop)
        try:
            posts = {p["id"]: p for p in data["post_stream"]["posts"]}
            wanted = data["post_stream"].get("stream")
            if wanted is None:                  # left out when a topic has 10,000 posts or more
                wanted = self._get(f"/t/{id}/post_ids.json?post_number=1", stop)["post_ids"]
            missing = self._add_posts(id, posts, wanted, stop)
        except (KeyError, TypeError) as e:
            raise ForumError(Problem.TROUBLE, e) from None
        except ForumError as e:
            if e.problem != Problem.NOT_FOUND:
                raise
            raise ForumError(Problem.TROUBLE, e) from None      # the forum showed the topic a moment ago: no reason to call it deleted
        data["post_stream"]["posts"] = sorted(posts.values(), key=lambda p: p["post_number"])
        data["missing_posts"] = missing
        return Topic(_kept(data))

    def read_replies(self, info: TopicInfo, stop: threading.Event) -> Topic:
        """Only the posts that somebody wrote in the topic of somebody else."""
        try:
            posts: dict[int, dict] = {}
            missing = self._add_posts(info.id, posts, info.replies, stop)
            if not posts:
                raise ForumError(Problem.NOT_FOUND)
            in_order = sorted(posts.values(), key=lambda p: p["post_number"])
            return Topic(_kept({"id": info.id, "title": info.title, "category_id": info.section, "created_at": in_order[0]["created_at"], "last_posted_at": in_order[-1]["created_at"],
                                "posts_count": len(in_order), "missing_posts": missing, "post_stream": {"posts": in_order}}))
        except (KeyError, TypeError) as e:
            raise ForumError(Problem.TROUBLE, e) from None

    def _add_posts(self, id: int, posts: dict[int, dict], wanted, stop: threading.Event) -> int:
        """Reads the posts that are not there yet, many at once. Returns how many the forum no longer has."""
        left = [p for p in wanted if p not in posts]
        missing, at_once = 0, 200
        while left:
            asked = left[:at_once]
            try:        # a server may be unable to give many posts at once, so a gate that gives up on them is not asked often
                answer = self._get(f"/t/{id}/posts.json?{'&'.join(f'post_ids[]={p}' for p in asked)}&include_raw=1", stop, gates=1 if len(asked) > 20 else None)
            except ForumError as e:
                if e.problem != Problem.TROUBLE or e.status in (429, 503) or len(asked) <= 20:
                    raise
                at_once = max(20, len(asked) // 2)
                continue
            got = {p["id"]: p for p in answer["post_stream"]["posts"]}
            posts.update(got)
            rest = [p for p in asked if p not in got]
            left = left[len(asked):]
            if len(rest) < len(asked):
                left += rest                # ask once more, later
            else:
                missing += len(rest)        # deleted in the meantime
        return missing
