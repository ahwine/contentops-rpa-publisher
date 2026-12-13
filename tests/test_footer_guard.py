import pytest

from contentops_publisher.validation.footer_guard import (
    render_article_html,
    render_article_markdown,
    validate_html_footer,
    validate_markdown_footer,
    verify_footer_checksum,
)


def test_footer_checksum_valid():
    ok, digest = verify_footer_checksum()
    assert ok is True
    assert len(digest) == 64


@pytest.mark.parametrize("fkey", ["acme_en", "acme_id", "nordic_en", "aurora_en"])
def test_markdown_and_html_footer_pass_for_example_templates(fkey: str):
    paras = ["First technical body paragraph.", "Second operational body paragraph."]
    md = render_article_markdown("Sample Title", paras, fkey)
    html_out = render_article_html(paras, fkey)

    assert validate_markdown_footer(md, fkey).ok is True
    assert validate_html_footer(html_out, fkey).ok is True


def test_modified_footer_fails_validation():
    paras = ["First body paragraph.", "Second body paragraph."]
    html_out = render_article_html(paras, "acme_en").replace("Acme Support", "Tampered Anchor")
    res = validate_html_footer(html_out, "acme_en")
    assert res.ok is False
    assert res.errors


def test_optional_none_footer_passes_cleanly():
    paras = ["Standalone first paragraph.", "Standalone second paragraph."]
    md = render_article_markdown("No Footer Article", paras, None)
    html_out = render_article_html(paras, None)
    assert validate_markdown_footer(md, None).ok is True
    assert validate_html_footer(html_out, None).ok is True
