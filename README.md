# discourse-keeper

Downloads a [Discourse](https://www.discourse.org/) forum and turns it into plain HTML files you
can open without an internet connection: topics, every reply, the images inside them, and a search
box. Open `index.html` locally, or drop the folder on GitHub Pages or any other static host.

[한국어 설명은 여기](README.ko.md)

I started this after Gaijin announced that the official War Thunder forum goes read-only on
December 28 and gets deleted after February 8, 2027. Archive sites usually keep the text and lose
the screenshots, and the Discourse backup scripts I could find were either abandoned or needed
admin access. This one reads the same public JSON the forum's own pages use, so no account is needed.

## Install

Python 3.9 or newer. No other dependencies.

```
pip install git+https://github.com/leewonseok123/discourse-keeper
```

## Usage

```
discourse-keeper archive https://forum.example.com -o my-archive
```

When it finishes, open `my-archive/index.html`.

A big forum takes a long time at a polite speed, so it makes sense to start with the parts you care about:

```
discourse-keeper archive https://forum.warthunder.com -o wt --category historical-discussion
discourse-keeper archive https://forum.warthunder.com -o wt --tag tank --max-topics 200
```

You can stop it with Ctrl+C whenever you like. Run the same command again and it picks up where it
left off. Topics that haven't changed are skipped, so running it again a week later only fetches the
new replies.

If you mistype a category it prints the real list. Some forums have two categories with the same
slug (War Thunder has two called `aircraft`); use the number in that case.

| Option | |
|---|---|
| `--category SLUG` | Only this category. Slug, number or name. Can be repeated. |
| `--tag TAG` | Only topics with this tag. Can be repeated. |
| `--max-topics N` | Stop after N topics. |
| `--delay SECONDS` | Pause between requests to the same host. Default 1. |
| `--no-images` | Text only. |
| `--attachments` | Also save attached files (zip, pdf and so on). |
| `--max-file-mb N` | Skip files bigger than N MB. Default 25. |
| `--ignore-robots` | Don't read robots.txt. Only for a forum you run yourself. |

`discourse-keeper crawl` only downloads. `discourse-keeper build my-archive` rebuilds the HTML from
what's already downloaded, which is handy after an update to the page templates.

## What ends up in the folder

```
my-archive/
  index.html          categories, latest topics, search
  c/<id>.html         topic list for each category
  t/<id>.html         one page per topic
  assets/             images and attachments
  search-index.js     search data (titles, tags, first posts)
  _data/              raw JSON, used to resume and rebuild
```

Links between topics you saved point to the local pages. Links to anything you didn't save still go
to the live forum.

## Please go easy on the forum

By default it sends one request per second to each host, backs off when the server answers 429,
reads robots.txt and skips whatever it disallows. Turning `--delay` way down is a good way to get
your IP blocked.

It only sees what a logged-out visitor sees, so private categories and messages aren't included.

## Before you publish an archive

Posts belong to the people who wrote them, and every forum has its own terms. Keeping a copy for
yourself and putting someone else's whole forum back on the public web are two different things,
and the second one is your call. The generated pages carry `noindex` so search engines skip them.

## Known gaps

- Search covers titles, tags and the first post of each topic, not every reply.
- Polls and likes show up as they appear in the post text, not as working widgets.
- So far it has been tested on small runs against forum.warthunder.com and on a fake forum in the
  test suite. Nobody has pushed a whole large forum through it yet. If something breaks, please
  open an issue with the forum address and the command you ran.

## Tests

```
python -m unittest -v tests.test_archive
```

The tests start a fake Discourse server on localhost, so they don't touch any real forum.

## License

MIT
