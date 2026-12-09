"""Turn an archive folder into static HTML pages with an offline search."""

import html
import json
from collections import defaultdict
from pathlib import Path

from .crawl import Archive, read_json
from .links import plain_text, rewrite

PER_PAGE = 100
EXCERPT = 300

CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--muted:#6b6b70;--line:#e4e4e7;--card:#fafafa;--link:#0b62c4;--quote:#f1f1f3}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#e8e8ea;--muted:#9a9aa2;--line:#2c2c31;--card:#1b1b1e;--link:#6aa8ff;--quote:#222226}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,-apple-system,"Segoe UI","Noto Sans KR",sans-serif}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
header.top{border-bottom:1px solid var(--line);padding:12px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header.top .site{font-weight:700;color:var(--fg)}
main{max-width:920px;margin:0 auto;padding:20px}
.note{font-size:13px;color:var(--muted)}
h1{font-size:26px;line-height:1.3;margin:8px 0 4px}
h2{font-size:19px;margin:28px 0 8px}
.crumbs{font-size:14px;color:var(--muted)}
.tag{display:inline-block;font-size:12px;border:1px solid var(--line);border-radius:4px;padding:0 6px;margin-right:4px;color:var(--muted)}
table.list{width:100%;border-collapse:collapse}
table.list td{padding:9px 6px;border-bottom:1px solid var(--line);vertical-align:top}
table.list td.num{text-align:right;color:var(--muted);white-space:nowrap;font-size:14px}
.post{display:flex;gap:14px;padding:18px 0;border-bottom:1px solid var(--line)}
.avatar{flex:0 0 40px;height:40px;border-radius:50%;background:var(--line);display:flex;align-items:center;justify-content:center;font-weight:700;color:var(--muted)}
.body{min-width:0;flex:1}
.meta{display:flex;gap:10px;flex-wrap:wrap;font-size:14px;color:var(--muted);margin-bottom:6px}
.meta .who{font-weight:600;color:var(--fg)}
.cooked img{max-width:100%;height:auto}
.cooked img.emoji{width:20px;height:20px;vertical-align:text-bottom}
.cooked pre{overflow:auto;background:var(--card);padding:10px;border-radius:6px}
.cooked blockquote,.cooked aside.quote .title+blockquote{margin:8px 0;padding:6px 12px;background:var(--quote);border-left:3px solid var(--line)}
.cooked aside.quote .title{font-size:14px;color:var(--muted)}
.cooked aside.quote .title img{width:20px;height:20px;border-radius:50%;vertical-align:middle}
.cooked aside.onebox{border:1px solid var(--line);padding:10px;border-radius:6px;margin:8px 0}
.cooked table{border-collapse:collapse}.cooked td,.cooked th{border:1px solid var(--line);padding:4px 8px}
.pager{display:flex;gap:12px;margin:20px 0}
#q{width:100%;font-size:17px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}
#results .hit{padding:10px 0;border-bottom:1px solid var(--line)}
#results .hit p{margin:2px 0 0;font-size:14px;color:var(--muted)}
footer{max-width:920px;margin:30px auto;padding:0 20px 30px;font-size:13px;color:var(--muted)}
"""

SEARCH_JS = r"""
(function(){
  var box=document.getElementById('q'), out=document.getElementById('results'), info=document.getElementById('count');
  if(!box||!window.DK_INDEX)return;
  var rows=window.DK_INDEX.map(function(r){return {r:r,hay:(r[1]+' '+r[2]+' '+r[4]+' '+r[5]).toLowerCase()};});
  function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  function run(){
    var q=box.value.trim().toLowerCase(); var terms=q.split(/\s+/).filter(Boolean);
    if(!terms.length){out.innerHTML='';info.textContent='';return;}
    var hits=[];
    for(var i=0;i<rows.length;i++){var ok=true;for(var j=0;j<terms.length;j++){if(rows[i].hay.indexOf(terms[j])<0){ok=false;break;}} if(ok)hits.push(rows[i].r);}
    hits.sort(function(a,b){var ta=a[1].toLowerCase().indexOf(terms[0])>=0?0:1, tb=b[1].toLowerCase().indexOf(terms[0])>=0?0:1; return ta-tb || (a[3]<b[3]?1:-1);});
    info.textContent=hits.length+' result'+(hits.length===1?'':'s')+(hits.length>200?' (showing 200)':'');
    out.innerHTML=hits.slice(0,200).map(function(r){return '<div class="hit"><a href="t/'+r[0]+'.html">'+esc(r[1])+'</a> <span class="note">'+esc(r[2])+' · '+esc(r[3])+'</span><p>'+esc(r[5].slice(0,180))+'</p></div>';}).join('');
  }
  var timer; box.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(run,120);});
  var m=location.search.match(/[?&]q=([^&]*)/); if(m){box.value=decodeURIComponent(m[1].replace(/\+/g,' '));run();}
})();
"""


def esc(value):
    return html.escape(str(value if value is not None else ""))


def day(value):
    return (value or "")[:10]


def when(value):
    return (value or "")[:16].replace("T", " ") + (" UTC" if value else "")


def page(title, body, prefix, meta):
    site = esc(meta.get("title") or "Archive")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{esc(title)} - {site}</title>
<link rel="stylesheet" href="{prefix}static/style.css">
</head><body>
<header class="top"><a class="site" href="{prefix}index.html">{site}</a>
<a href="{prefix}index.html#search">Search</a>
<span class="note">Archived copy of <a href="{esc(meta.get('base_url'))}">{esc(meta.get('base_url'))}</a></span></header>
<main>{body}</main>
<footer>Saved {esc(day(meta.get('last_run')))} with {esc(meta.get('tool'))}.
Posts belong to their authors. This copy is read-only.</footer>
</body></html>
"""


