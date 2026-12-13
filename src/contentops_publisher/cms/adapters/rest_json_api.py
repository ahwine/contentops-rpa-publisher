"""Generic JSON REST adapter for headless and custom API-driven CMS platforms (Strapi, Directus, Ghost, custom)."""

from __future__ import annotations

import mimetypes
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from contentops_publisher.cms.auth import CMSCredential, load_cms_credentials
from contentops_publisher.cms.base import (
    BaseCMSAdapter,
    CMSPublishResult,
    assert_create_only_url,
    assign_json_path,
    extract_json_path,
)
from contentops_publisher.config import now_local
from contentops_publisher.validation.footer_guard import render_article_html


class RestJsonApiAdapter(BaseCMSAdapter):
    adapter_type = "rest_json_api"

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._http_client = http_client

    def _build_auth(self, cred: CMSCredential) -> tuple[httpx.Auth | None, dict[str, str]]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if cred.auth_type == "basic_auth":
            return httpx.BasicAuth(cred.username_or_email, cred.password), headers
        if cred.api_token:
            prefix = f"{cred.auth_scheme} " if cred.auth_scheme else ""
            headers[cred.auth_header] = f"{prefix}{cred.api_token}"
        return None, headers

    def _upload_media(
        self,
        client: httpx.Client,
        api_cfg: dict[str, Any],
        domain: str,
        image_path: Path,
        auth: httpx.Auth | None,
        headers: dict[str, str],
    ) -> Any:
        media_endpoint = api_cfg["media_endpoint"]
        assert_create_only_url(media_endpoint, domain)
        file_field = api_cfg.get("media_file_field", "files")
        mime, _ = mimetypes.guess_type(image_path.name)
        files = {file_field: (image_path.name, image_path.read_bytes(), mime or "image/jpeg")}
        resp = client.post(media_endpoint, files=files, auth=auth, headers=headers)
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"REST media upload failed ({resp.status_code}): {resp.text[:300]}")
        id_path = api_cfg.get("media_id_json_path", "0.id")
        media_ref = extract_json_path(resp.json(), id_path)
        if media_ref is None:
            raise RuntimeError(f"Could not extract media reference at '{id_path}' from response")
        return media_ref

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
        api_cfg = site_cfg["rest_api"]
        domain = site_cfg["domain"]
        posts_endpoint = api_cfg["posts_endpoint"]
        assert_create_only_url(posts_endpoint, domain)

        idle_sec = float(site_cfg.get("post_submit_idle_seconds", defaults.get("post_submit_idle_seconds", 1)))
        langs: list[str] = site_cfg.get("languages", ["en"])
        primary_lang = langs[0]
        footer_keys: dict[str, str] = site_cfg.get("footer_keys") or {}
        url_template = site_cfg.get("article_url_template")
        field_map: dict[str, str] = api_cfg.get("field_mapping") or {
            "title": "title",
            "content_html": "content",
            "slug": "slug",
        }
        static_fields: dict[str, Any] = api_cfg.get("static_fields") or {}

        cred = load_cms_credentials(site_key, creds_path=creds_path)
        auth, headers = self._build_auth(cred)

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

                media_ref: Any = None
                if api_cfg.get("media_endpoint") and art.get("image_local_path"):
                    media_ref = self._upload_media(
                        client,
                        api_cfg,
                        domain,
                        Path(art["image_local_path"]),
                        auth,
                        headers,
                    )

                payload: dict[str, Any] = {}
                for dotted_key, static_val in static_fields.items():
                    assign_json_path(payload, dotted_key, static_val)

                available_values: dict[str, Any] = {
                    "title": ver["title"].strip(),
                    "content_html": html_body,
                    "slug": art.get("slug"),
                    "published_at": dt_now.isoformat(),
                    "image_url": art.get("image_url"),
                    "media_id": media_ref,
                    "language": primary_lang,
                }
                for src_name, dest_dotted in field_map.items():
                    val = available_values.get(src_name)
                    if val is not None:
                        assign_json_path(payload, dest_dotted, val)

                for extra_k, extra_v in (art.get("cms_fields") or {}).items():
                    assign_json_path(payload, extra_k, extra_v)

                resp = client.post(posts_endpoint, json=payload, auth=auth, headers=headers)
                if resp.status_code not in (200, 201):
                    raise RuntimeError(f"REST article creation failed ({resp.status_code}): {resp.text[:300]}")

                resp_json = resp.json()
                id_path = api_cfg.get("response_id_json_path", "id")
                url_path = api_cfg.get("response_url_json_path", "url")
                raw_id = extract_json_path(resp_json, id_path)
                created_id = str(raw_id) if raw_id is not None else None
                direct_url = extract_json_path(resp_json, url_path)
                public_url = (
                    str(direct_url)
                    if direct_url
                    else (
                        url_template.format(id=created_id, slug=art.get("slug", ""), lang=primary_lang)
                        if (url_template and (created_id or art.get("slug")))
                        else None
                    )
                )

                res = CMSPublishResult(
                    site_key=site_key,
                    adapter_type=self.adapter_type,
                    created_url=public_url,
                    article_id=created_id,
                    submitted_at=dt_now.isoformat(),
                    post_submit_location=posts_endpoint,
                    notes="Created via REST JSON API",
                )
                results.append(res)
                if on_published is not None:
                    on_published(art, res)
        finally:
            if owns_client:
                client.close()

        return results
