"""Post-publish live URL and SEO footer link verifier across all language views."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from contentops_publisher.config import load_sites_config
from contentops_publisher.validation.footer_guard import extract_markdown_links, get_footer_template
from contentops_publisher.validation.link_checker import DEFAULT_HEADERS


@dataclass(frozen=True)
class LiveViewCheck:
    slug: str
    site_key: str
    lang: str
    url: str
    ok: bool
    status_code: int | None
    expected_footer_links: int
    missing_footer_links: list[tuple[str, str]]
    error: str | None


def resolve_language_urls(site_cfg: dict[str, Any], article_id: str | None, primary_url: str | None) -> dict[str, str]:
    langs: list[str] = site_cfg.get("languages", ["en"])
    templates_by_lang: dict[str, str] = site_cfg.get("article_url_templates") or {}
    default_tpl: str | None = site_cfg.get("article_url_template")

    resolved: dict[str, str] = {}
    for lang in langs:
        if lang in templates_by_lang and article_id:
            resolved[lang] = templates_by_lang[lang].format(id=article_id, lang=lang)
        elif default_tpl and article_id:
            resolved[lang] = default_tpl.format(id=article_id, lang=lang)
        elif primary_url:
            resolved[lang] = primary_url
    return resolved


def verify_published_entries(
    entries: list[dict[str, Any]],
    *,
    delay_seconds: float = 0.5,
    client: httpx.Client | None = None,
    project_root: Path | None = None,
) -> list[LiveViewCheck]:
    sites_cfg = load_sites_config(root=project_root)["sites"]
    checks: list[LiveViewCheck] = []

    owns_client = client is None
    http = client or httpx.Client(headers=DEFAULT_HEADERS, timeout=45.0, follow_redirects=True)
    try:
        for idx, entry in enumerate(entries):
            site_key = entry.get("site_key") or entry.get("company_key")
            site = sites_cfg[site_key]
            footer_keys: dict[str, str] = site.get("footer_keys") or {}
            lang_urls = resolve_language_urls(site, entry.get("article_id"), entry.get("created_url"))

            for lang, url in lang_urls.items():
                if idx > 0 and delay_seconds > 0:
                    time.sleep(delay_seconds)
                fkey = footer_keys.get(lang)
                expected_links: list[tuple[str, str]] = []
                if fkey:
                    tpl = get_footer_template(fkey, project_root=project_root)
                    expected_links = extract_markdown_links("\n\n".join(tpl["paragraphs"]))

                try:
                    resp = http.get(url)
                    if resp.status_code != 200:
                        checks.append(
                            LiveViewCheck(
                                slug=entry["slug"],
                                site_key=site_key,
                                lang=lang,
                                url=url,
                                ok=False,
                                status_code=resp.status_code,
                                expected_footer_links=len(expected_links),
                                missing_footer_links=[],
                                error=f"HTTP {resp.status_code}",
                            )
                        )
                        continue

                    missing: list[tuple[str, str]] = []
                    if expected_links:
                        soup = BeautifulSoup(resp.text, "html.parser")
                        found_pairs = {
                            (a.get_text(strip=True), (a.get("href") or "").strip())
                            for a in soup.find_all("a")
                        }
                        found_hrefs = {href for _, href in found_pairs}
                        missing = [
                            (anc, href)
                            for anc, href in expected_links
                            if (anc, href) not in found_pairs and href not in found_hrefs
                        ]

                    checks.append(
                        LiveViewCheck(
                            slug=entry["slug"],
                            site_key=site_key,
                            lang=lang,
                            url=url,
                            ok=len(missing) == 0,
                            status_code=200,
                            expected_footer_links=len(expected_links),
                            missing_footer_links=missing,
                            error=f"Missing footer links: {missing}" if missing else None,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    checks.append(
                        LiveViewCheck(
                            slug=entry["slug"],
                            site_key=site_key,
                            lang=lang,
                            url=url,
                            ok=False,
                            status_code=None,
                            expected_footer_links=len(expected_links),
                            missing_footer_links=[],
                            error=str(exc),
                        )
                    )
    finally:
        if owns_client:
            http.close()

    return checks
