import re
import unittest

from forumkeeper.posts import File, files_in, plain, render, typed

FORUM, CDN = "https://forum.example.com", "https://cdn.example.com"
LIGHTBOX = (f'<div class="lightbox-wrapper"><a class="lightbox" href="{CDN}/original/2X/0/big.jpeg" data-download-href="/uploads/short-url/1t.jpeg?dl=1" title="image">'
            f'<img src="{CDN}/optimized/2X/0/big_690x388.jpeg" alt="image" width="690" height="388" srcset="{CDN}/optimized/2X/0/big_2x.jpeg 2x">'
            '<div class="meta"><svg class="fa"><use href="#far-image"></use></svg><span class="filename">image</span><span class="informations">908×1218 116 KB</span></div></a></div>')


def show(html, file=lambda f: None, page=lambda url: None, polls=None):
    return render(html, FORUM, file, page, polls or {})


class Posts(unittest.TestCase):
    def test_a_picture_is_kept_once_in_full_size(self):
        self.assertEqual(files_in(LIGHTBOX, FORUM), [File("picture", CDN + "/original/2X/0/big.jpeg", CDN + "/optimized/2X/0/big_690x388.jpeg")])
        html = show(LIGHTBOX, lambda f: "01.jpg")
        for part in ('href="01.jpg"', '<img src="01.jpg"', 'width="690"', 'loading="lazy"'):
            self.assertIn(part, html)
        for part in ("srcset", "116 KB", "svg", "cdn.example.com"):     # the name and size label under every picture goes too
            self.assertNotIn(part, html)

    def test_a_source_inside_a_picture_swallows_nothing(self):
        html = ('<p>see</p><picture><source srcset="/a.webp" type="image/webp"><source src="/a.mp4"><img src="/a.png"></picture>'
                '<p>then <a href="https://x.example/guide">the guide</a> and</p>' + LIGHTBOX)
        self.assertEqual([(f.kind, f.url) for f in files_in(html, FORUM)], [("picture", FORUM + "/a.png"), ("picture", CDN + "/original/2X/0/big.jpeg")])
        shown = show(html, lambda f: "01.png")
        self.assertIn('<a href="https://x.example/guide">the guide</a> and', shown)
        self.assertEqual(shown.count('<img src="01.png"'), 2)

    def test_a_picture_that_was_not_saved_says_so_and_keeps_its_address(self):
        html = show(LIGHTBOX)
        self.assertNotIn("<img", html)
        self.assertIn(f'class="not-saved" href="{CDN}/original/2X/0/big.jpeg"', html)
        self.assertNotIn('<a class="lightbox"', html)       # no link inside a link

    def test_finds_every_kind_of_file_in_order(self):
        found = files_in(
            '<p>a <img src="/images/emoji/twitter/smile.png?v=12" title=":smile:" class="emoji" alt=":smile:"></p>'
            f'<p><img src="{CDN}/original/1X/one.png" width="10" height="10"></p>' + LIGHTBOX +
            '<p><a class="attachment" href="/uploads/short-url/sounds.zip">sounds.zip</a> (4.2 MB)</p>'
            f'<div class="video-container"><video controls=""><source src="{CDN}/original/4X/a.mp4"><a href="{CDN}/original/4X/a.mp4">{CDN}/original/4X/a.mp4</a></video></div>'
            f'<div class="video-placeholder-container" data-video-src="{CDN}/original/4X/b.mp4"></div>'
            f'<p><a href="{CDN}/original/3X/linked.png">picture</a> <a href="https://elsewhere.example/x.png">elsewhere</a></p>' + LIGHTBOX, FORUM)
        self.assertEqual([(f.kind, f.url) for f in found], [
            ("emoji", FORUM + "/images/emoji/twitter/smile.png?v=12"), ("picture", CDN + "/original/1X/one.png"), ("picture", CDN + "/original/2X/0/big.jpeg"),
            ("other", FORUM + "/uploads/short-url/sounds.zip"), ("other", CDN + "/original/4X/a.mp4"), ("other", CDN + "/original/4X/b.mp4"),
            ("picture", CDN + "/original/3X/linked.png")])

    def test_small_icons_and_quote_portraits_are_left_out(self):
        html = ('<aside class="quote" data-username="bob" data-post="3" data-topic="55"><div class="title"><div class="quote-controls"></div>'
                '<img alt="" width="24" height="24" src="/user_avatar/x/bob/48/1.png" class="avatar"> bob:</div><blockquote><p>So.</p></blockquote></aside>'
                '<aside class="onebox"><header class="source"><img src="https://site.example/favicon.ico" class="site-icon" width="32" height="32"><a href="https://site.example/a">site</a></header></aside>')
        self.assertEqual(files_in(html, FORUM), [])
        shown = show(html, page=lambda url: "55.html#post_3" if url == FORUM + "/t/55/3" else None)
        self.assertNotIn("<img", shown)
        self.assertNotIn("not-saved", shown)
        self.assertIn('href="55.html#post_3"', shown)           # a quote leads to the post it quotes
        self.assertIn('href="https://site.example/a"', shown)

    def test_links_lead_to_saved_pages_or_to_the_full_address(self):
        html = show('<a href="/t/other/12/4">a</a><a href="/t/other/13">b</a><a class="mention" href="/u/bob">@bob</a><a href="#p">c</a><a href="mailto:x@y.z">d</a>',
                    page=lambda url: "12.html#post_4" if url == FORUM + "/t/other/12/4" else None)
        self.assertIn('<a href="12.html#post_4">a</a>', html)
        self.assertIn(f'<a href="{FORUM}/t/other/13">b</a>', html)
        self.assertIn(f'href="{FORUM}/u/bob"', html)
        self.assertIn("mailto:x@y.z", html)

    def test_votes_replace_the_empty_poll(self):
        poll = ('<p>before</p><div class="poll" data-poll-status="open" data-poll-name="poll"><div class="poll-container"><div class="poll-title">Add it?</div><ul><li>Yes</li><li>No</li></ul></div>'
                '<div class="poll-info"><div><span class="info-number">0</span> <span>voters</span></div></div></div><p>after</p>')
        self.assertEqual(show(poll, polls={"poll": "<b>317 to 18</b>"}), "<p>before</p><b>317 to 18</b><p>after</p>")
        self.assertIn("Add it?", show(poll))        # without results the question itself stays

    def test_nothing_in_a_post_can_run_code_or_load_anything(self):
        for evil in ("<script>alert(1)</script>x", "<SCRIPT src=//evil.example/x.js></SCRIPT >x", "<scr<script>ipt>alert(1)</script>x", "<img src=x onerror=alert(1)>x",
                     "<img src=\"x\" ONERROR = 'alert(1)' />x", "<a href=\"javascript:alert(1)\">x</a>", "<a href=\" java\nscript:alert(1)\">x</a>",
                     "<a href=\"&#106;avascript:alert(1)\">x</a>", "<a href='data:text/html,<script>alert(1)</script>'>x</a>", "<svg onload=alert(1)><animate onbegin=alert(1)></svg>x",
                     "<iframe src=\"javascript:alert(1)\"></iframe>x", "<style>*{background:url(//evil.example)}</style>x", "<p style=\"background:url(//evil.example)\">x</p>",
                     "<p style=\"background-color:u\\72l(//evil.example)\">x</p>", "<form action=//evil.example><input name=a><button>x</button></form>",
                     "<object data=x></object><embed src=x><link rel=stylesheet href=//evil.example><meta http-equiv=refresh content=0>x",
                     "<a title=\"&quot; onclick=&quot;alert(1)\" href=\"https://ok.example\">x</a>", "<!--><script>alert(1)</script>-->x", "x<![CDATA[<script>alert(1)</script>]]>",
                     "x<math><mi//xlink:href=\"data:x,<script>alert(1)</script>\">", "<a href=\"vbscript:x\">x</a>", "<a href=\"file:///C:/x\">x</a>", "x<plaintext><img src=x onerror=alert(1)>",
                     "x</p><base href=//evil.example>", "x<iframe srcdoc=\"<script>alert(1)</script>\">", "x<template><script>alert(1)</script>"):
            html = show(evil, lambda f: "01.png")
            self.assertIn("x", html, evil)
            for tag in re.findall(r"<[^>]*>", html):
                bare = re.sub(r'"[^"]*"', '""', tag.lower())
                self.assertNotRegex(bare, r"<(script|style|svg|iframe|form|object|embed|link|meta|input|base|math|template|plaintext)\b", evil)
                self.assertNotRegex(bare, r"\son\w+\s*=", evil)
                for address in re.findall(r'(?:src|href)="([^"]*)"', tag):
                    self.assertRegex(address, r"^(https?://|mailto:|01\.png$)", evil)
                self.assertNotIn("evil.example", "".join(re.findall(r'(?:src|style)="([^"]*)"', tag)), evil)

    def test_a_broken_post_cannot_break_the_page_around_it(self):
        self.assertEqual(show("</div></article><div><b>x"), "<div><b>x</b></div>")
        self.assertEqual(show("1 < 2 &amp; 3 &gt; 2<br/>"), "1 &lt; 2 &amp; 3 &gt; 2<br>")
        self.assertEqual(show("<div><p>a</div>b"), "<div><p>a</p></div>b")

    def test_formatting_people_use_stays(self):
        html = show('<details><summary>Spoiler</summary><p><span style="color:#ff0000">red</span></p></details><table><tr><td style="text-align:center" colspan="2">1</td></tr></table>'
                    '<ol start="3"><li>x</li></ol><span class="spoiler">hidden</span>')
        for part in ("<details><summary>Spoiler</summary>", 'style="color:#ff0000"', 'style="text-align:center"', 'colspan="2"', '<ol start="3">', 'class="spoiler"'):
            self.assertIn(part, html)
        self.assertEqual(show('<font color="Red">a</font><font color="url(x)" size="7">b</font>'), '<span style="color:Red">a</span><span>b</span>')
        self.assertIn('href="https://www.youtube.com/embed/abc"', show('<iframe src="https://www.youtube.com/embed/abc"></iframe>'))

    def test_what_people_typed_names_the_saved_files(self):
        html = ('<p><img src="/uploads/1.png" data-base62-sha1="1tAb"> <a class="lightbox" href="/uploads/2.png"><img src="/uploads/2s.png" data-base62-sha1="2xYz"></a>'
                '<a class="attachment" href="/uploads/short-url/3Q.zip">mod.zip</a></p>')
        saved = {FORUM + "/uploads/1.png": "01.png", FORUM + "/uploads/2.png": "02.png", FORUM + "/uploads/short-url/3Q.zip": "03.zip"}
        raw = "**Look** ![my|tank|690x388, 50%](upload://1tAb.png)![](upload://2xYz.png) [mod.zip|attachment](upload://3Q.zip) (4 MB) ![gone](upload://9.png) ![far](https://far.example/a.png)"
        self.assertEqual(typed(raw, html, FORUM, lambda f: saved.get(f.url)), "**Look** [01.png][02.png] [03.zip] (4 MB) [gone] ![far](https://far.example/a.png)")

    def test_plain_text_for_searching_has_no_quotes_or_labels(self):
        self.assertEqual(plain('<aside class="quote"><div class="title">bob:</div><blockquote>old words</blockquote></aside><p>Tiger &amp; <b>Sher</b>man</p>' + LIGHTBOX + "<p>second<br>line</p>"),
                         "Tiger & Sherman second line")


if __name__ == "__main__":
    unittest.main()
