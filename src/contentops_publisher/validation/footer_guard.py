"""Rendering and SHA-256 integrity checks for optional immutable SEO footers."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from contentops_publisher.config import load_seo_footers

MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


@dataclass(frozen=True)
class FooterValidationResult:
    ok: bool
    errors: list[str]
    expected_links: list[tuple[str, str]]
    found_links: list[tuple[str, str]]


def verify_footer_checksum(project_root: Path | None = None) -> tuple[bool, str]:
    try:
        _, json_path, sha_path = load_seo_footers(root=project_root)
    except FileNotFoundError as exc:
        return False, str(exc)

    expected_hash = sha_path.read_text(encoding="utf-8").strip().split()[0]
    actual_hash = hashlib.sha256(json_path.read_bytes()).hexdigest()
    if actual_hash != expected_hash:
        return False, f"SHA-256 mismatch for {json_path.name}: {actual_hash} != {expected_hash}"
    return True, actual_hash


def get_footer_template(footer_key: str, project_root: Path | None = None) -> dict[str, Any]:
    ok, msg = verify_footer_checksum(project_root=project_root)
    if not ok:
        raise RuntimeError(f"SEO footer integrity check failed: {msg}")
    footers, _, _ = load_seo_footers(root=project_root)
    if footer_key not in footers:
        raise KeyError(f"Unknown footer_key: {footer_key}")
    return footers[footer_key]


def extract_markdown_links(text: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in MD_LINK_RE.finditer(text)]


def markdown_paragraph_to_html(paragraph: str) -> str:
    parts: list[str] = []
    last_idx = 0
    for match in MD_LINK_RE.finditer(paragraph):
        if match.start() > last_idx:
            parts.append(html.escape(paragraph[last_idx : match.start()]))
        anchor = html.escape(match.group(1))
        url = html.escape(match.group(2), quote=True)
        parts.append(f'<a href="{url}">{anchor}</a>')
        last_idx = match.end()
    if last_idx < len(paragraph):
        parts.append(html.escape(paragraph[last_idx:]))
    return f"<p>{''.join(parts)}</p>"


def render_article_html(
    body_paragraphs: list[str],
    footer_key: str | None = None,
    project_root: Path | None = None,
) -> str:
    rendered = [f"<p>{html.escape(p.strip())}</p>" for p in body_paragraphs]
    if footer_key:
        tpl = get_footer_template(footer_key, project_root=project_root)
        for fp in tpl["paragraphs"]:
            rendered.append(markdown_paragraph_to_html(fp))
    return "\n".join(rendered)


def render_article_markdown(
    title: str,
    body_paragraphs: list[str],
    footer_key: str | None = None,
    project_root: Path | None = None,
) -> str:
    blocks = [f"# {title.strip()}", *[p.strip() for p in body_paragraphs]]
    if footer_key:
        tpl = get_footer_template(footer_key, project_root=project_root)
        blocks.extend(tpl["paragraphs"])
    return "\n\n".join(blocks) + "\n"


def validate_markdown_footer(
    markdown_text: str,
    footer_key: str | None,
    project_root: Path | None = None,
) -> FooterValidationResult:
    if not footer_key:
        return FooterValidationResult(True, [], [], [])

    errors: list[str] = []
    ok_sum, sum_msg = verify_footer_checksum(project_root=project_root)
    if not ok_sum:
        return FooterValidationResult(False, [sum_msg], [], [])

    tpl = get_footer_template(footer_key, project_root=project_root)
    expected_paragraphs: list[str] = tpl["paragraphs"]
    expected_block = "\n\n".join(expected_paragraphs)
    expected_links = extract_markdown_links(expected_block)

    normalized = markdown_text.strip()
    if not normalized.endswith(expected_block):
        errors.append(f"Markdown does not end verbatim with required SEO footer '{footer_key}'.")

    tail = normalized[-len(expected_block) :] if len(normalized) >= len(expected_block) else normalized
    found_links = extract_markdown_links(tail)
    if found_links != expected_links:
        errors.append(f"Markdown footer links mismatch: found {len(found_links)}, expected {len(expected_links)}.")

    return FooterValidationResult(len(errors) == 0, errors, expected_links, found_links)


def validate_html_footer(
    html_text: str,
    footer_key: str | None,
    min_body_paragraphs: int = 1,
    project_root: Path | None = None,
) -> FooterValidationResult:
    if not footer_key:
        return FooterValidationResult(True, [], [], [])

    errors: list[str] = []
    ok_sum, sum_msg = verify_footer_checksum(project_root=project_root)
    if not ok_sum:
        return FooterValidationResult(False, [sum_msg], [], [])

    tpl = get_footer_template(footer_key, project_root=project_root)
    expected_paragraphs: list[str] = tpl["paragraphs"]
    expected_links = extract_markdown_links("\n\n".join(expected_paragraphs))

    soup = BeautifulSoup(html_text, "html.parser")
    p_tags = soup.find_all("p")
    min_total = len(expected_paragraphs) + min_body_paragraphs
    if len(p_tags) < min_total:
        errors.append(f"HTML must have at least {min_total} <p> blocks, found {len(p_tags)}.")
        return FooterValidationResult(False, errors, expected_links, [])

    footer_p_tags = p_tags[-len(expected_paragraphs) :]
    found_links: list[tuple[str, str]] = []
    for idx, (p_tag, exp_md) in enumerate(zip(footer_p_tags, expected_paragraphs)):
        expected_plain = MD_LINK_RE.sub(r"\1", exp_md)
        actual_plain = p_tag.get_text()
        if actual_plain != expected_plain:
            errors.append(
                f"Footer paragraph {idx + 1} plain text mismatch.\nExpected: {expected_plain}\nActual:   {actual_plain}"
            )
        for a_tag in p_tag.find_all("a"):
            found_links.append((a_tag.get_text(), (a_tag.get("href") or "").strip()))

    if found_links != expected_links:
        errors.append(f"HTML footer <a> links mismatch. Expected {expected_links}, found {found_links}.")

    return FooterValidationResult(len(errors) == 0, errors, expected_links, found_links)
