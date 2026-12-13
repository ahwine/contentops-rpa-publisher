import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from contentops_publisher.cms.adapters.rest_json_api import RestJsonApiAdapter
from contentops_publisher.cms.adapters.wordpress_rest import WordPressRestAdapter
from contentops_publisher.cms.auth import load_cms_credentials
from contentops_publisher.cms.base import assert_create_only_url
from contentops_publisher.cms.registry import list_registered_adapters, publish_articles_for_site


def _write_temp_creds(tmp_path: Path) -> Path:
    creds = {
        "nordic_materials": {
            "auth_type": "basic_auth",
            "username_or_email": "wp_editor",
            "app_password": "abcd efgh ijkl mnop",
            "publish_status": "publish",
        },
        "aurora_machinery": {
            "auth_type": "bearer_token",
            "api_token": "test-headless-token-123",
            "auth_header": "Authorization",
            "auth_scheme": "Bearer",
        },
    }
    p = tmp_path / "creds.json"
    p.write_text(json.dumps(creds), encoding="utf-8")
    return p


def _sample_image(tmp_path: Path) -> Path:
    p = tmp_path / "cover.jpg"
    Image.new("RGB", (640, 400), color=(40, 80, 120)).save(p, format="JPEG")
    return p


def test_registered_adapters_and_create_only_guardrail():
    assert set(list_registered_adapters()) == {"generic_browser_rpa", "rest_json_api", "wordpress_rest"}

    assert_create_only_url("https://acme-industrial.example.com/admin/blog/create", "acme-industrial.example.com")
    assert_create_only_url("https://nordic-materials.example.com/wp-json/wp/v2/posts", "nordic-materials.example.com")

    with pytest.raises(RuntimeError, match="outside allowed domain"):
        assert_create_only_url("https://evil.example.org/admin/blog/create", "acme-industrial.example.com")

    for bad_path in ("/admin/blog/delete/12", "/admin/blog/edit/12", "/wp-json/wp/v2/users"):
        with pytest.raises(RuntimeError, match="Create-only guardrail"):
            assert_create_only_url(f"https://acme-industrial.example.com{bad_path}", "acme-industrial.example.com")


def test_credential_repr_never_exposes_secrets(tmp_path: Path):
    creds_path = _write_temp_creds(tmp_path)
    wp_cred = load_cms_credentials("nordic_materials", creds_path=creds_path)
    api_cred = load_cms_credentials("aurora_machinery", creds_path=creds_path)
    assert "abcd" not in repr(wp_cred)
    assert "test-headless-token-123" not in repr(api_cred)


def test_wordpress_rest_adapter_uploads_media_and_creates_post(tmp_path: Path):
    creds_path = _write_temp_creds(tmp_path)
    img_path = _sample_image(tmp_path)
    captured: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/wp/v2/media"):
            captured.append((request.method, str(request.url), {"content_type": request.headers.get("Content-Type")}))
            return httpx.Response(201, json={"id": 77})
        if request.url.path.endswith("/wp/v2/posts"):
            body = json.loads(request.content.decode("utf-8"))
            captured.append((request.method, str(request.url), body))
            return httpx.Response(201, json={"id": 901, "link": "https://nordic-materials.example.com/blog/slab-guide"})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = WordPressRestAdapter(http_client=client)

    articles = [
        {
            "slug": "slab-guide",
            "site_key": "nordic_materials",
            "image_local_path": str(img_path),
            "versions": {
                "en": {
                    "title": "Large Format Porcelain Installation Guide",
                    "body_paragraphs": ["First technical paragraph.", "Second installation paragraph."],
                }
            },
        }
    ]

    results = publish_articles_for_site(
        "nordic_materials",
        articles,
        target_date=(2026, 12, 14),
        creds_path=creds_path,
        adapter_instance=adapter,
    )
    assert len(results) == 1
    assert results[0].article_id == "901"
    assert results[0].created_url == "https://nordic-materials.example.com/blog/slab-guide"
    assert len(captured) == 2
    assert captured[1][2]["featured_media"] == 77
    assert captured[1][2]["status"] == "publish"
    assert "Nordic Materials Catalogue" in captured[1][2]["content"]


def test_rest_json_api_adapter_maps_nested_payload_and_response(tmp_path: Path):
    creds_path = _write_temp_creds(tmp_path)
    img_path = _sample_image(tmp_path)
    requests_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer test-headless-token-123"
        if request.url.path == "/api/upload":
            return httpx.Response(201, json=[{"id": 44}])
        if request.url.path == "/api/articles":
            payload = json.loads(request.content.decode("utf-8"))
            requests_seen.append(payload)
            return httpx.Response(
                201,
                json={"data": {"id": 312, "url": "https://aurora-machinery.example.com/articles/312"}},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = RestJsonApiAdapter(http_client=client)

    articles = [
        {
            "slug": "jaw-crusher-wear-plates",
            "site_key": "aurora_machinery",
            "image_local_path": str(img_path),
            "versions": {
                "en": {
                    "title": "Jaw Crusher Liner Wear Inspection Intervals",
                    "body_paragraphs": ["Paragraph one on manganese steel.", "Paragraph two on toggle seats."],
                }
            },
        }
    ]

    results = publish_articles_for_site(
        "aurora_machinery",
        articles,
        creds_path=creds_path,
        adapter_instance=adapter,
    )
    assert len(results) == 1
    assert results[0].article_id == "312"
    assert results[0].created_url == "https://aurora-machinery.example.com/articles/312"
    sent = requests_seen[0]["data"]
    assert sent["published"] is True
    assert sent["cover"] == 44
    assert sent["slug"] == "jaw-crusher-wear-plates"
    assert "Aurora Machinery Products" in sent["content"]
