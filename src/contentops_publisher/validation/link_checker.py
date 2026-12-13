"""HTTP reachability checker for SEO footer links and reference URLs."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from contentops_publisher.config import load_seo_footers
from contentops_publisher.validation.footer_guard import extract_markdown_links, verify_footer_checksum

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )
}


@dataclass(frozen=True)
class LinkCheckResult:
    url: str
    ok: bool
    status_code: int | None
    final_url: str | None
    error: str | None
    footer_keys: list[str]
    anchor_texts: list[str]


def check_url(client: httpx.Client, url: str) -> tuple[bool, int | None, str | None, str | None]:
    try:
        resp = client.head(url, follow_redirects=True)
        if resp.status_code in (405, 403, 501):
            resp = client.get(url, follow_redirects=True)
        ok = 200 <= resp.status_code < 400
        err = None if ok else f"HTTP {resp.status_code}"
        return ok, resp.status_code, str(resp.url), err
    except Exception as exc:  # noqa: BLE001
        return False, None, None, str(exc)


def check_all_seo_footer_urls(delay_seconds: float = 0.8, project_root: Path | None = None) -> list[LinkCheckResult]:
    ok_sum, msg = verify_footer_checksum(project_root=project_root)
    if not ok_sum:
        raise RuntimeError(f"Footer checksum invalid: {msg}")

    footers, _, _ = load_seo_footers(root=project_root)
    url_map: dict[str, dict[str, set[str]]] = {}
    for fkey, data in footers.items():
        text = "\n".join(data["paragraphs"])
        for anchor, url in extract_markdown_links(text):
            bucket = url_map.setdefault(url, {"keys": set(), "anchors": set()})
            bucket["keys"].add(fkey)
            bucket["anchors"].add(anchor)

    results: list[LinkCheckResult] = []
    with httpx.Client(headers=DEFAULT_HEADERS, timeout=20.0) as client:
        for idx, (url, meta) in enumerate(url_map.items()):
            if idx > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)
            ok, status, final_url, err = check_url(client, url)
            results.append(
                LinkCheckResult(
                    url=url,
                    ok=ok,
                    status_code=status,
                    final_url=final_url,
                    error=err,
                    footer_keys=sorted(meta["keys"]),
                    anchor_texts=sorted(meta["anchors"]),
                )
            )
    return results
