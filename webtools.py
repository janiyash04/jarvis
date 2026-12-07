"""
Web reading/research -- 2026-07-10 "combined Jarvis" pass.

Scoped deliberately: Jarvis can READ the web (fetch a page, strip it to
text, search for pages), not DRIVE it (no form-filling, no clicking, no
logins) -- reading is the 90% use case ("research this for me", "what does
that article say") with none of the account-safety risk of a browser agent
acting as the user.
"""

import re
import urllib.parse

import config
import dashboard_bridge

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis/1.0"}
_MAX_CHARS = 3500


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    html = html.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'").replace("&quot;", '"')
    return re.sub(r"\s+", " ", html).strip()


def read_webpage(url: str) -> str:
    """Fetches a webpage and returns its readable text so you can summarize
    or answer questions from it. Use this for research: reading an article,
    checking documentation, gathering facts from a specific site. This
    READS pages only -- it cannot click, log in, or fill forms.

    Args:
        url: Full URL of the page to read, e.g. "https://example.com/article".
    """
    try:
        from browser.runtime import get_browser_manager

        page = get_browser_manager().read(url)
    except Exception as e:
        return f"Couldn't fetch {url}: {e}"
    text = page.text
    if not text:
        return f"Fetched {page.final_url} but found no readable text (it may need JavaScript)."
    dashboard_bridge.show_text_stage("Web", "RESEARCH", f"{page.final_url}\n\n{text}")
    return text


def _parse_ddg_html(html: str):
    out = []
    for href, title in re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        m = re.search(r"uddg=([^&]+)", href)
        out.append((_strip_html(title), urllib.parse.unquote(m.group(1)) if m else href))
    return out


def _parse_ddg_lite(html: str):
    out = []
    for href, title in re.findall(r"<a[^>]+href=\"([^\"]+)\"[^>]*class=['\"]result-link['\"][^>]*>(.*?)</a>", html, re.S):
        m = re.search(r"uddg=([^&]+)", href)
        out.append((_strip_html(title), urllib.parse.unquote(m.group(1)) if m else href))
    return out


def _bing_real_url(href: str) -> str:
    import base64
    m = re.search(r"[?&]u=a1([^&]+)", href)
    if not m:
        return href
    raw = m.group(1)
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace")
    except Exception:
        return href


def _parse_bing(html: str):
    out = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', html, re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if m:
            out.append((_strip_html(m.group(2)), _bing_real_url(m.group(1).replace("&amp;", "&"))))
    return out


# Bing first: from this PC DuckDuckGo answers automated requests with a
# 202 challenge page (checked 2026-11-07, evals/SEARCH_CHECK); Bing returns
# real results in ~0.5 s. DuckDuckGo stays as the backup.
_SEARCH_ENGINES = (
    ("https://www.bing.com/search?q=", _parse_bing),
    ("https://html.duckduckgo.com/html/?q=", _parse_ddg_html),
    ("https://lite.duckduckgo.com/lite/?q=", _parse_ddg_lite),
)


def _search_urls(query: str, limit: int = 4):
    """Internal: returns [(title, url)]. 2026-11-07: DuckDuckGo started
    answering automated requests with a challenge page (zero results), so
    research found 'no sources'. Tries DuckDuckGo html, DuckDuckGo lite,
    then Bing, and returns the first engine that gives real results."""
    import requests
    last_error = None
    for base, parse in _SEARCH_ENGINES:
        try:
            resp = requests.get(base + urllib.parse.quote(query), headers=_UA, timeout=12)
            resp.raise_for_status()
            hits = [(t, u) for t, u in parse(resp.text) if u.startswith("http") and "duckduckgo.com/y.js" not in u]
        except Exception as exc:
            last_error = exc
            continue
        if hits:
            return hits[:limit]
    if last_error is not None:
        raise last_error
    return []


