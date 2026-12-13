from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from contentops_publisher.research.image_verifier import prepare_and_verify_image
from contentops_publisher.validation.structure_checker import validate_article_bundle


def _make_paragraph(word_count: int = 55) -> str:
    tokens = ["industrial", "packaging", "specification", "testing", "line", "control", "polymer", "density"]
    words = [tokens[i % len(tokens)] for i in range(word_count)]
    return " ".join(words).capitalize() + "."


def _save_rgb_jpeg(path: Path, size: tuple[int, int] = (800, 500)) -> Path:
    img = Image.new("RGB", size, color=(60, 90, 120))
    img.save(path, format="JPEG", quality=85)
    return path


def test_validate_article_bundle_passes_for_bilingual_site(tmp_path: Path):
    img_path = _save_rgb_jpeg(tmp_path / "valid.jpg")
    article = {
        "slug": "acme-01",
        "site_key": "acme_industrial",
        "image_local_path": str(img_path),
        "image_url": "https://acme-industrial.example.com/images/prod1.jpg",
        "image_provenance": "official",
        "source_urls": ["https://acme-industrial.example.com/en/products"],
        "versions": {
            "en": {"title": "High Density Jerrycan Stacking Geometry", "body_paragraphs": [_make_paragraph(55), _make_paragraph(55)]},
            "id": {"title": "Geometri Tumpukan Jerigen Kerapatan Tinggi", "body_paragraphs": [_make_paragraph(55), _make_paragraph(55)]},
        },
    }
    report = validate_article_bundle(article)
    assert report.ok is True, report.errors
    assert report.word_counts == {"id": 110, "en": 110}


def test_rejects_vertical_and_wrong_domain_image(tmp_path: Path):
    img_path = _save_rgb_jpeg(tmp_path / "vertical.jpg", size=(400, 800))
    article = {
        "slug": "aurora-01",
        "site_key": "aurora_machinery",
        "image_local_path": str(img_path),
        "image_url": "https://untrusted.example.org/photo.jpg",
        "image_provenance": "official",
        "source_urls": ["https://aurora-machinery.example.com/products"],
        "versions": {
            "en": {"title": "Planetary Mixer Gearbox Lubrication Cycle", "body_paragraphs": [_make_paragraph(55), _make_paragraph(55)]},
        },
    }
    report = validate_article_bundle(article)
    assert report.ok is False
    joined = " | ".join(report.errors)
    assert "horizontal or square" in joined
    assert "not in allowed domains" in joined


def test_rejects_transparent_png_and_oversized_file(tmp_path: Path):
    png_path = tmp_path / "alpha.png"
    img = Image.new("RGBA", (800, 600), color=(255, 0, 0, 0))
    img.save(png_path, format="PNG")

    big_path = tmp_path / "huge.jpg"
    big_path.write_bytes(b"\xff\xd8\xff" + b"0" * (310 * 1024))

    for candidate, expected_err in ((png_path, "transparent background"), (big_path, "exceeds max 300 KB")):
        art = {
            "slug": "aurora-02",
            "site_key": "aurora_machinery",
            "image_local_path": str(candidate),
            "image_url": "https://aurora-machinery.example.com/img.jpg",
            "image_provenance": "official",
            "source_urls": ["https://aurora-machinery.example.com/products"],
            "versions": {
                "en": {"title": "Conveyor Weigh Belt Calibration Routine", "body_paragraphs": [_make_paragraph(55), _make_paragraph(55)]},
            },
        }
        rep = validate_article_bundle(art)
        assert rep.ok is False
        assert any(expected_err in e for e in rep.errors)


@pytest.mark.parametrize(
    "ext_url",
    [
        "https://images.pexels.com/photos/100/pexels-photo-100.jpeg",
        "https://images.unsplash.com/photo-100-demo",
        "https://cdn.pixabay.com/photo/2025/01/01/demo.jpg",
        "https://pixnio.com/free-images/2025/01/demo.jpg",
    ],
)
def test_allows_whitelisted_external_and_rejects_ai_when_forbidden(tmp_path: Path, ext_url: str):
    img_path = _save_rgb_jpeg(tmp_path / "licensed.jpg")
    base = {
        "slug": "nordic-01",
        "site_key": "nordic_materials",
        "image_local_path": str(img_path),
        "image_url": ext_url,
        "image_provenance": "licensed",
        "source_urls": ["https://nordic-materials.example.com/catalogue"],
        "versions": {
            "en": {"title": "Porcelain Big Slab Wall Cladding Tolerances", "body_paragraphs": [_make_paragraph(55), _make_paragraph(55)]},
        },
    }
    assert validate_article_bundle(base).ok is True

    ai_attempt = {**base, "image_provenance": "ai_generated"}
    rep_ai = validate_article_bundle(ai_attempt)
    assert rep_ai.ok is False
    assert any("ai_generated images are disallowed" in e for e in rep_ai.errors)


def test_image_verifier_rejects_unwhitelisted_domain(tmp_path: Path):
    with pytest.raises(ValueError, match="rejected"):
        prepare_and_verify_image(
            site_key="nordic_materials",
            dest_path=tmp_path / "out.jpg",
            image_url="https://random-cdn.example.net/photo.jpg",
        )