class Categories:
    def __init__(self, cats):
        self.by_id = {c.get("id"): c for c in cats}

    def name(self, cid):
        cat = self.by_id.get(cid)
        if not cat:
            return "Uncategorized" if cid is None else f"Category {cid}"
        parent = self.by_id.get(cat.get("parent_category_id"))
        return f"{parent.get('name')} › {cat.get('name')}" if parent else str(cat.get("name"))


def cat_key(cid):
    return "none" if cid is None else cid


def topic_rows(topics, cats, prefix):
    rows = []
    for t in topics:
        tags = "".join(f'<span class="tag">{esc(x)}</span>' for x in t.get("tags") or [])
        rows.append(
            f'<tr><td><a href="{prefix}t/{t["id"]}.html">{esc(t.get("title"))}</a> {tags}'
            f'<div class="note">{esc(cats.name(t.get("category_id")))}</div></td>'
            f'<td class="num">{max(0, (t.get("posts_count") or 1) - 1)} replies</td>'
            f'<td class="num">{esc(day(t.get("last_posted_at") or t.get("created_at")))}</td></tr>')
    return '<table class="list">' + "".join(rows) + "</table>"


def render_topic(topic, meta, cats, assets, ids):
    base = meta["base_url"]
    tid = topic["id"]
    posts = []
    for p in topic.get("posts") or []:
        who = p.get("username") or "?"
        n = p.get("post_number")
        reply = p.get("reply_to_post_number")
        reply_html = f'<a href="#post_{reply}">reply to #{reply}</a>' if reply else ""
        name = f' <span>{esc(p.get("name"))}</span>' if p.get("name") and p.get("name") != who else ""
        cooked = rewrite(p.get("cooked"), base, assets, ids, "../")
        posts.append(
            f'<article class="post" id="post_{n}"><div class="avatar">{esc(who[:1].upper())}</div>'
            f'<div class="body"><div class="meta"><span class="who">{esc(who)}</span>{name}'
            f'<span>{esc(when(p.get("created_at")))}</span>{reply_html}'
            f'<a href="#post_{n}">#{n}</a></div><div class="cooked">{cooked}</div></div></article>')
    tags = "".join(f'<span class="tag">{esc(x)}</span>' for x in topic.get("tags") or [])
    cid = topic.get("category_id")
    original = f"{base}/t/{topic.get('slug') or 'topic'}/{tid}"
    body = (f'<div class="crumbs"><a href="../c/{cat_key(cid)}.html">{esc(cats.name(cid))}</a></div>'
            f'<h1>{esc(topic.get("title"))}</h1><div>{tags}</div>'
            f'<p class="note">{len(posts)} posts · started {esc(day(topic.get("created_at")))} · '
            f'<a href="{esc(original)}">original</a></p>' + "".join(posts))
    return page(topic.get("title") or f"Topic {tid}", body, "../", meta)


