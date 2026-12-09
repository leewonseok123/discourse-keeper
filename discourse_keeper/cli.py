import argparse
import sys

from . import __version__
from .client import Client, HttpError
from .crawl import crawl
from .render import build


def _add_crawl_args(p):
    p.add_argument("url", help="forum address, e.g. https://forum.example.com")
    p.add_argument("-o", "--out", required=True, help="folder to save the archive in")
    p.add_argument("--category", action="append", default=[], metavar="SLUG",
                   help="only this category (slug, id or name); repeat for more")
    p.add_argument("--tag", action="append", default=[], help="only topics with this tag; repeat for more")
    p.add_argument("--max-topics", type=int, help="stop after this many topics")
    p.add_argument("--delay", type=float, default=1.0,
                   help="seconds between requests to one host (default 1.0)")
    p.add_argument("--no-images", action="store_true", help="do not download images")
    p.add_argument("--attachments", action="store_true", help="also download attached files")
    p.add_argument("--max-file-mb", type=float, default=25, help="skip files bigger than this (default 25)")
    p.add_argument("--user-agent", help="custom User-Agent header")
    p.add_argument("--ignore-robots", action="store_true",
                   help="do not read robots.txt (only for forums you run yourself)")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        prog="discourse-keeper",
        description="Save a Discourse forum as a static site that works offline.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    _add_crawl_args(sub.add_parser("archive", help="download, then build the site (most people want this)"))
    _add_crawl_args(sub.add_parser("crawl", help="only download"))
    b = sub.add_parser("build", help="only (re)build the HTML from what was downloaded")
    b.add_argument("out", help="archive folder")
    args = parser.parse_args(argv)

    if args.command == "build":
        build(args.out)
        return 0

    if args.delay < 0.5:
        print("Note: a delay under 0.5s can get you rate-limited or blocked. Be kind to the forum.")
    try:
        client = Client(args.url, delay=args.delay, user_agent=args.user_agent,
                        respect_robots=not args.ignore_robots)
        stats = crawl(client, args.out, categories=args.category, tags=args.tag,
                      max_topics=args.max_topics, images=not args.no_images,
                      attachments=args.attachments, max_asset_mb=args.max_file_mb)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue where it left off.")
        return 130
    except HttpError as err:
        print(f"Stopped: {err}. Run the same command again later to continue.")
        return 1
    except ValueError as err:
        print(err)
        return 2
    print(f"Saved {stats['saved']} topics, {stats['unchanged']} unchanged, "
          f"{stats['skipped']} skipped, {stats['files']} new files, {client.requests} requests.")
    if args.command == "archive":
        build(args.out)
    return 0
