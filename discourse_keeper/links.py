"""Find and rewrite the links inside a post's HTML (Discourse calls it "cooked")."""

import html
import re
import urllib.parse

TAG_RE = re.compile(r"<(img|a|source|video|audio)\b[^>]*>", re.IGNORECASE)
ATTR_RE = re.compile(r'(\s)([\w:-]+)="([^"]*)"')
SRCSET_RE = re.compile(r'\s(?:srcset|data-srcset)="[^"]*"', re.IGNORECASE)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp")


def resolve(base, value):
    value = html.unescape(value).strip()
    if not value or value.startswith(("data:", "mailto:", "javascript:", "#")):
        return None
    return urllib.parse.urljoin(base + "/", value).split("#")[0]


def _attrs(tag):
    return {m.group(2).lower(): m.group(3) for m in ATTR_RE.finditer(tag)}


def asset_urls(cooked, base, attachments=False):
    """URLs of the images (and, if asked, attachments) a post shows."""
    found = []
    for match in TAG_RE.finditer(cooked or ""):
        name = match.group(1).lower()
        attrs = _attrs(match.group(0))
        values = []
        if name in ("img", "source", "video", "audio"):
            values.append(attrs.get("src"))
        elif name == "a":
            classes = attrs.get("class", "").split()
            href = attrs.get("href", "")
            if "lightbox" in classes or href.lower().split("?")[0].endswith(IMAGE_EXT):
                values.append(href)
            elif attachments and "attachment" in classes:
                values.append(href)
        for value in values:
            url = resolve(base, value) if value else None
            if url and url.startswith(("http://", "https://")) and url not in found:
                found.append(url)
    return found


def topic_link(base, url):
    """(topic_id, post_number) if url points to a topic on this forum."""
    if not url.startswith(base + "/t/"):
        return None
    path = urllib.parse.urlsplit(url).path
    prefix = urllib.parse.urlsplit(base).path.rstrip("/") + "/t/"
    parts = [p for p in path[len(prefix):].split("/") if p]
    if not parts:
        return None
    if parts[0].isdigit():
        tid, post = parts[0], parts[1] if len(parts) > 1 else None
    elif len(parts) > 1 and parts[1].isdigit():
        tid, post = parts[1], parts[2] if len(parts) > 2 else None
    else:
        return None
    post = int(post) if post and post.isdigit() else None
    return int(tid), post


def rewrite(cooked, base, assets, topic_ids, prefix):
    """Point images to saved copies and topic links to saved pages.

    assets: {absolute_url: "assets/file.ext"}; topic_ids: ids saved in the archive;
    prefix: path from the page back to the archive root ("" or "../").
    Links that cannot work offline are made absolute so they still reach the forum.
    """
    def fix_tag(match):
        tag = SRCSET_RE.sub("", match.group(0))

        def fix_attr(m):
            name = m.group(2).lower()
            if name not in ("src", "href", "poster", "data-download-href"):
                return m.group(0)
            url = resolve(base, m.group(3))
            if not url:
                return m.group(0)
            local = assets.get(url)
            if local:
                return f'{m.group(1)}{m.group(2)}="{prefix}{html.escape(local)}"'
            link = topic_link(base, url)
            if link and link[0] in topic_ids:
                anchor = f"#post_{link[1]}" if link[1] else ""
                return f'{m.group(1)}{m.group(2)}="{prefix}t/{link[0]}.html{anchor}"'
            return f'{m.group(1)}{m.group(2)}="{html.escape(url)}"'

        return ATTR_RE.sub(fix_attr, tag)

    return TAG_RE.sub(fix_tag, cooked or "")


def plain_text(cooked, limit=None):
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", cooked or "", flags=re.S | re.I)
    text = re.sub(r"<aside\b.*?</aside>", " ", text, flags=re.S | re.I)  # quotes, oneboxes
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = " ".join(text.split())
    return text[:limit] if limit else text