def build(out_dir, log=print):
    archive = Archive(out_dir)
    meta = read_json(archive.data / "meta.json")
    if not meta:
        raise SystemExit(f"No archive found in {out_dir}. Run 'discourse-keeper crawl' first.")
    cats = Categories((read_json(archive.data / "site.json", {}) or {}).get("categories") or [])
    assets = {k: v for k, v in archive.assets.items() if v}
    ids = set(archive.topic_ids())
    root = Path(out_dir)
    (root / "static").mkdir(parents=True, exist_ok=True)
    (root / "t").mkdir(exist_ok=True)
    (root / "c").mkdir(exist_ok=True)
    (root / "static" / "style.css").write_text(CSS.strip() + "\n", encoding="utf-8")
    (root / "static" / "search.js").write_text(SEARCH_JS.strip() + "\n", encoding="utf-8")

    summaries, index = [], []
    for tid in sorted(ids):
        topic = archive.load_topic(tid)
        if not topic:
            continue
        (root / "t" / f"{tid}.html").write_text(
            render_topic(topic, meta, cats, assets, ids), encoding="utf-8")
        first = (topic.get("posts") or [{}])[0]
        summary = {k: topic.get(k) for k in ("id", "title", "category_id", "tags",
                                             "posts_count", "created_at", "last_posted_at")}
        summaries.append(summary)
        index.append([tid, topic.get("title") or "", cats.name(topic.get("category_id")),
                      day(topic.get("created_at")), " ".join(topic.get("tags") or []),
                      plain_text(first.get("cooked"), EXCERPT)])

    summaries.sort(key=lambda t: t.get("last_posted_at") or t.get("created_at") or "", reverse=True)
    by_cat = defaultdict(list)
    for t in summaries:
        by_cat[t.get("category_id")].append(t)
    for cid, topics in by_cat.items():
        key = cat_key(cid)
        pages = max(1, -(-len(topics) // PER_PAGE))
        for n in range(pages):
            name = f"{key}.html" if n == 0 else f"{key}-{n + 1}.html"
            nav = []
            if n > 0:
                nav.append(f'<a href="{key}.html">« first</a>' if n == 1 else
                           f'<a href="{key}-{n}.html">« newer</a>')
            if n + 1 < pages:
                nav.append(f'<a href="{key}-{n + 2}.html">older »</a>')
            pager = f'<div class="pager">{"".join(nav)}<span class="note">page {n + 1} of {pages}</span></div>'
            body = (f'<h1>{esc(cats.name(cid))}</h1><p class="note">{len(topics)} topics</p>'
                    + topic_rows(topics[n * PER_PAGE:(n + 1) * PER_PAGE], cats, "../") + pager)
            (root / "c" / name).write_text(page(cats.name(cid), body, "../", meta), encoding="utf-8")

    cat_items = sorted(by_cat.items(), key=lambda kv: -len(kv[1]))
    cat_list = "".join(f'<tr><td><a href="c/{cat_key(cid)}.html">{esc(cats.name(cid))}</a></td>'
                       f'<td class="num">{len(ts)} topics</td></tr>' for cid, ts in cat_items)
    body = (f'<h1>{esc(meta.get("title"))}</h1>'
            f'<p class="note">{esc(meta.get("description"))}</p>'
            f'<p class="note">{len(summaries)} topics saved from '
            f'<a href="{esc(meta.get("base_url"))}">{esc(meta.get("base_url"))}</a>.</p>'
            f'<h2 id="search">Search</h2><input id="q" type="search" placeholder="Search titles and first posts" autocomplete="off">'
            f'<p class="note" id="count"></p><div id="results"></div>'
            f'<h2>Categories</h2><table class="list">{cat_list}</table>'
            f'<h2>Latest activity</h2>' + topic_rows(summaries[:30], cats, "")
            + '<script src="search-index.js"></script><script src="static/search.js"></script>')
    (root / "index.html").write_text(page("Home", body, "", meta), encoding="utf-8")
    (root / "search-index.js").write_text(
        "window.DK_INDEX=" + json.dumps(index, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8")
    log(f"Built {len(summaries)} topic pages in {root}")
    return len(summaries)
