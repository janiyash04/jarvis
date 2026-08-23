"""
Renders a real, live-fetched map into a local PNG so it can be shown as an
actual widget inside the Jarvis dashboard -- not a separate browser tab.

Uses:
- Nominatim (OpenStreetMap's keyless geocoder) to turn a place name into
  coordinates.
- the `staticmap` package to stitch real OpenStreetMap tiles into one
  image, rendered entirely locally (no API key, no JavaScript, no browser).
"""

import json
import os
import tempfile
import urllib.parse
import urllib.request

from staticmap import StaticMap, CircleMarker

_GEOCODE_URL = "https://nominatim.openstreetmap.org/search?{q}"
_TILE_URL = "https://a.tile.openstreetmap.org/{z}/{x}/{y}.png"


def geocode(location: str):
    """Returns (lat, lon, display_name) for a place name, or None if nothing
    matched. Nominatim asks that requests identify themselves with a real
    User-Agent (not a browser one), which is set below."""
    q = urllib.parse.urlencode({"q": location, "format": "json", "limit": 1})
    url = _GEOCODE_URL.format(q=q)
    req = urllib.request.Request(url, headers={"User-Agent": "JarvisPersonalAssistant/1.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data:
        return None
    hit = data[0]
    return float(hit["lat"]), float(hit["lon"]), hit.get("display_name", location)


def render_map(location: str, width: int = 1000, height: int = 620):
    """Geocodes `location` and renders a real OpenStreetMap image centered
    on it, saved to a temp PNG. Returns (image_path, display_name). Raises
    ValueError if the place couldn't be found, or the underlying network/
    rendering error otherwise -- callers should catch and report either."""
    geocoded = geocode(location)
    if not geocoded:
        raise ValueError(f"couldn't find a place called '{location}'")
    lat, lon, display_name = geocoded

    m = StaticMap(width, height, url_template=_TILE_URL)
    m.add_marker(CircleMarker((lon, lat), "#22D3EE", 16))
    image = m.render(zoom=12, center=(lon, lat))

    fd, path = tempfile.mkstemp(suffix=".png", prefix="jarvis_map_")
    os.close(fd)
    image.save(path)
    return path, display_name