def research_topic(topic: str, focus: str = "") -> str:
    """Autonomously researches a topic end-to-end: searches the live web,
    reads several sources itself, and produces a synthesized brief with the
    sources listed. This is your deep-research capability -- use it whenever
    the user asks you to research/investigate/look into something, asks an
    open question needing current or factual depth ("could X actually
    work?", "what's the state of Y?"), or challenges you to prove or
    disprove something. It runs the whole loop itself; you get back a
    finished brief. The full brief appears on the dashboard, so keep your
    spoken reply to the key findings.

    Args:
        topic: What to research, e.g. "whether an arc reactor is physically
            possible" or "best local LLMs for 6GB GPUs in 2026".
        focus: Optional angle to prioritize, e.g. "focus on feasibility".
    """
    try:
        sources = _search_urls(topic, limit=4)
    except Exception as e:
        return f"I couldn't reach the search engine to start researching ({e})."
    if not sources:
        return "The web search came back empty -- try rephrasing the topic."

    import requests
    collected = []
    for title, url in sources:
        if len(collected) >= 3:
            break
        try:
            resp = requests.get(url, headers=_UA, timeout=12)
            resp.raise_for_status()
            text = _strip_html(resp.text)[:2500]
            if len(text) > 300:
                collected.append((title, url, text))
        except Exception:
            continue  # dead/blocked source -- just use the next one
    if not collected:
        return "I found sources but couldn't read any of them (blocked or empty pages). Try open_url so the user can look directly."

    excerpts = "\n\n".join(
        f"SOURCE {i+1}: {t}\nURL: {u}\n{x}" for i, (t, u, x) in enumerate(collected)
    )
    prompt = (
        f"You are a research analyst. Topic: {topic}. "
        + (f"Focus: {focus}. " if focus else "")
        + "Using ONLY the source excerpts below plus well-established knowledge, "
        "write a tight research brief: 1) Bottom line (2-3 sentences), "
        "2) Key findings as short paragraphs, 3) What's uncertain or disputed. "
        "Be concrete and quantitative where the sources allow. Note source "
        "numbers like [1] where a claim comes from one.\n\n" + excerpts
    )
    try:
        # 2026-11-07: the writing is done by a free specialist AI (NVIDIA /
        # OpenRouter / ...) so Gemini's quota stays for running Jarvis.
        import specialists
        brief, _who = specialists.ask("research", prompt, max_tokens=1800)
    except Exception as e:
        return f"I gathered {len(collected)} sources but the analysis step failed ({e})."
    if not brief:
        return "The analysis came back empty -- try narrowing the topic."

    source_list = "\n".join(f"[{i+1}] {t} -- {u}" for i, (t, u, _) in enumerate(collected))
    dashboard_bridge.show_text_stage("Research", topic.upper()[:40], f"{brief}\n\nSOURCES\n{source_list}")
    return brief + "\n\n(Full brief with sources is on the dashboard.)"


def search_web(query: str) -> str:
    """Searches the web and returns the top result titles and URLs. Use it
    to find current information or pages to then read with read_webpage.
    If it fails (search engines sometimes block automated queries), fall
    back to opening a search in the browser with open_url.

    Args:
        query: What to search for, e.g. "openWakeWord windows setup".
    """
    try:
        import requests
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        resp = requests.get(url, headers=_UA, timeout=15)
        resp.raise_for_status()
        # result links look like: <a class="result__a" href="...">Title</a>
        hits = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', resp.text)
        results = []
        for href, title in hits[:5]:
            # ddg wraps hrefs as /l/?uddg=<real-url>
            m = re.search(r"uddg=([^&]+)", href)
            real = urllib.parse.unquote(m.group(1)) if m else href
            results.append(f"- {_strip_html(title)}\n  {real}")
        if not results:
            return "The search returned no readable results -- try open_url with a normal browser search instead."
        listing = "\n".join(results)
        dashboard_bridge.show_text_stage("Search", "RESEARCH", f"{query}\n\n{listing}")
        return listing
    except Exception as e:
        return f"Web search failed ({e}) -- use open_url to open a browser search instead."
