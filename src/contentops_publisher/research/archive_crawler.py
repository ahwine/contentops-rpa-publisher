"""Polite site crawler for discovering official pages, headings, and candidate images."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from contentops_publisher.config import load_sites_config
from contentops_publisher.validation.link_checker import DEFAULT_HEADERS


@dataclass(frozen=True)
class CrawledPage:
    url: str
    title: str
    headings: list[str]
    text_snippet: str
    image_urls: list[str]


def fetch_sitemap_urls(client: httpx.Client, base_url: str, max_urls: int = 80, delay: float = 1.5) -> list[str]:
    candidates = [urljoin(base_url, "/sitemap.xml"), urljoin(base_url, "/sitemap_index.xml")]
    found: list[str] = []
    for sm_url in candidates:
        try:
            resp = client.get(sm_url, follow_redirects=True)
            if resp.status_code != 200 or ("<urlset" not in resp.text and "<sitemapindex" not in resp.text):
                continue
            root = ET.fromstring(resp.text)
            locs = [el.text.strip() for el in root.iter() if el.tag.endswith("loc") and el.text]
            if "<sitemapindex" in resp.text:
                for sub_sm in locs[:5]:
                    time.sleep(delay)
                    sub_resp = client.get(sub_sm, follow_redirects=True)
                    if sub_resp.status_code == 200:
                        sub_root = ET.fromstring(sub_resp.text)
                        found.extend(
                            el.text.strip()
                            for el in sub_root.iter()
                            if el.tag.endswith("loc") and el.text
                        )
            else:
                found.extend(locs)
            if found:
                break
        except Exception:  # noqa: BLE001
            continue
    return list(dict.fromkeys(found))[:max_urls]


def crawl_page(client: httpx.Client, url: str) -> CrawledPage | None:
    try:
        resp = client.get(url, follow_redirects=True)
        if resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        headings = [
            h.get_text(" ", strip=True)
            for h in soup.find_all(["h1", "h2", "h3"])
            if h.get_text(strip=True)
        ]
        paragraphs = [
            p.get_text(" ", strip=True)
            for p in soup.find_all("p")
            if len(p.get_text(strip=True)) > 30
        ]
        snippet = " ".join(paragraphs[:8])[:2000]

        imgs: list[str] = []
        base = str(resp.url)
        for img in soup.find_all("img"):
            src = (img.get("src") or img.get("data-src") or "").strip()
            if not src or src.startswith("data:"):
                continue
            full = urljoin(base, src)
            if any(ext in full.lower() for ext in (".jpg", ".jpeg", ".png", ".webp")):
                imgs.append(full)

        return CrawledPage(
            url=base,
            title=title,
            headings=headings[:20],
            text_snippet=snippet,
            image_urls=list(dict.fromkeys(imgs)),
        )
    except Exception:  # noqa: BLE001
        return None


def discover_site_pages(
    site_key: str,
    max_pages: int = 12,
    project_root: Path | None = None,
) -> list[CrawledPage]:
    cfg = load_sites_config(root=project_root)
    delay = float(cfg.get("defaults", {}).get("crawl_request_delay_seconds", 1.5))
    site = cfg["sites"][site_key]
    base_url = site["base_url"]
    domain = site["domain"]

    pages: list[CrawledPage] = []
    with httpx.Client(headers=DEFAULT_HEADERS, timeout=20.0) as client:
        urls = fetch_sitemap_urls(client, base_url, max_urls=max_pages * 3, delay=delay)
        if not urls:
            urls = [base_url]
            home = crawl_page(client, base_url)
            if home:
                pages.append(home)
                time.sleep(delay)
                resp = client.get(base_url, follow_redirects=True)
                soup = BeautifulSoup(resp.text, "html.parser")
                for a in soup.find_all("a", href=True):
                    href = urljoin(base_url, a["href"].strip())
                    if domain in (urlparse(href).hostname or "") and href not in urls:
                        urls.append(href)

        prioritized = [
            u for u in urls
            if any(k in u.lower() for k in ("blog", "article", "news", "post", "product", "catalog"))
        ]
        for u in urls:
            if u not in prioritized:
                prioritized.append(u)

        visited = {p.url for p in pages}
        for u in prioritized:
            if len(pages) >= max_pages:
                break
            if u in visited:
                continue
            time.sleep(delay)
            page = crawl_page(client, u)
            if page:
                pages.append(page)
                visited.add(u)
                visited.add(page.url)
    return pages
