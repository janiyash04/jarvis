"""Which web search engines work from this PC? Writes evals/results/search.md."""
import os, sys, time, urllib.parse
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
import requests, webtools
lines = []
q = "gemini live api"
for base, parse in webtools._SEARCH_ENGINES:
    t = time.time()
    try:
        r = requests.get(base + urllib.parse.quote(q), headers=webtools._UA, timeout=12)
        hits = parse(r.text)
        lines.append(f"{base} -> {r.status_code}, {len(r.text)} bytes, {len(hits)} hits, {time.time()-t:.1f}s; first={hits[:1]}")
        if not hits:
            name = urllib.parse.urlparse(base).netloc.replace(".", "_")
            open(f"evals/results/search_{name}.html", "w", encoding="utf-8").write(r.text[:200000])
    except Exception as e:
        lines.append(f"{base} -> ERROR {type(e).__name__}: {e}")
t = time.time()
try:
    lines.append(f"_search_urls -> {webtools._search_urls(q)} ({time.time()-t:.1f}s)")
except Exception as e:
    lines.append(f"_search_urls -> ERROR {e}")
import specialists
t = time.time()
try:
    r = specialists.research_brief("what is the Gemini Live API")
    lines.append(f"research_brief -> ok={r.get('ok')} by={r.get('by')} cited={r.get('cited')} ({time.time()-t:.1f}s): {str(r.get('brief', r.get('message')))[:200]}")
except Exception as e:
    lines.append(f"research_brief -> ERROR {e}")
open("evals/results/search.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n".join(lines))
