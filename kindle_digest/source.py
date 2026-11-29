from datetime import date
import hashlib
import json
import re
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from urllib.request import Request, urlopen


def canonical_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("Article links must be HTTP(S) URLs without credentials")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("ref", "fbclid", "gclid")]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/") or "/", urlencode(sorted(query)), ""))


def get_json(url):
    with urlopen(Request(url, headers={"User-Agent": "Private-TLDR-Kindle-Digest/1.0"}), timeout=45) as response:
        payload = response.read(8_000_001)
    if len(payload) > 8_000_000:
        raise ValueError("Newsletter response exceeds 8 MB")
    return json.loads(payload)


def fetch_editions(config):
    base = config.base_url.rstrip("/")
    if get_json(base + "/health").get("status") != "ok":
        raise ValueError("TLDR service failed its health check")
    # Require all configured feeds: never silently send a partial digest.
    return {name: get_json(base + "/articles?" + urlencode({"newsletter": name}))
            for name in config.newsletters}


def normalize(editions, config, today):
    if set(editions) != set(config.newsletters):
        raise ValueError("Input must include every configured newsletter")
    articles, dates = [], {}
    for name in config.newsletters:
        edition = editions[name]
        edition_date = date.fromisoformat(edition["metadata"]["date"])
        age = (today - edition_date).days
        if age < 0 or age > config.max_age_days:
            raise ValueError(f"{name} edition {edition_date} is future-dated or too old")
        dates[name] = edition_date.isoformat()
        items = []
        for category in edition["data"]["categories"].values():
            for raw in category.get("articles", []):
                if isinstance(raw, list) and len(raw) == 5:
                    link, title, summary, section, _ = raw
                elif isinstance(raw, dict):
                    link, title, summary = raw["link"], raw["title"], raw["text"]
                    section = raw.get("parent_section_title")
                else:
                    raise ValueError("Unexpected article structure")
                if not all(isinstance(x, str) and x.strip() for x in (link, title, summary)):
                    raise ValueError("Article is missing a title, link, or summary")
                section = section or category.get("title") or ""
                if not isinstance(section, str):
                    raise ValueError("Article section must be text")
                sponsored = bool(re.search(r"\b(sponsored|sponsor|advertisement)\b|\(ad\)", title + " " + section, re.I))
                items.append({"id": f"{name}:{edition_date}:{len(items) + 1}", "newsletter": name,
                              "date": str(edition_date), "title": title.strip(), "summary": summary.strip(),
                              "link": link, "canonical_url": canonical_url(link), "section": section,
                              "sponsored": sponsored})
        if len(items) != edition["metadata"]["total_articles"]:
            raise ValueError(f"{name}: flattened count does not match metadata.total_articles")
        if not items:
            raise ValueError(f"{name}: newsletter has no articles")
        articles.extend(items)
    # Edition dates drive idempotency even if tracking links or summaries change.
    issue_id = hashlib.sha256(json.dumps(dates, sort_keys=True).encode()).hexdigest()[:20]
    return {"issue_id": issue_id, "dates": dates, "reviewed_count": len(articles), "articles": articles}
