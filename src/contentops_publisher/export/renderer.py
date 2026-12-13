"""Export validated articles into Markdown, CMS HTML fragments, and standalone HTML previews."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from contentops_publisher.config import load_sites_config
from contentops_publisher.validation.footer_guard import render_article_html, render_article_markdown


def export_article_files(
    article: dict[str, Any],
    out_dir: Path,
    project_root: Path | None = None,
) -> dict[str, dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    site_key = article.get("site_key") or article["company_key"]
    site = load_sites_config(root=project_root)["sites"][site_key]
    footer_keys: dict[str, str] = site.get("footer_keys") or {}
    slug = article["slug"]
    outputs: dict[str, dict[str, str]] = {}

    for lang in site.get("languages", ["en"]):
        ver = article["versions"][lang]
        title = ver["title"].strip()
        paras = [p.strip() for p in ver["body_paragraphs"]]
        fkey = footer_keys.get(lang)

        md_text = render_article_markdown(title, paras, fkey, project_root=project_root)
        html_body = render_article_html(paras, fkey, project_root=project_root)
        preview_html = (
            f'<!DOCTYPE html>\n<html lang="{html.escape(lang)}">\n<head>\n'
            '<meta charset="utf-8">\n'
            f"<title>{html.escape(title)}</title>\n"
            "<style>body{font-family:sans-serif;max-width:760px;margin:40px auto;line-height:1.6;padding:0 16px;}h1{font-size:1.5rem;}</style>\n"
            "</head>\n<body>\n"
            f"<h1>{html.escape(title)}</h1>\n"
            f"{html_body}\n"
            "</body>\n</html>\n"
        )

        md_path = out_dir / f"{slug}.{lang}.md"
        html_fragment_path = out_dir / f"{slug}.{lang}.cms.html"
        preview_path = out_dir / f"{slug}.{lang}.preview.html"

        md_path.write_text(md_text, encoding="utf-8")
        html_fragment_path.write_text(html_body + "\n", encoding="utf-8")
        preview_path.write_text(preview_html, encoding="utf-8")

        outputs[lang] = {
            "markdown": str(md_path),
            "cms_html": str(html_fragment_path),
            "preview_html": str(preview_path),
        }

    return outputs


def write_batch_manifest(batch_data: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(batch_data, indent=2, ensure_ascii=False), encoding="utf-8")
