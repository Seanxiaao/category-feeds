"""Turn blog category pages that have no RSS feed into RSS feeds.

For each source in sources.json:
  1. Fetch the category listing page.
  2. Extract article links that match the source's link_pattern.
  3. For links not seen before, fetch the article page and read its
     title, description and publish date from standard meta tags.
  4. Write feeds/<id>.xml (RSS 2.0) and state/<id>.json.

A source that fails (network error, blocked, page redesigned so no links
match) never wipes its existing feed: the old state is kept and a warning
is printed. The run exits non-zero only if every source failed, so one
broken site doesn't hide the others.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.sax.saxutils import escape

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "PersonalReaderCategoryFeeds/0.1 (personal RSS reader; +https://github.com/)"
REQUEST_GAP_SECONDS = 2.0   # politeness: at least 2 s between requests to one site
FIRST_RUN_LIMIT = 10        # first run: only the 10 newest posts go into the feed (PRD F-6)
MAX_NEW_PER_RUN = 20        # cap article-page fetches per source per run
FEED_SIZE = 50              # items kept in each feed


@dataclass
class Item:
    url: str
    title: str
    description: str = ""
    published: str | None = None      # ISO 8601
    first_seen: str = ""              # ISO 8601

    def sort_key(self) -> str:
        return self.published or self.first_seen


@dataclass
class State:
    seen: list[str] = field(default_factory=list)   # every URL ever seen, in feed or not
    items: list[Item] = field(default_factory=list)  # items that appear in the feed

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text())
        return cls(seen=raw["seen"], items=[Item(**i) for i in raw["items"]])

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(
            {"seen": self.seen, "items": [i.__dict__ for i in self.items]},
            indent=2, ensure_ascii=False) + "\n")


# ---------- pure functions (unit-tested) ----------

def normalize_url(url: str) -> str:
    """Drop query string, fragment and trailing slash so one post has one URL."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, "", ""))


def extract_links(html: str, base_url: str, pattern: str) -> list[str]:
    """Article links on a listing page, in page order, without duplicates."""
    regex = re.compile(pattern)
    soup = BeautifulSoup(html, "lxml")
    out: list[str] = []
    for a in soup.find_all("a", href=True):
        url = normalize_url(urljoin(base_url, a["href"]))
        if regex.match(url) and url not in out:
            out.append(url)
    return out


def parse_article(html: str, url: str) -> Item:
    soup = BeautifulSoup(html, "lxml")

    def meta(*names: str) -> str | None:
        for n in names:
            tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if tag and tag.get("content"):
                return tag["content"].strip()
        return None

    title = meta("og:title", "twitter:title") or (soup.title.string.strip() if soup.title and soup.title.string else url)
    description = meta("og:description", "description", "twitter:description") or ""
    published = meta("article:published_time", "og:published_time", "date", "publish_date")
    if not published:
        t = soup.find("time", attrs={"datetime": True})
        published = t["datetime"] if t else None
    return Item(url=url, title=title, description=description, published=to_iso(published))


def to_iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def merge(state: State, links: list[str], fetch_item, now: str) -> tuple[State, list[str]]:
    """Add new links to the state. Returns the new state and the URLs added to the feed.

    fetch_item(url) -> Item | None is injected so this can be tested offline.
    """
    first_run = not state.seen
    new_links = [u for u in links if u not in state.seen]
    to_feed = new_links[:FIRST_RUN_LIMIT] if first_run else new_links[:MAX_NEW_PER_RUN]

    added: list[str] = []
    for url in to_feed:
        item = fetch_item(url)
        if item is None:
            continue                     # try again next run: not marked as seen
        item.first_seen = now
        state.items.append(item)
        state.seen.append(url)
        added.append(url)

    if first_run:                        # older posts: remember them, but keep them out of the feed
        for url in new_links[FIRST_RUN_LIMIT:]:
            if url not in state.seen:
                state.seen.append(url)

    state.items.sort(key=Item.sort_key, reverse=True)
    state.items = state.items[:FEED_SIZE]
    return state, added


