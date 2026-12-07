import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

import category_feeds as cf  # noqa: E402

SOURCES = {s["id"]: s for s in json.loads((ROOT / "sources.json").read_text())}
NOW = "2026-12-07T06:00:00+00:00"

DISCORD_LISTING = """
<html><body>
<nav><a href="/blog">Blog</a><a href="/category/engineering">Engineering</a>
     <a href="https://discord.com/nitro">Nitro</a></nav>
<main>
  <a href="/blog/discord-linux-a-year-of-upgrades">Discord on Linux</a>
  <a href="/blog/discord-linux-a-year-of-upgrades?utm_source=x">Discord on Linux (dup)</a>
  <a href="https://discord.com/blog/modernizing-the-video-playback-experience-at-discord/">Video</a>
  <a href="/blog/cost-attribution-in-discords-api#top">Cost attribution</a>
</main>
<footer><a href="https://twitter.com/discord">Twitter</a></footer>
</body></html>"""

STRIPE_LISTING = """
<a href="https://stripe.dev/blog">Blog</a>
<a href="/blog/topic/payments">Payments</a>
<a href="/blog/transcending-borders-stripes-global-money-management-platform">Transcending Borders</a>
<a href="/blog/transcending-borders-stripes-global-money-management-platform">Read</a>
<a href="/blog/how-stripes-document-databases-supported-99.999-uptime-with-zero-downtime-data-migrations">DocDB</a>
<a href="/blog/page/2">Next page</a>
<a href="https://stripe.dev/art/index.html?config=%7B%7D">art</a>"""

OPENAI_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>OpenAI News</title>
<item><title>Inside the Codex sandbox</title>
  <link>https://openai.com/index/inside-the-codex-sandbox</link>
  <pubDate>Wed, 18 Nov 2026 08:00:00 GMT</pubDate>
  <category><![CDATA[Engineering]]></category><description>Sandbox.</description></item>
<item><title>Introducing GPT-6.2</title>
  <link>https://openai.com/index/introducing-gpt-6-2-astra-sol</link>
  <pubDate>Thu, 19 Nov 2026 08:00:00 GMT</pubDate>
  <category><![CDATA[Product]]></category></item>
<item><title>Sierra completes 3 months of work in 2 days</title>
  <link>https://openai.com/index/sierra</link>
  <pubDate>Fri, 04 Dec 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""

ARTICLE = """
<html><head><title>Fallback title</title>
<meta property="og:title" content="Inside the Codex sandbox">
<meta property="og:description" content="How we isolate code execution.">
<meta property="article:published_time" content="2026-11-18T17:00:00Z">
</head><body>...</body></html>"""


def test_discord_links_skip_nav_and_dedupe():
    s = SOURCES["discord-engineering"]
    assert cf.extract_links(DISCORD_LISTING, s["listing_url"], s["link_pattern"]) == [
        "https://discord.com/blog/discord-linux-a-year-of-upgrades",
        "https://discord.com/blog/modernizing-the-video-playback-experience-at-discord",
        "https://discord.com/blog/cost-attribution-in-discords-api",
    ]


def test_stripe_links_keep_dotted_slugs_skip_nav():
    s = SOURCES["stripe-dev-engineering"]
    assert cf.extract_links(STRIPE_LISTING, s["listing_url"], s["link_pattern"]) == [
        "https://stripe.dev/blog/transcending-borders-stripes-global-money-management-platform",
        "https://stripe.dev/blog/how-stripes-document-databases-supported-99.999-uptime-with-zero-downtime-data-migrations",
    ]


def test_openai_feed_keeps_only_engineering():
    items = cf.filter_feed(OPENAI_FEED, SOURCES["openai-engineering"]["categories"])
    assert [i.url for i in items] == ["https://openai.com/index/inside-the-codex-sandbox"]
    assert items[0].published == "2026-11-18T08:00:00+00:00"


def test_openai_feed_run_writes_feed(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "ROOT", tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "feeds").mkdir()

    class Feed:
        def get(self, url):
            return OPENAI_FEED

    assert cf.run_source(SOURCES["openai-engineering"], Feed(), NOW) is True
    root = ET.fromstring((tmp_path / "feeds" / "openai-engineering.xml").read_text())
    assert [i.findtext("title") for i in root.iter("item")] == ["Inside the Codex sandbox"]


def test_parse_article_meta():
    item = cf.parse_article(ARTICLE, "https://openai.com/index/inside-the-codex-sandbox")
    assert item.title == "Inside the Codex sandbox"
    assert item.description == "How we isolate code execution."
    assert item.published == "2026-11-18T17:00:00+00:00"


def test_parse_article_fallbacks():
    item = cf.parse_article("<html><head><title> T </title></head>"
                            "<body><time datetime='2026-10-01'>Oct 1</time></body></html>", "u")
    assert item.title == "T" and item.published == "2026-10-01T00:00:00+00:00"


def _fake_fetch(url):
    return cf.Item(url=url, title=url.rsplit("/", 1)[-1])


def test_first_run_caps_feed_but_remembers_everything():
    links = [f"https://x.test/blog/p{i}" for i in range(15)]
    state, added = cf.merge(cf.State(), links, _fake_fetch, NOW)
    assert len(added) == cf.FIRST_RUN_LIMIT
    assert len(state.items) == cf.FIRST_RUN_LIMIT
    assert len(state.seen) == 15            # the 5 older posts won't show up later as "new"


def test_second_run_only_adds_new_posts():
    links = [f"https://x.test/blog/p{i}" for i in range(3)]
    state, _ = cf.merge(cf.State(), links, _fake_fetch, NOW)
    state, added = cf.merge(state, ["https://x.test/blog/new"] + links, _fake_fetch, NOW)
    assert added == ["https://x.test/blog/new"]


def test_failed_article_fetch_is_retried_next_run():
    state, added = cf.merge(cf.State(), ["https://x.test/blog/a"], lambda u: None, NOW)
    assert added == [] and state.seen == []


def test_rss_is_valid_and_escaped(tmp_path):
    items = [cf.Item(url="https://x.test/a?b=1&c=2", title="A & B <C>",
                     description="d", published="2026-11-18T17:00:00+00:00", first_seen=NOW)]
    xml = cf.render_rss(SOURCES["openai-engineering"], items, NOW)
    root = ET.fromstring(xml)
    item = root.find("channel/item")
    assert item.findtext("title") == "A & B <C>"
    assert item.findtext("pubDate") == "Wed, 18 Nov 2026 17:00:00 +0000"


def test_blocked_or_redesigned_page_keeps_old_feed(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "ROOT", tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "feeds").mkdir()
    old = cf.State(seen=["https://discord.com/blog/old"],
                   items=[cf.Item(url="https://discord.com/blog/old", title="Old", first_seen=NOW)])
    old.save(tmp_path / "state" / "discord-engineering.json")
    (tmp_path / "feeds" / "discord-engineering.xml").write_text("OLD FEED")

    class NoLinks:
        def get(self, url):
            return "<html><body>Access denied</body></html>"

    assert cf.run_source(SOURCES["discord-engineering"], NoLinks(), NOW) is False
    assert (tmp_path / "feeds" / "discord-engineering.xml").read_text() == "OLD FEED"
    assert cf.State.load(tmp_path / "state" / "discord-engineering.json").seen == old.seen
