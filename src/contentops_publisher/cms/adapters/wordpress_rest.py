"""WordPress REST API v2 adapter supporting Application Passwords and Bearer JWT."""

from __future__ import annotations

import mimetypes
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from contentops_publisher.cms.auth import CMSCredential, load_cms_credentials
from contentops_publisher.cms.base import BaseCMSAdapter, CMSPublishResult, assert_create_only_url
from contentops_publisher.config import now_local
from contentops_publisher.validation.footer_guard import render_article_html


class WordPressRestAdapter(BaseCMSAdapter):
    adapter_type = "wordpress_rest"

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._http_client = http_client

    def _build_auth(self, cred: CMSCredential) -> tuple[httpx.Auth | None, dict[str, str]]:
        headers: dict[str, str] = {}
        if cred.auth_type == "bearer_token" or cred.api_token:
            scheme = f"{cred.auth_scheme} " if cred.auth_scheme else ""
            headers[cred.auth_header] = f"{scheme}{cred.api_token}"
            return None, headers
        return httpx.BasicAuth(cred.username_or_email, cred.password), headers

    def _upload_media(
        self,
        client: httpx.Client,
        media_url: str,
        image_path: Path,
        auth: httpx.Auth | None,
        headers: dict[str, str],
    ) -> int:
        mime, _ = mimetypes.guess_type(image_path.name)
        content_type = mime or "image/jpeg"
        req_headers = {
            **headers,
            "Content-Disposition": f'attachment; filename="{image_path.name}"',
            "Content-Type": content_type,
        }
        resp = client.post(media_url, content=image_path.read_bytes(), auth=auth, headers=req_headers)
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"WordPress media upload failed ({resp.status_code}): {resp.text[:300]}")
        media_id = resp.json().get("id")
        if media_id is None:
            raise RuntimeError("WordPress media response did not return an integer 'id'")
        return int(media_id)

    def publish_batch(
        self,
        site_key: str,
        site_cfg: dict[str, Any],
        articles: list[dict[str, Any]],
        *,
        defaults_cfg: dict[str, Any] | None = None,
        on_published: Callable[[dict[str, Any], CMSPublishResult], None] | None = None,
        target_date: tuple[int, int, int] | None = None,
        creds_path: Path | None = None,
        project_root: Path | None = None,
    ) -> list[CMSPublishResult]:
        defaults = defaults_cfg or {}
        wp_cfg = site_cfg.get("wordpress") or {}
        domain = site_cfg["domain"]
        api_base = (wp_cfg.get("api_base") or f"{site_cfg['base_url'].rstrip('/')}/wp-json/wp/v2").rstrip("/")
        posts_url = f"{api_base}/posts"
        media_url = f"{api_base}/media"

        assert_create_only_url(posts_url, domain)
        assert_create_only_url(media_url, domain)

        idle_sec = float(site_cfg.get("post_submit_idle_seconds", defaults.get("post_submit_idle_seconds", 2)))
        langs: list[str] = site_cfg.get("languages", ["en"])
        primary_lang = langs[0]
        footer_keys: dict[str, str] = site_cfg.get("footer_keys") or {}
        url_template = site_cfg.get("article_url_template")

        cred = load_cms_credentials(site_key, creds_path=creds_path)
        auth, base_headers = self._build_auth(cred)
        publish_status = wp_cfg.get("status") or cred.publish_status or "publish"

        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=45.0, follow_redirects=True)
        results: list[CMSPublishResult] = []
        try:
            for idx, art in enumerate(articles):
                if idx > 0 and idle_sec > 0:
                    time.sleep(idle_sec)

                dt_now = now_local()
                if target_date and (dt_now.year, dt_now.month, dt_now.day) != target_date:
                    y, m, d = target_date
                    dt_now = dt_now.replace(year=y, month=m, day=d, hour=12, minute=0, second=idx % 60)

                ver = art["versions"][primary_lang]
                html_body = render_article_html(
                    ver["body_paragraphs"],
                    footer_keys.get(primary_lang),
                    project_root=project_root,
                )

                featured_media_id: int | None = None
                if art.get("image_local_path") and wp_cfg.get("upload_featured_media", True):
                    featured_media_id = self._upload_media(
                        client,
                        media_url,
                        Path(art["image_local_path"]),
                        auth,
                        base_headers,
                    )

                payload: dict[str, Any] = {
                    "title": ver["title"].strip(),
                    "content": html_body,
                    "status": publish_status,
                }
                if target_date:
                    payload["date"] = dt_now.strftime("%Y-%m-%dT%H:%M:%S")
                if featured_media_id is not None:
                    payload["featured_media"] = featured_media_id
                if art.get("slug"):
                    payload["slug"] = art["slug"]

                categories = (art.get("cms_fields") or {}).get("categories") or wp_cfg.get("default_categories")
                if categories:
                    payload["categories"] = categories
                tags = (art.get("cms_fields") or {}).get("tags") or wp_cfg.get("default_tags")
                if tags:
                    payload["tags"] = tags

                resp = client.post(posts_url, json=payload, auth=auth, headers=base_headers)
                if resp.status_code not in (200, 201):
                    raise RuntimeError(f"WordPress post creation failed ({resp.status_code}): {resp.text[:300]}")

                body = resp.json()
                post_id = str(body.get("id")) if body.get("id") is not None else None
                link = body.get("link") or (
                    url_template.format(id=post_id, lang=primary_lang)
                    if (url_template and post_id)
                    else None
                )

                res = CMSPublishResult(
                    site_key=site_key,
                    adapter_type=self.adapter_type,
                    created_url=link,
                    article_id=post_id,
                    submitted_at=dt_now.isoformat(),
                    post_submit_location=posts_url,
                    notes=f"WordPress REST v2 status={publish_status}",
                )
                results.append(res)
                if on_published is not None:
                    on_published(art, res)
        finally:
            if owns_client:
                client.close()

        return results
