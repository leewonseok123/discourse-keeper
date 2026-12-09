"""Download topics, posts and images from a Discourse forum into an archive folder."""

import datetime
import hashlib
import json
import os
from pathlib import Path

from . import __version__
from .client import Disallowed, HttpError, TooLarge
from .links import asset_urls

POST_FIELDS = ("id", "post_number", "username", "name", "created_at", "updated_at",
               "cooked", "reply_to_post_number", "avatar_template", "post_type",
               "hidden", "user_title")
TOPIC_FIELDS = ("id", "title", "slug", "category_id", "created_at", "last_posted_at",
                "posts_count", "views", "like_count", "closed", "archived", "pinned")
CHUNK = 20  # Discourse returns at most 20 posts per request


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def tag_names(tags):
    return [t.get("name") if isinstance(t, dict) else t for t in (tags or [])]


class Archive:
    """Folder layout: _data/ holds raw data, assets/ holds files, the rest is the site."""

    def __init__(self, out_dir):
        self.root = Path(out_dir)
        self.data = self.root / "_data"
        self.topics = self.data / "topics"
        self.assets_dir = self.root / "assets"
        self.assets_file = self.data / "assets.json"
        self.assets = read_json(self.assets_file, {})

    def topic_path(self, tid):
        return self.topics / f"{tid}.json"

    def load_topic(self, tid):
        return read_json(self.topic_path(tid))

    def save_topic(self, topic):
        write_json(self.topic_path(topic["id"]), topic)

    def save_assets(self):
        write_json(self.assets_file, self.assets)

    def topic_ids(self):
        if not self.topics.exists():
            return []
        return sorted(int(p.stem) for p in self.topics.glob("*.json") if p.stem.isdigit())


def find_categories(site, wanted):
    """Match --category values (slug, id or name) to category records."""
    cats = site.get("categories") or []
    result = []
    for value in wanted:
        low = str(value).lower()
        match = [c for c in cats if str(c.get("id")) == low or str(c.get("slug", "")).lower() == low
                 or str(c.get("name", "")).lower() == low]
        if not match:
            names = ", ".join(sorted(f"{c.get('slug') or c.get('name')} ({c.get('id')})"
                                     for c in cats)) or "(none found)"
            raise SystemExit(f"Category '{value}' not found. Known categories: {names}")
        if len(match) > 1:
            options = ", ".join(f"{c.get('id')} ({c.get('name')})" for c in match)
            raise SystemExit(f"'{value}' matches several categories; use the number instead: {options}")
        result.append(match[0])
    return result


def load_site(client):
    site = client.get_json("/site.json")
    if not site.get("categories"):  # some forums load categories lazily
        try:
            listing = client.get_json("/categories.json", {"include_subcategories": "true"})
            cats = []
            for cat in listing.get("category_list", {}).get("categories", []):
                cats.append(cat)
                cats.extend(cat.get("subcategory_list") or [])
            site["categories"] = cats
        except (HttpError, Disallowed):
            pass
    try:
        info = client.get_json("/site/basic-info.json")
    except (HttpError, Disallowed):
        info = {}
    return site, info


def iter_listing(client, path):
    page = 0
    while True:
        data = client.get_json(path, {"page": page})
        listing = data.get("topic_list") or {}
        topics = listing.get("topics") or []
        if not topics:
            return
        yield from topics
        if not listing.get("more_topics_url"):
            return
        page += 1


def listing_paths(categories, tags):
    if categories:
        return [f"/c/{c.get('slug') or 'c'}/{c['id']}.json" for c in categories]
    if tags:
        return [f"/tag/{t}.json" for t in tags]
    return ["/latest.json"]


