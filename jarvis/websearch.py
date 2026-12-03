"""Looking things up on the internet without any API key or cloud model.

Only the retrieval goes online; the answer is written by the local model from what comes back.
Sources, tried in this order and in parallel where it helps:
  weather       Open-Meteo (free, no key): current conditions and today's forecast for a place
  news          Google News RSS: the latest headlines on the topic
  who/what is   Wikipedia's page summary
  everything    DuckDuckGo and Bing result snippets; results that share no word with the
                question are dropped (search engines sometimes answer bots with unrelated pages)
The top result page is also read for a few hundred words when the snippets are thin.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
import json
import logging
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field

log = logging.getLogger("jarvis.websearch")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
TIMEOUT = 6.0
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="web")

_STOP = {"the", "a", "an", "of", "in", "on", "for", "to", "is", "are", "was", "what", "whats", "who", "how", "and",
         "me", "tell", "about", "search", "internet", "web", "online", "google", "find", "look", "up", "latest",
         "today", "todays", "now", "current", "please", "jarvis", "can", "you", "i", "my", "it", "at", "with"}
_WEATHER = re.compile(r"\b(?:weather|temperature|rain(?:ing)?|forecast|humid(?:ity)?|hot|cold|sunny|monsoon)\b", re.I)
_NEWS = re.compile(r"\b(?:news|headlines?|latest on|happening|update[sd]? on)\b", re.I)
_WHO = re.compile(r"^(?:who|what) (?:is|was|are|were) (?:an? |the )?(.{2,60}?)\??$", re.I)
_PLACE = re.compile(r"\b(?:in|at|for|of)\s+([A-Za-z][A-Za-z .'-]{1,40}?)(?:\s+(?:today|tomorrow|now|right now|this week|"
                    r"tonight|currently))?\s*\??$", re.I)


@dataclass
class Result:
    title: str
    url: str
    snippet: str


@dataclass
class Findings:
    query: str
    results: list[Result] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)     # direct answers (weather now, a summary)
    source: str = ""

    @property
    def empty(self) -> bool:
        return not self.results and not self.facts

    def as_context(self, limit: int = 6000) -> str:
        """What the model reads to answer."""
        parts = [f"Fact: {f}" for f in self.facts]
        for n, r in enumerate(self.results[:6], 1):
            parts.append(f"[{n}] {r.title}\n{r.snippet}\n({_site(r.url)})")
        return "\n\n".join(parts)[:limit]

    def links(self, n: int = 3) -> list[tuple[str, str]]:
        return [(r.title, r.url) for r in self.results[:n] if r.url]


def _site(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _get(url: str, timeout: float = TIMEOUT, data: bytes | None = None) -> str:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(1_500_000).decode(r.headers.get_content_charset() or "utf-8", "replace")


def _text(fragment: str) -> str:
    fragment = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def keywords(query: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in _STOP and len(w) > 1}


def relevant(results: list[Result], query: str) -> list[Result]:
    """Drop results that share no meaningful word with the question."""
    keys = keywords(query)
    if not keys:
        return results
    return [r for r in results if keys & set(re.findall(r"[a-z0-9]+", (r.title + " " + r.snippet).lower()))]


# ---------------------------------------------------------------------------------- parsers
def parse_duckduckgo(page: str) -> list[Result]:
    out = []
    for block in re.findall(r'<div class="result results_links.*?(?=<div class="result results_links|</body>)', page, re.S):
        link = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        url = html.unescape(link.group(1))
        if "uddg=" in url:
            url = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("uddg", [url])[0])
        if "duckduckgo.com/y.js" in url:                 # an advert
            continue
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', block, re.S)
        out.append(Result(_text(link.group(2)), url, _text(snip.group(1)) if snip else ""))
    return out


def _bing_url(href: str) -> str:
    href = html.unescape(href)
    if "bing.com/ck/a" in href:
        u = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
        if u.startswith("a1"):
            try:
                return base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", "replace")
            except Exception:
                return href
    return href


def parse_bing(page: str) -> list[Result]:
    out = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', page, re.S):
        link = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        snip = re.search(r'<p[^>]*>(.*?)</p>', block, re.S) or re.search(r'class="b_caption"[^>]*>(.*?)</div>', block, re.S)
        text = _text(snip.group(1)) if snip else ""
        text = re.sub(r"^\w{3} \d{1,2}, \d{4}\s*·\s*", "", text).replace("Read more", "").strip()
        out.append(Result(_text(link.group(2)), _bing_url(link.group(1)), text))
    return out


def parse_news_rss(xml_text: str) -> list[Result]:
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        when = (item.findtext("pubDate") or "").strip()
        source = (item.findtext("source") or "").strip()
        out.append(Result(title, (item.findtext("link") or "").strip(),
                          f"{source}, {when[:16]}" if source or when else ""))
    return out


# ---------------------------------------------------------------------------------- sources
def duckduckgo(query: str) -> list[Result]:
    page = _get("https://html.duckduckgo.com/html/", data=urllib.parse.urlencode({"q": query, "kl": "in-en"}).encode())
    return parse_duckduckgo(page)


def bing(query: str) -> list[Result]:
    page = _get("https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "setlang": "en", "cc": "IN"}))
    return parse_bing(page)


def news(query: str) -> list[Result]:
    topic = re.sub(_NEWS, " ", query).strip() or query
    xml_text = _get("https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": topic, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}))
    return parse_news_rss(xml_text)[:8]


def wikipedia(subject: str) -> str:
    found = json.loads(_get("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": subject, "format": "json", "srlimit": 1})))
    hits = found.get("query", {}).get("search", [])
    if not hits:
        return ""
    title = hits[0]["title"]
    data = json.loads(_get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title)))
    extract = data.get("extract", "")
    return f"{title} (Wikipedia): {extract}" if extract else ""


_CODES = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
          51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
          71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers",
          82: "violent rain showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def weather_place(query: str, home: str = "") -> str:
    q = query.strip()
    m = _PLACE.search(q)
    place = m.group(1).strip() if m else ""
    if not place or _WEATHER.search(place):         # "Mumbai weather", "what's the Delhi temperature"
        before = re.search(r"^(.*?)\b(?:weather|temperature|forecast)\b", q, re.I)
        words = [w for w in re.findall(r"[A-Za-z'.-]+", before.group(1) if before else "")
                 if re.sub(r"'s$", "", w.lower()) not in _STOP | {"whats", "what's", "today's", "s", "hows", "how's",
                                                          "check", "get", "give", "current", "weather"}]
        place = " ".join(words) if words else ""
    place = re.sub(r"\b(?:the|weather|today|now|tomorrow|temperature|forecast)\b", " ", place, flags=re.I)
    place = " ".join(place.split())
    return place or home


def weather(place: str) -> str:
    geo = json.loads(_get("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": place, "count": 1, "language": "en"})))
    spot = (geo.get("results") or [None])[0]
    if not spot:
        return ""
    data = json.loads(_get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": spot["latitude"], "longitude": spot["longitude"], "timezone": "auto", "forecast_days": 2,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"})))
    now, day = data.get("current", {}), data.get("daily", {})
    where = ", ".join(x for x in (spot.get("name"), spot.get("admin1"), spot.get("country")) if x)
    line = (f"Weather in {where} now: {now.get('temperature_2m')}°C (feels like {now.get('apparent_temperature')}°C), "
            f"{_CODES.get(now.get('weather_code'), 'conditions unknown')}, humidity {now.get('relative_humidity_2m')}%, "
            f"wind {now.get('wind_speed_10m')} km/h.")
    if day.get("temperature_2m_max"):
        line += (f" Today: high {day['temperature_2m_max'][0]}°C, low {day['temperature_2m_min'][0]}°C, "
                 f"{day['precipitation_probability_max'][0]}% chance of rain.")
        if len(day["temperature_2m_max"]) > 1:
            line += (f" Tomorrow: high {day['temperature_2m_max'][1]}°C, low {day['temperature_2m_min'][1]}°C, "
                     f"{_CODES.get(day['weather_code'][1], '')}.")
    return line


def page_text(url: str, limit: int = 2500) -> str:
    page = _get(url, timeout=4.0)
    body = re.search(r"<(?:article|main)[^>]*>(.*?)</(?:article|main)>", page, re.S | re.I)
    paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", body.group(1) if body else page, re.S | re.I)
    text = " ".join(t for t in (_text(p) for p in paragraphs) if len(t) > 60)
    return text[:limit]


# ---------------------------------------------------------------------------------- search
def search(query: str, home: str = "Pune") -> Findings:
    """Everything worth knowing about `query`, gathered from several places at once (about 1-3 s)."""
    query = " ".join(query.split())[:200]
    found = Findings(query)
    jobs = {}
    if _WEATHER.search(query):
        jobs["weather"] = _pool.submit(weather, weather_place(query, home))
    if _NEWS.search(query):
        jobs["news"] = _pool.submit(news, query)
    who = _WHO.match(query.strip())
    if who:
        jobs["wiki"] = _pool.submit(wikipedia, who.group(1))
    jobs["ddg"] = _pool.submit(duckduckgo, query)
    jobs["bing"] = _pool.submit(bing, query)
    wait(jobs.values(), timeout=TIMEOUT + 1)

    def take(name):
        job = jobs.get(name)
        if job is None or not job.done():
            return None
        try:
            return job.result()
        except Exception as e:
            log.info("web source %s failed: %s", name, e)
            return None

    if (w := take("weather")):
        found.facts.append(w)
        found.source = "Open-Meteo"
    if (wiki := take("wiki")):
        found.facts.append(wiki)
    seen = set()
    for name in ("news", "ddg", "bing"):
        for r in relevant(take(name) or [], query):
            key = r.url.split("#")[0].rstrip("/")
            if key and key not in seen:
                seen.add(key)
                found.results.append(r)
        if found.results and not found.source:
            found.source = {"news": "Google News", "ddg": "DuckDuckGo", "bing": "Bing"}[name]
    snippets = sum(len(r.snippet) for r in found.results[:5])
    if found.results and not found.facts and snippets < 500:
        try:                                       # thin snippets: read the top page itself
            text = page_text(found.results[0].url)
            if text:
                found.facts.append(f"From {_site(found.results[0].url)}: {text}")
        except Exception as e:
            log.info("could not read %s: %s", found.results[0].url, e)
    log.info("web search %r: %d results, %d facts (%s)", query, len(found.results), len(found.facts),
             found.source or "nothing")
    return found


def today() -> str:
    return dt.datetime.now().strftime("%A %d %B %Y, %H:%M")
