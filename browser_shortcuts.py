"""Browser shortcuts (2026-11-07): open a site straight to what you want.

"Search YouTube for lofi beats", "find a 1TB SSD on Amazon", "look up
pandas merge on Google" -> one URL, opened in a new browser tab through the
normal url.open path (no clicking around, no screen control).
"""
from __future__ import annotations

import re
import urllib.parse

SITES = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "google maps": "https://www.google.com/maps/search/{q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}",
    "news": "https://news.google.com/search?q={q}",
    "spotify": "https://open.spotify.com/search/{q}",
    "netflix": "https://www.netflix.com/search?q={q}",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
    "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "twitter": "https://x.com/search?q={q}",
    "x": "https://x.com/search?q={q}",
    "linkedin": "https://www.linkedin.com/search/results/all/?keywords={q}",
    "chatgpt": "https://chatgpt.com/?q={q}",
    "perplexity": "https://www.perplexity.ai/search?q={q}",
    "translate": "https://translate.google.com/?sl=auto&tl=en&text={q}",
    "gmail": "https://mail.google.com/mail/u/0/#search/{q}",
    "drive": "https://drive.google.com/drive/search?q={q}",
    "scholar": "https://scholar.google.com/scholar?q={q}",
}


def build_url(site: str, query: str) -> str | None:
    key = re.sub(r"\s+", " ", (site or "").lower().replace(".com", "")).strip()
    template = SITES.get(key)
    if template is None:
        return None
    return template.format(q=urllib.parse.quote_plus((query or "").strip()))


def search_site(site: str, query: str) -> dict:
    """Open a website straight to search results for something, in a new tab --
    e.g. YouTube, Amazon, Google, GitHub, Reddit, Wikipedia, Maps, Spotify, Scholar.
    Faster and more reliable than clicking around in the browser.

    Args:
        site: The site, e.g. "youtube", "amazon", "google".
        query: What to search for.
    """
    url = build_url(site, query)
    if url is None:
        return {"status": "failed", "verified": False,
                "message": f"I don't have a shortcut for '{site}'. Known: {', '.join(sorted(set(SITES)))}."}
    if not (query or "").strip():
        return {"status": "needs_user", "verified": False, "message": f"What should I search {site} for?"}
    from tools.priority import open_url
    result = open_url(url)
    result = dict(result) if isinstance(result, dict) else {"status": "ok", "message": str(result)}
    result.setdefault("message", f"Opened {site} results for {query}.")
    result["url"] = url
    return result