def filter_feed(xml_text: str, categories: list[str]) -> list[Item]:
    """Items from an RSS feed whose <category> is one of `categories`."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    wanted = {c.strip().lower() for c in categories}
    out: list[Item] = []
    for node in ET.fromstring(xml_text).iter("item"):
        cats = {(c.text or "").strip().lower() for c in node.findall("category")}
        if not cats & wanted:
            continue
        pub = node.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub).astimezone(timezone.utc).isoformat() if pub else None
        except (TypeError, ValueError):
            published = None
        url = normalize_url((node.findtext("link") or "").strip())
        out.append(Item(url=url, title=(node.findtext("title") or url).strip(),
                        description=(node.findtext("description") or "").strip(),
                        published=published))
    return out


def render_rss(source: dict, items: list[Item], now: str) -> str:
    def rfc822(iso: str) -> str:
        return format_datetime(datetime.fromisoformat(iso))

    entries = []
    for i in items:
        entries.append(
            "    <item>\n"
            f"      <title>{escape(i.title)}</title>\n"
            f"      <link>{escape(i.url)}</link>\n"
            f"      <guid isPermaLink=\"true\">{escape(i.url)}</guid>\n"
            f"      <pubDate>{rfc822(i.sort_key())}</pubDate>\n"
            f"      <description>{escape(i.description)}</description>\n"
            "    </item>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "  <channel>\n"
        f"    <title>{escape(source['title'])}</title>\n"
        f"    <link>{escape(source['listing_url'])}</link>\n"
        f"    <description>Generated from {escape(source['listing_url'])}</description>\n"
        f"    <lastBuildDate>{rfc822(now)}</lastBuildDate>\n"
        + "\n".join(entries) + ("\n" if entries else "")
        + "  </channel>\n</rss>\n")


# ---------- network ----------

class Fetcher:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.last_request: dict[str, float] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def allowed(self, url: str) -> bool:
        host = urlsplit(url).netloc
        if host not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(f"https://{host}/robots.txt", timeout=20)
                rp.parse(r.text.splitlines() if r.ok else [])
            except requests.RequestException:
                rp.parse([])
            self.robots[host] = rp
        return self.robots[host].can_fetch(USER_AGENT, url)

    def get(self, url: str) -> str:
        if not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        host = urlsplit(url).netloc
        wait = REQUEST_GAP_SECONDS - (time.monotonic() - self.last_request.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):          # retry with exponential backoff
            try:
                r = self.session.get(url, timeout=30)
                self.last_request[host] = time.monotonic()
                r.raise_for_status()
                return r.text
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2 ** (attempt + 1))
        raise RuntimeError("unreachable")


def run_source(source: dict, fetcher: Fetcher, now: str) -> bool:
    sid = source["id"]
    state_path = ROOT / "state" / f"{sid}.json"
    feed_path = ROOT / "feeds" / f"{sid}.xml"
    state = State.load(state_path)

    if source.get("type") == "feed_category":
        return run_feed_category(source, fetcher, now, state, state_path, feed_path)

    try:
        listing = fetcher.get(source["listing_url"])
    except Exception as e:                # keep the old feed untouched
        print(f"::warning::{sid}: could not fetch listing page: {e}")
        return False

    links = extract_links(listing, source["listing_url"], source["link_pattern"])
    if not links:
        print(f"::warning::{sid}: no article links matched; the page may have been redesigned "
              f"or the request was blocked. Keeping the existing feed.")
        return False

    def fetch_item(url: str) -> Item | None:
        try:
            return parse_article(fetcher.get(url), url)
        except Exception as e:
            print(f"::warning::{sid}: could not fetch {url}: {e}")
            return None

    state, added = merge(state, links, fetch_item, now)
    state.save(state_path)
    feed_path.write_text(render_rss(source, state.items, now))
    print(f"{sid}: {len(links)} links on page, {len(added)} new, {len(state.items)} in feed")
    return True


def run_feed_category(source, fetcher, now, state, state_path, feed_path) -> bool:
    """Keep only the items of an existing feed that carry one of the wanted categories."""
    sid = source["id"]
    try:
        items = filter_feed(fetcher.get(source["feed_url"]), source["categories"])
    except Exception as e:
        print(f"::warning::{sid}: could not fetch or parse {source['feed_url']}: {e}")
        return False
    if not items:
        print(f"::warning::{sid}: no items in categories {source['categories']}; keeping the existing feed.")
        return False

    by_url = {i.url: i for i in state.items}
    added = [i for i in items if i.url not in by_url]
    for i in added:
        i.first_seen = now
        by_url[i.url] = i
    state.items = sorted(by_url.values(), key=Item.sort_key, reverse=True)[:FEED_SIZE]
    state.seen = sorted(set(state.seen) | set(by_url))
    state.save(state_path)
    feed_path.write_text(render_rss(source, state.items, now))
    print(f"{sid}: {len(items)} matching items in feed, {len(added)} new, {len(state.items)} in output")
    return True


def main() -> int:
    sources = json.loads((ROOT / "sources.json").read_text())
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    fetcher = Fetcher()
    results = [run_source(s, fetcher, now) for s in sources]
    return 0 if any(results) else 1


if __name__ == "__main__":
    sys.exit(main())
