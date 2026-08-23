"""
Real news headlines -- keyless, free BBC RSS feeds (no API key, no signup,
confirmed reachable). 2026-07-10 addition, matching the "news + stock
ticker" dashboard skill from the reference clips.
"""

import xml.etree.ElementTree as ET
import urllib.request

import dashboard_bridge

# BBC's topic-specific feeds -- picks the closest match to what's asked for,
# falls back to the general front page for anything else/unspecified.
_FEEDS = {
    "": "http://feeds.bbci.co.uk/news/rss.xml",
    "world": "http://feeds.bbci.co.uk/news/world/rss.xml",
    "business": "http://feeds.bbci.co.uk/news/business/rss.xml",
    "technology": "http://feeds.bbci.co.uk/news/technology/rss.xml",
    "science": "http://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    "politics": "http://feeds.bbci.co.uk/news/politics/rss.xml",
    "sport": "http://feeds.bbci.co.uk/sport/rss.xml",
    "health": "http://feeds.bbci.co.uk/news/health/rss.xml",
    "entertainment": "http://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml",
}


def _pick_feed(topic: str) -> str:
    topic = topic.strip().lower()
    if topic in _FEEDS:
        return _FEEDS[topic]
    for key, url in _FEEDS.items():
        if key and key in topic:
            return url
    return _FEEDS[""]


def get_news(topic: str = "") -> str:
    """Gets current news headlines from BBC News, optionally filtered to a
    topic, and shows them as a widget on the dashboard.

    Args:
        topic: A general subject like "world", "business", "technology",
            "science", "politics", "sport", "health", or "entertainment".
            Leave blank for general top headlines.
    """
    url = _pick_feed(topic)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
        items = root.findall("./channel/item")[:6]
        headlines = [item.findtext("title", "").strip() for item in items if item.findtext("title")]
    except Exception as e:
        return f"Couldn't fetch the news right now: {e}"

    if not headlines:
        return "No headlines came back -- the feed might be temporarily empty."

    # 2026-07-11 feeds fix: besides the big info readout, also populate the
    # dashboard's persistent WORLD // NEWS list so it actually shows real
    # headlines (it used to sit on its placeholder until the user asked).
    meta = (topic.upper() if topic else "BBC NEWS") + " · LIVE"
    dashboard_bridge.push_news([{"title": h, "meta": meta} for h in headlines])

    summary = "\n\n".join(f"• {h}" for h in headlines)
    dashboard_bridge.show_text_stage(f"News{f': {topic}' if topic else ''}", "LIVE FEED", summary)
    return "Here are the top headlines: " + "; ".join(headlines[:4])