def fetch_topic(client, tid):
    data = client.get_json(f"/t/{tid}.json")
    stream = data.get("post_stream") or {}
    posts = list(stream.get("posts") or [])
    have = {p["id"] for p in posts}
    missing = [pid for pid in stream.get("stream") or [] if pid not in have]
    for start in range(0, len(missing), CHUNK):
        chunk = missing[start:start + CHUNK]
        more = client.get_json(f"/t/{tid}/posts.json", [("post_ids[]", pid) for pid in chunk])
        posts.extend((more.get("post_stream") or {}).get("posts") or [])
    unique = {p["id"]: p for p in posts}
    posts = sorted(unique.values(), key=lambda p: p.get("post_number") or 0)
    topic = {k: data.get(k) for k in TOPIC_FIELDS}
    topic["tags"] = tag_names(data.get("tags"))
    topic["posts"] = [{k: p.get(k) for k in POST_FIELDS} for p in posts]
    return topic


def save_assets_for(client, archive, topic, attachments, max_bytes, log):
    archive.assets_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    for post in topic["posts"]:
        for url in asset_urls(post.get("cooked"), client.base, attachments):
            if url in archive.assets:
                continue
            name = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
            try:
                final = client.download(url, archive.assets_dir / name, max_bytes)
                archive.assets[url] = "assets/" + os.path.basename(final)
                saved += 1
            except TooLarge:
                log(f"  skipped (bigger than limit): {url}")
                archive.assets[url] = None
            except Disallowed:
                archive.assets[url] = None
            except HttpError as err:
                if 400 <= err.status < 500:
                    archive.assets[url] = None  # gone for good; do not ask again
                else:
                    log(f"  could not get {url} ({err}); will try again next run")
    if saved:
        archive.save_assets()
    return saved


def crawl(client, out_dir, categories=(), tags=(), max_topics=None, images=True,
          attachments=False, max_asset_mb=25, log=print):
    archive = Archive(out_dir)
    site, info = load_site(client)
    write_json(archive.data / "site.json", {"categories": site.get("categories") or []})
    meta = read_json(archive.data / "meta.json", {}) or {}
    meta.update({
        "base_url": client.base,
        "title": info.get("title") or client.host,
        "description": info.get("description") or "",
        "tool": f"discourse-keeper {__version__}",
        "last_run": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    })
    meta.setdefault("first_run", meta["last_run"])
    write_json(archive.data / "meta.json", meta)

    chosen = find_categories(site, categories) if categories else []
    seen, done = set(), 0
    stats = {"saved": 0, "unchanged": 0, "skipped": 0, "files": 0}
    max_bytes = int(max_asset_mb * 1024 * 1024)
    try:
        for path in listing_paths(chosen, list(tags)):
            log(f"Listing {path}")
            try:
                listing = iter_listing(client, path)
                for item in listing:
                    tid = item.get("id")
                    if tid is None or tid in seen:
                        continue
                    seen.add(tid)
                    old = archive.load_topic(tid)
                    if old and old.get("last_posted_at") == item.get("last_posted_at") \
                            and old.get("posts_count") == item.get("posts_count"):
                        stats["unchanged"] += 1
                    else:
                        try:
                            topic = fetch_topic(client, tid)
                        except Disallowed:
                            log(f"  #{tid}: robots.txt does not allow it, skipped")
                            stats["skipped"] += 1
                            continue
                        except HttpError as err:
                            if err.status and 400 <= err.status < 500:
                                log(f"  #{tid}: {err}, skipped")
                                stats["skipped"] += 1
                                continue
                            raise
                        archive.save_topic(topic)
                        stats["saved"] += 1
                        log(f"  #{tid} {topic.get('title')!s} ({len(topic['posts'])} posts)")
                    if images:
                        topic = archive.load_topic(tid)
                        stats["files"] += save_assets_for(client, archive, topic, attachments,
                                                          max_bytes, log)
                    done += 1
                    if max_topics and done >= max_topics:
                        return stats
            except Disallowed as err:
                log(f"robots.txt does not allow {err}; skipped")
    finally:
        archive.save_assets()
    return stats
