#!/usr/bin/env python3
"""Validate a built sitemap without fetching production URLs."""
import argparse
from datetime import datetime, timezone
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

from check_site_metadata import Metadata as ArticleMetadata


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = []
        self.noindex = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical.append(attrs.get("href"))
        if tag == "meta" and attrs.get("name", "").lower() == "robots":
            self.noindex |= "noindex" in attrs.get("content", "").lower()


def check_posts(root, main_entries, staging, fixtures, errors):
    """Check article coverage against rendered metadata and the existing sitemap."""
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    xml = ET.parse(root / "sitemap-posts.xml").getroot()
    if xml.tag != "{" + ns["s"] + "}urlset":
        errors.append("Incorrect article sitemap root")
    if staging:
        if len(xml) or (xml.text or "").strip():
            errors.append("Staging article sitemap must be empty")
        return 0

    host = "https://gojimmypi.github.io"
    expected = {}
    now = datetime.now(timezone.utc)
    for loc, lastmod in main_entries.items():
        path = unquote(urlsplit(loc).path)
        target = root / path.lstrip("/")
        if path.endswith("/"):
            target /= "index.html"
        if not target.is_file() or target.suffix != ".html":
            continue
        meta = ArticleMetadata()
        meta.feed(target.read_text(encoding="utf-8", errors="replace"))
        if meta.redirect or meta.noindex or meta.canonical != [loc]:
            continue
        # Standalone documentation pages can also have Article JSON-LD.
        # The rendered GitHub source links identify actual Jekyll posts.
        source_prefix = "https://github.com/gojimmypi/gojimmypi.github.io/tree/master/"
        if not any(link.startswith(source_prefix) and "_posts" in
                   unquote(link[len(source_prefix):]).split("/") for link in meta.source):
            continue
        for raw in meta.jsonld:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("@type") not in ("BlogPosting", "Article", "TechArticle"):
                continue
            if not data.get("datePublished"):
                continue
            published = datetime.fromisoformat(data["datePublished"].replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if published > now:
                continue
            expected[loc] = data.get("dateModified") or data["datePublished"]
            break

    seen = set()
    for entry in xml:
        loc = entry.findtext("s:loc", namespaces=ns) or ""
        lastmod = entry.findtext("s:lastmod", namespaces=ns) or ""
        if entry.tag != "{" + ns["s"] + "}url" or len(entry) != 2:
            errors.append("Invalid article sitemap entry: " + loc)
        url = urlsplit(loc)
        if url.scheme != "https" or url.netloc != urlsplit(host).netloc or url.query or url.fragment:
            errors.append("Invalid article sitemap origin: " + loc)
        if loc in seen:
            errors.append("Duplicate article URL: " + loc)
        seen.add(loc)
        if loc not in expected:
            errors.append("Noncanonical, nonindexable or nonarticle URL: " + loc)
        if lastmod != main_entries.get(loc):
            errors.append("Article lastmod differs from main sitemap: " + loc)
        try:
            date = datetime.fromisoformat(lastmod.replace("Z", "+00:00"))
            if date.tzinfo is None or date > now:
                raise ValueError("missing timezone or future date")
            if loc in expected and date != datetime.fromisoformat(expected[loc].replace("Z", "+00:00")):
                errors.append("Article lastmod differs from rendered dateModified: " + loc)
        except ValueError:
            errors.append("Invalid article lastmod: " + loc)
    for loc in sorted(expected.keys() - seen):
        errors.append("Missing indexable article: " + loc)
    if not seen:
        errors.append("Production article sitemap must not be empty")
    if fixtures:
        cases = {
            "published": "2020-01-02T00:00:00+00:00",
            "modified": "2021-02-03T00:00:00+00:00",
            "excluded": None,
            "noindex": None,
            "unpublished": None,
        }
        for name, date in cases.items():
            loc = host + "/seo-ci-post-" + name + "/"
            if (loc in seen) != bool(date):
                errors.append("Incorrect article fixture membership: " + loc)
            if date and main_entries.get(loc) != date:
                errors.append("Incorrect article fixture lastmod: " + loc)
    return len(seen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--staging", action="store_true")
    parser.add_argument("--fixtures", action="store_true")
    args = parser.parse_args()
    root = args.site
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    host = "https://gojimmypi-test.github.io" if args.staging else "https://gojimmypi.github.io"
    xml = ET.parse(root / "sitemap.xml").getroot()
    errors = []
    paths = set()
    main_entries = {}
    if xml.tag != "{" + ns["s"] + "}urlset":
        errors.append("Incorrect sitemap root")
    if args.staging and (len(xml) or (xml.text or "").strip()):
        errors.append("Staging sitemap must be empty")
    exclusions = {
        "/search/", "/somepage/", "/js/", "/tag/README/",
        "/archive/README/", "/images/wolfssl/README/",
        "/docs/indextest.html", "/google2135ab0ce8568db2.html",
        "/hazard3-doom/",
    }
    for entry in xml.findall("s:url", ns):
        loc = entry.findtext("s:loc", namespaces=ns) or ""
        url = urlsplit(loc)
        path = unquote(url.path)
        if url.scheme != "https" or url.netloc != urlsplit(host).netloc or url.query or url.fragment:
            errors.append("Invalid canonical origin: " + loc)
        if path in paths:
            errors.append("Duplicate: " + path)
        paths.add(path)
        if path in exclusions or path.startswith("/page/"):
            errors.append("Excluded URL: " + path)
        target = root / path.lstrip("/")
        if path.endswith("/"):
            target /= "index.html"
        if not target.is_file():
            errors.append("Missing target: " + path)
        date = entry.findtext("s:lastmod", namespaces=ns)
        main_entries[loc] = date
        if date:
            try:
                datetime.fromisoformat(date.replace("Z", "+00:00"))
            except ValueError:
                errors.append("Invalid lastmod: " + path)
            if path.startswith(("/tag/", "/category/")) or path.endswith(".pdf"):
                errors.append("Unreliable archive/PDF lastmod: " + path)
        if target.is_file() and target.suffix == ".html":
            meta = Metadata()
            meta.feed(target.read_text(encoding="utf-8", errors="replace"))
            if meta.canonical and meta.canonical != [loc]:
                errors.append("Canonical mismatch: " + path + " " + str(meta.canonical))
            if meta.noindex:
                errors.append("Noindex URL: " + path)
    if not args.staging:
        for required in ("/", "/Tiny-Tapeout-Bring-Up-TRNG-Explorer/", "/tag/arduino/",
                         "/category/docs/", "/docs/ULX4M-LD-v003.pdf"):
            if required not in paths:
                errors.append("Missing required URL: " + required)
    robots = (root / "robots.txt").read_text()
    home = Metadata()
    home.feed((root / "index.html").read_text())
    if home.canonical != [host + "/"]:
        errors.append("Homepage canonical mismatch")
    if args.staging:
        if "User-agent: *\nDisallow: /" not in robots or "User-agent: AhrefsSiteAudit\nAllow: /" not in robots or "Sitemap:" in robots or not home.noindex:
            errors.append("Staging indexing protection missing")
    elif ("Sitemap: " + host + "/sitemap.xml" not in robots.splitlines()
          or "Sitemap: " + host + "/sitemap-posts.xml" not in robots.splitlines()
          or "gojimmypi-test.github.io" in robots or home.noindex
          or "Disallow: /" in robots or "Allow: /" not in robots):
        errors.append("Production indexing configuration incorrect")
    # Check representative generated article and search pages alongside home.
    # check_site_metadata.py also audits every output HTML and topic archive.
    for path in ("/Tiny-Tapeout-Bring-Up-TRNG-Explorer/", "/search/"):
        meta = Metadata()
        meta.feed((root / path.lstrip("/") / "index.html").read_text(encoding="utf-8"))
        if meta.noindex != args.staging:
            errors.append("Incorrect indexing policy: " + path)
    post_count = check_posts(root, main_entries, args.staging, args.fixtures, errors)
    for error in errors:
        print("FAIL:", error)
    print(f"Checked {len(paths)} main sitemap URLs and {post_count} article sitemap URLs; {len(errors)} errors")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
