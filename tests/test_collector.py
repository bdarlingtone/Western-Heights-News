"""Feed collection against a local mock publisher (no outbound network)."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.database import SessionLocal
from app.models import Article, Source
from app.services.collector import source_health, store_entries, test_source as probe_source

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Mock Tech Wire</title>
  <link>https://mockwire.test/</link>
  <description>Test feed</description>
  <item>
    <title>Kenya's Safaricom expands 5G coverage to 30 new towns</title>
    <link>https://mockwire.test/kenya-5g-expansion</link>
    <description><![CDATA[<p>Safaricom said the rollout will reach 30 additional towns, improving mobile broadband access for businesses.</p>]]></description>
    <pubDate>Fri, 27 Nov 2026 18:00:00 +0200</pubDate>
    <author>Test Reporter</author>
  </item>
  <item>
    <title>Ransomware group claims breach of payment processor</title>
    <link>https://mockwire.test/ransomware-payment-processor?utm_source=rss</link>
    <description>A ransomware crew claims it stole customer data from a payment processor.</description>
    <pubDate>Fri, 27 Nov 2026 20:30:00 +0200</pubDate>
  </item>
  <item>
    <title>Kenya's Safaricom expands 5G coverage to 30 new towns</title>
    <link>https://mockwire.test/kenya-5g-expansion?utm_medium=syndication</link>
    <description>Duplicate syndicated copy of the same story.</description>
    <pubDate>Fri, 27 Nov 2026 18:05:00 +0200</pubDate>
  </item>
</channel></rss>
"""


class FeedHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/feed"):
            payload = RSS.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        elif self.path.startswith("/broken"):
            payload = b"not a feed at all"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        else:
            payload = b"missing"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture()
def feed_server():
    server = HTTPServer(("127.0.0.1", 0), FeedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_probe_validates_a_feed(feed_server):
    import asyncio

    good = asyncio.run(probe_source(f"{feed_server}/feed"))
    assert good["ok"] is True
    assert good["entries"] == 3
    assert "Safaricom" in good["sample"][0]["title"]

    broken = asyncio.run(probe_source(f"{feed_server}/broken"))
    assert broken["ok"] is False

    missing = asyncio.run(probe_source(f"{feed_server}/nope"))
    assert missing["ok"] is False and "404" in missing["error"]


def test_collection_stores_dedupes_and_scores(feed_server):
    import asyncio

    from app.services.collector import fetch_feed

    with SessionLocal() as db:
        source = Source(
            name="Mock Tech Wire (test)",
            feed_url=f"{feed_server}/feed",
            website_url="https://mockwire.test/",
            category="networking",
            region="Africa",
            credibility=80,
            enabled=True,
        )
        db.add(source)
        db.commit()
        ok, error, entries = asyncio.run(fetch_feed(source))
        assert ok and error == ""
        assert len(entries) == 3
        stats = store_entries(db, source, entries)
        assert stats["new"] == 2  # third item is a canonical duplicate
        assert stats["duplicates"] == 1
        articles = db.query(Article).filter(Article.source_id == source.id).all()
        assert len(articles) == 2

        safaricom = next(a for a in articles if "Safaricom" in a.title)
        assert safaricom.category in {"networking", "africa"}
        assert safaricom.score > 0
        assert safaricom.priority in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
        assert safaricom.published_at.tzinfo is not None
        assert safaricom.enrichment_status == "pending"
        assert safaricom.score_breakdown["formula"]

        ransomware = next(a for a in articles if "Ransomware" in a.title)
        assert ransomware.category == "cybersecurity"

        # Re-running collection must not create duplicates.
        stats_again = store_entries(db, source, entries)
        assert stats_again["new"] == 0
        assert db.query(Article).filter(Article.source_id == source.id).count() == 2

        # cleanup
        db.query(Article).filter(Article.source_id == source.id).delete()
        db.delete(source)
        db.commit()


def test_source_health_states(feed_server):
    from datetime import timedelta

    from app.utils import utcnow

    with SessionLocal() as db:
        source = Source(name="Health probe", feed_url="https://health.test/feed", enabled=True)
        db.add(source)
        db.commit()
        assert source_health(source) == "unknown"
        source.last_success_at = utcnow()
        assert source_health(source) == "healthy"
        source.consecutive_failures = 2
        assert source_health(source) == "degraded"
        source.consecutive_failures = 6
        assert source_health(source) == "down"
        source.consecutive_failures = 0
        source.last_success_at = utcnow() - timedelta(hours=72)
        assert source_health(source) == "stale"
        source.enabled = False
        assert source_health(source) == "disabled"
        db.delete(source)
        db.commit()
