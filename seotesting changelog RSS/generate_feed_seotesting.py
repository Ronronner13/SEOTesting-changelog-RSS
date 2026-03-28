"""
Scrapes https://app.seotesting.com/home/changelog and produces feed_seotesting.xml

The page uses <div class="changelog-entry"> blocks, each containing:
  - <h3> with a date (YYYY-MM-DD), optionally with a <span> badge
  - <p> / <ul> content blocks
"""

import re
import hashlib
import datetime
from html.parser import HTMLParser
from urllib.request import urlopen, Request
from xml.etree.ElementTree import Element, SubElement, tostring, indent

URL = "https://app.seotesting.com/home/changelog"
FEED_TITLE = "SEOTesting Changelog"
FEED_LINK = URL
FEED_DESCRIPTION = "Latest updates and changes from SEOTesting"


def fetch_html(url: str) -> str:
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Lightweight HTML-based parser — no external dependencies
# ---------------------------------------------------------------------------

class ChangelogParser(HTMLParser):
    """Extracts changelog entries from the raw HTML."""

    def __init__(self):
        super().__init__()
        self.entries: list[dict] = []
        self._in_changelog_content = False
        self._in_entry = False
        self._in_h3 = False
        self._depth = 0  # track div nesting inside an entry
        self._current_date = ""
        self._current_html_parts: list[str] = []
        # Tags we want to preserve inside content
        self._pass_tags = {"p", "strong", "b", "em", "i", "a", "ul", "ol", "li", "br", "img", "code"}

    # --- helpers ---
    def _flush_entry(self):
        if self._current_date and self._current_html_parts:
            raw = "".join(self._current_html_parts).strip()
            if raw:
                self.entries.append({"date_str": self._current_date, "html": raw})
        self._current_date = ""
        self._current_html_parts = []

    # --- handler overrides ---
    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        cls = attrs_dict.get("class", "")

        # Detect the changelog-content wrapper
        if tag == "div" and "changelog-content" in cls:
            self._in_changelog_content = True
            return

        if not self._in_changelog_content:
            return

        # Detect entry div
        if tag == "div" and "changelog-entry" in cls:
            self._flush_entry()
            self._in_entry = True
            self._depth = 1
            return

        if self._in_entry:
            if tag == "div":
                self._depth += 1

            if tag == "h3":
                self._in_h3 = True
                return

            # Everything after h3 inside the entry is content
            if not self._in_h3 and tag in self._pass_tags:
                attr_str = ""
                if tag == "a":
                    href = attrs_dict.get("href", "")
                    if href:
                        attr_str = f' href="{href}"'
                elif tag == "img":
                    src = attrs_dict.get("src", "")
                    alt = attrs_dict.get("alt", "")
                    attr_str = f' src="{src}" alt="{alt}"'
                if tag in ("br", "img"):
                    self._current_html_parts.append(f"<{tag}{attr_str}/>")
                else:
                    self._current_html_parts.append(f"<{tag}{attr_str}>")

    def handle_endtag(self, tag):
        if not self._in_changelog_content:
            return

        if self._in_entry:
            if tag == "h3" and self._in_h3:
                self._in_h3 = False
                return

            if tag == "div":
                self._depth -= 1
                if self._depth <= 0:
                    self._flush_entry()
                    self._in_entry = False
                return

            if not self._in_h3 and tag in self._pass_tags and tag not in ("br", "img"):
                self._current_html_parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self._in_changelog_content:
            return

        if self._in_entry and self._in_h3:
            m = re.search(r"\d{4}-\d{2}-\d{2}", data)
            if m:
                self._current_date = m.group(0)
            return

        if self._in_entry and not self._in_h3:
            self._current_html_parts.append(data)


def parse_entries(raw_html: str) -> list[dict]:
    parser = ChangelogParser()
    parser.feed(raw_html)
    parser._flush_entry()  # flush last entry

    results = []
    for e in parser.entries:
        try:
            dt = datetime.datetime.strptime(e["date_str"], "%Y-%m-%d")
        except ValueError:
            continue

        # Derive title from first <strong>/<b> text, or first sentence
        title = None
        strong_match = re.search(r"<(?:strong|b)>(.+?)</(?:strong|b)>", e["html"])
        if strong_match:
            title = strong_match.group(1).strip(" —\u2014-\u2013")
        if not title:
            text_only = re.sub(r"<[^>]+>", "", e["html"])
            first_line = text_only.strip().split("\n")[0].strip()
            title = (first_line[:120] + "\u2026") if len(first_line) > 120 else first_line
        if not title:
            title = f"Update {e['date_str']}"

        # Stable GUID from date + content hash
        guid_hash = hashlib.md5((e["date_str"] + e["html"][:200]).encode()).hexdigest()[:10]

        results.append({
            "title": title,
            "date": dt,
            "description": e["html"],
            "link": FEED_LINK,
            "guid": f"seotesting-changelog-{e['date_str']}-{guid_hash}",
        })

    return results


def build_rss(entries: list[dict]) -> bytes:
    rss = Element("rss", version="2.0")
    rss.set("xmlns:atom", "http://www.w3.org/2005/Atom")
    channel = SubElement(rss, "channel")

    SubElement(channel, "title").text = FEED_TITLE
    SubElement(channel, "link").text = FEED_LINK
    SubElement(channel, "description").text = FEED_DESCRIPTION
    SubElement(channel, "language").text = "en-us"
    SubElement(channel, "lastBuildDate").text = _rfc822(datetime.datetime.now(datetime.timezone.utc))

    for entry in entries:
        item = SubElement(channel, "item")
        SubElement(item, "title").text = entry["title"]
        SubElement(item, "link").text = entry["link"]
        SubElement(item, "description").text = entry["description"]
        SubElement(item, "pubDate").text = _rfc822(entry["date"])
        guid_el = SubElement(item, "guid", isPermaLink="false")
        guid_el.text = entry["guid"]

    indent(rss, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + tostring(rss, encoding="unicode").encode("utf-8")


def _rfc822(dt: datetime.datetime) -> str:
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return (
        f"{days[dt.weekday()]}, {dt.day:02d} {months[dt.month - 1]} "
        f"{dt.year} {dt.hour:02d}:{dt.minute:02d}:{dt.second:02d} +0000"
    )


def main():
    print(f"Fetching {URL} ...")
    raw = fetch_html(URL)
    print(f"Fetched {len(raw)} bytes")

    entries = parse_entries(raw)
    print(f"Parsed {len(entries)} changelog entries")

    if not entries:
        print("ERROR: No entries found — page structure may have changed.")
        return

    xml_bytes = build_rss(entries)

    out_path = "feed_seotesting.xml"
    with open(out_path, "wb") as f:
        f.write(xml_bytes)

    print(f"Wrote {out_path} ({len(xml_bytes)} bytes, {len(entries)} items)")


if __name__ == "__main__":
    main()
