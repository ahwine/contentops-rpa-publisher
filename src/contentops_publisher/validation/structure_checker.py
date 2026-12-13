"""Article structure, word-count, footer, character-lint, and image compliance validator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PIL import Image

from contentops_publisher.config import load_sites_config
from contentops_publisher.research.image_verifier import has_transparent_background, host_matches_domains
from contentops_publisher.validation.cms_linter import CMSCharacterLinter
from contentops_publisher.validation.footer_guard import (
    render_article_html,
    render_article_markdown,
    validate_html_footer,
    validate_markdown_footer,
)


@dataclass
class ArticleValidationReport:
    ok: bool
    errors: list[str]
    warnings: list[str]
    word_counts: dict[str, int]


def count_words(text: str) -> int:
    return len([w for w in text.strip().split() if w])


def validate_image_file(
    image_path: Path,
    site_key: str,
    image_url: str | None,
    image_provenance: str,
    project_root: Path | None = None,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    sites_cfg = load_sites_config(root=project_root)
    defaults = sites_cfg.get("defaults", {})
    site = sites_cfg["sites"][site_key]

    max_kb = int(site.get("max_image_size_kb", defaults.get("max_image_size_kb", 300)))
    reject_transparent = bool(site.get("reject_transparent_images", defaults.get("reject_transparent_images", True)))
    require_horizontal = site.get("image_orientation", "horizontal") == "horizontal"
    allowed_domains = set(site.get("allowed_image_domains", []))
    allowed_external = set(site.get("allowed_external_image_domains", []))
    allow_ai = bool(site.get("allow_ai_generated_images", False))
    rule = site.get("image_rule", "official_domain_only")

    if rule == "official_domain_only":
        if image_provenance != "official":
            errors.append(
                f"{site_key}: image_provenance must be 'official' for official_domain_only rule, got '{image_provenance}'."
            )
        if not image_url:
            errors.append(f"{site_key}: image_url is required for official_domain_only rule.")
        else:
            host = (urlparse(image_url).hostname or "").lower()
            if not host_matches_domains(host, allowed_domains):
                errors.append(
                    f"{site_key}: image domain '{host}' not in allowed domains {sorted(allowed_domains)}."
                )
    elif rule == "whitelisted_external_priority_with_official_fallback":
        if image_provenance == "ai_generated" and not allow_ai:
            errors.append(
                f"{site_key}: ai_generated images are disallowed; use official domain or licensed external domains {sorted(allowed_external)}."
            )
        elif image_provenance not in {"official", "licensed"} and (not allow_ai or image_provenance != "ai_generated"):
            errors.append(f"{site_key}: invalid image_provenance '{image_provenance}'.")
        elif image_provenance == "official":
            if not image_url:
                errors.append(f"{site_key}: image_url is required when image_provenance is 'official'.")
            else:
                host = (urlparse(image_url).hostname or "").lower()
                if not host_matches_domains(host, allowed_domains):
                    errors.append(f"{site_key}: image_provenance is 'official' but domain is '{host}'.")
        elif image_provenance == "licensed":
            if not image_url:
                errors.append(
                    f"{site_key}: image_url is required for 'licensed' external image (from {sorted(allowed_external)})."
                )
            else:
                host = (urlparse(image_url).hostname or "").lower()
                if not host_matches_domains(host, allowed_external):
                    errors.append(
                        f"{site_key}: external image domain '{host}' not in whitelisted domains {sorted(allowed_external)}."
                    )

    if not image_path.exists():
        errors.append(f"Image file does not exist: {image_path}")
        return errors, warnings

    size_bytes = image_path.stat().st_size
    if size_bytes > max_kb * 1024:
        errors.append(
            f"Image file '{image_path.name}' is {size_bytes / 1024:.1f} KB, exceeds max {max_kb} KB."
        )

    try:
        with Image.open(image_path) as img:
            width, height = img.size
            if require_horizontal and width < height:
                errors.append(
                    f"Image '{image_path.name}' must be horizontal or square (width >= height), got {width}x{height}."
                )
            if reject_transparent and has_transparent_background(img):
                errors.append(
                    f"Image '{image_path.name}' has a transparent background (alpha channel), which is disallowed."
                )
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Cannot read image '{image_path}': {exc}")

    return errors, warnings


def validate_article_bundle(
    article: dict[str, Any],
    project_root: Path | None = None,
) -> ArticleValidationReport:
    errors: list[str] = []
    warnings: list[str] = []
    word_counts: dict[str, int] = {}

    cfg = load_sites_config(root=project_root)
    defaults = cfg.get("defaults", {})
    sites_cfg = cfg["sites"]

    site_key = article.get("site_key") or article.get("company_key") or ""
    if site_key not in sites_cfg:
        return ArticleValidationReport(False, [f"Unknown site_key: {site_key}"], [], {})

    site = sites_cfg[site_key]
    required_langs: list[str] = site.get("languages", ["en"])
    expected_paragraphs = site.get("body_paragraphs_count", defaults.get("body_paragraphs_count", 2))
    min_words = int(site.get("min_words", defaults.get("min_words", 95)))
    max_words = int(site.get("max_words", defaults.get("max_words", 160)))
    ideal_min = int(site.get("ideal_min_words", defaults.get("ideal_min_words", 100)))
    ideal_max = int(site.get("ideal_max_words", defaults.get("ideal_max_words", 150)))
    footer_keys: dict[str, str] = site.get("footer_keys") or {}

    versions: dict[str, Any] = article.get("versions") or {}
    linter = CMSCharacterLinter(root=project_root)

    for lang in required_langs:
        if lang not in versions:
            errors.append(f"{site_key}: missing required language version '{lang}'.")
            continue

        ver = versions[lang]
        title = (ver.get("title") or "").strip()
        paragraphs: list[str] = ver.get("body_paragraphs") or []

        if not title:
            errors.append(f"{site_key} [{lang}]: empty title.")
        if expected_paragraphs and len(paragraphs) != int(expected_paragraphs):
            errors.append(
                f"{site_key} [{lang}]: main body must have {expected_paragraphs} paragraphs, got {len(paragraphs)}."
            )

        body_text = "\n\n".join(p.strip() for p in paragraphs)
        wc = count_words(body_text)
        word_counts[lang] = wc
        if wc < min_words or wc > max_words:
            errors.append(
                f"{site_key} [{lang}]: word count {wc} outside allowed range ({min_words}-{max_words})."
            )
        elif wc < ideal_min or wc > ideal_max:
            warnings.append(
                f"{site_key} [{lang}]: word count {wc} slightly outside target range ({ideal_min}-{ideal_max})."
            )

        for issue in linter.lint_article_fields(title, paragraphs):
            errors.append(
                f"{site_key} [{lang}] CMS lint in {issue.field}: forbidden '{issue.symbol}' "
                f"(use '{issue.suggestion}') near '...{issue.snippet}...'"
            )

        fkey = footer_keys.get(lang)
        if fkey:
            md = render_article_markdown(title, paragraphs, fkey, project_root=project_root)
            md_res = validate_markdown_footer(md, fkey, project_root=project_root)
            if not md_res.ok:
                errors.extend(md_res.errors)

            html_out = render_article_html(paragraphs, fkey, project_root=project_root)
            html_res = validate_html_footer(
                html_out,
                fkey,
                min_body_paragraphs=max(1, len(paragraphs)),
                project_root=project_root,
            )
            if not html_res.ok:
                errors.extend(html_res.errors)

    sources: list[str] = article.get("source_urls") or []
    if site.get("require_source_urls", True) and not sources:
        errors.append(f"{site_key}: at least one verified source_url is required.")

    image_path_raw = article.get("image_local_path")
    if site.get("require_image", True):
        if not image_path_raw:
            errors.append(f"{site_key}: image_local_path is required.")
        else:
            img_errs, img_warns = validate_image_file(
                Path(image_path_raw),
                site_key=site_key,
                image_url=article.get("image_url"),
                image_provenance=article.get("image_provenance", "official"),
                project_root=project_root,
            )
            errors.extend(img_errs)
            warnings.extend(img_warns)

    return ArticleValidationReport(len(errors) == 0, errors, warnings, word_counts)
