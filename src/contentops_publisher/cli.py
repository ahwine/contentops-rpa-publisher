"""Command-line interface for multi-CMS validation, publishing, live checks, and reporting."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from contentops_publisher.cms.base import CMSPublishResult
from contentops_publisher.cms.registry import get_adapter, list_registered_adapters, publish_articles_for_site
from contentops_publisher.config import format_report_date, load_sheets_config, load_sites_config, now_local
from contentops_publisher.history.store import HistoryStore
from contentops_publisher.research.archive_crawler import discover_site_pages
from contentops_publisher.sheets.client import SheetsReportClient, interleave_rows_by_site_chunk
from contentops_publisher.validation.footer_guard import verify_footer_checksum
from contentops_publisher.validation.link_checker import check_all_seo_footer_urls
from contentops_publisher.validation.live_verifier import verify_published_entries
from contentops_publisher.validation.structure_checker import validate_article_bundle


def cmd_list_sites(_args: argparse.Namespace) -> int:
    cfg = load_sites_config()
    rows = [
        {
            "site_key": key,
            "report_name": val.get("report_name", key),
            "domain": val.get("domain"),
            "adapter": val.get("adapter", "generic_browser_rpa"),
            "languages": val.get("languages", ["en"]),
        }
        for key, val in cfg.get("sites", {}).items()
    ]
    print(json.dumps({"registered_adapters": list_registered_adapters(), "sites": rows}, indent=2))
    return 0


def cmd_preflight(args: argparse.Namespace) -> int:
    now = now_local()
    print(f"Local time: {now.isoformat()} (Report date: {format_report_date(now)})")
    ok_sum, sum_msg = verify_footer_checksum()
    print(f"SEO footer SHA-256: {'OK' if ok_sum else 'FAIL'} ({sum_msg})")
    if not ok_sum:
        return 1

    if args.skip_http:
        return 0

    print("Checking configured SEO footer URLs...")
    results = check_all_seo_footer_urls(delay_seconds=0.8)
    failed = [r for r in results if not r.ok]
    for r in results:
        status = f"OK ({r.status_code})" if r.ok else f"FAIL ({r.error})"
        print(f"  - {r.url} -> {status} [anchors: {', '.join(r.anchor_texts[:2])}]")

    if failed:
        print(f"\nERROR: {len(failed)} SEO footer URL(s) failed reachability checks.")
        return 2
    return 0


def cmd_inspect_sheet(args: argparse.Namespace) -> int:
    client = SheetsReportClient()
    info = client.inspect(recent_limit=args.limit)
    print(
        json.dumps(
            {
                "spreadsheet_id": info.spreadsheet_id,
                "target_sheet_name": info.target_sheet_name,
                "target_sheet_id": info.target_sheet_id,
                "headers": info.headers,
                "total_populated_rows": info.total_populated_rows,
                "next_empty_row": info.next_empty_row,
                "recent_rows": info.recent_rows,
                "dropdowns": info.dropdowns,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_inspect_cms(args: argparse.Namespace) -> int:
    sites = load_sites_config()["sites"]
    if args.site not in sites:
        print(f"Unknown site '{args.site}'. Available: {sorted(sites.keys())}", file=sys.stderr)
        return 2
    site_cfg = sites[args.site]
    adapter = get_adapter(site_cfg.get("adapter", "generic_browser_rpa"))
    info = adapter.inspect_target(args.site, site_cfg)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_crawl(args: argparse.Namespace) -> int:
    pages = discover_site_pages(args.site, max_pages=args.max_pages)
    payload = [
        {
            "url": p.url,
            "title": p.title,
            "headings": p.headings[:8],
            "image_count": len(p.image_urls),
            "sample_images": p.image_urls[:5],
        }
        for p in pages
    ]
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_validate_batch(args: argparse.Namespace) -> int:
    batch_file = Path(args.batch_json)
    data = json.loads(batch_file.read_text(encoding="utf-8"))
    all_ok = True
    for art in data.get("articles", []):
        skey = art.get("site_key") or art.get("company_key")
        res = validate_article_bundle(art)
        print(f"[{skey}] {art['slug']}: {'PASS' if res.ok else 'FAIL'} words={res.word_counts}")
        for w in res.warnings:
            print(f"  WARN: {w}")
        for e in res.errors:
            print(f"  ERR:  {e}")
            all_ok = False
    return 0 if all_ok else 1


def cmd_publish_batch(args: argparse.Namespace) -> int:
    batch_path = Path(args.batch_json)
    results_path = Path(args.results_json)
    batch = json.loads(batch_path.read_text(encoding="utf-8"))
    sites_cfg = load_sites_config()["sites"]
    store = HistoryStore()

    existing: list[dict[str, Any]] = (
        json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else []
    )
    done_slugs = {r["slug"] for r in existing}
    target_sites = args.sites or list(dict.fromkeys(a.get("site_key") or a["company_key"] for a in batch["articles"]))

    target_date: tuple[int, int, int] | None = None
    if args.date:
        parts = [int(p) for p in args.date.split("-")]
        target_date = (parts[0], parts[1], parts[2])

    batch_date = batch["batch_date"]
    author = batch["author"]

    for idx, site_key in enumerate(target_sites):
        site = sites_cfg[site_key]
        report_site_name = site.get("report_name", site_key)
        langs = site.get("languages", ["en"])
        report_lang = site.get("report_title_language", langs[0])

        pending = [
            art
            for art in batch["articles"]
            if (art.get("site_key") or art.get("company_key")) == site_key and art["slug"] not in done_slugs
        ]
        if not pending:
            continue
        if idx > 0:
            time.sleep(5)

        def on_published(art: dict[str, Any], res: CMSPublishResult) -> None:
            vers = art["versions"]
            titles_by_lang = {lg: vers[lg]["title"] for lg in vers}
            report_title = vers[report_lang]["title"]
            history_id = store.record_article(
                batch_date=batch_date,
                site_key=site_key,
                report_site_name=report_site_name,
                titles_by_lang=titles_by_lang,
                report_title=report_title,
                topic_angle=art.get("topic_angle", report_title),
                keywords=art.get("keywords", []),
                source_urls=art.get("source_urls", []),
                image_url=art.get("image_url"),
                image_source_page=art.get("image_source_page"),
                author=author,
                status="cms_posted",
                cms_article_id=res.article_id,
                cms_url=res.created_url,
            )
            entry = {
                "slug": art["slug"],
                "site_key": site_key,
                "report_site_name": report_site_name,
                "batch_date": batch_date,
                "author": author,
                "titles_by_lang": titles_by_lang,
                "report_title": report_title,
                "article_id": res.article_id,
                "created_url": res.created_url,
                "adapter_type": res.adapter_type,
                "history_id": history_id,
            }
            existing.append(entry)
            results_path.parent.mkdir(parents=True, exist_ok=True)
            results_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
            done_slugs.add(art["slug"])
            print(f"SAVED [{len(existing)}] {art['slug']} -> id={res.article_id} url={res.created_url}", flush=True)

        publish_articles_for_site(
            site_key,
            pending,
            on_published=on_published,
            target_date=target_date,
        )

    return 0


def cmd_verify_live(args: argparse.Namespace) -> int:
    entries = json.loads(Path(args.results_json).read_text(encoding="utf-8"))
    checks = verify_published_entries(entries, delay_seconds=args.delay)
    failures = [c for c in checks if not c.ok]
    for c in checks:
        state = "OK" if c.ok else f"FAIL ({c.error})"
        print(f"{state} [{c.slug}][{c.lang}] {c.url}")
    print(f"\nVerified {len(checks)} live views: {len(checks) - len(failures)} passed, {len(failures)} failed.")
    return 0 if not failures else 1


def cmd_report_sheets(args: argparse.Namespace) -> int:
    entries = json.loads(Path(args.results_json).read_text(encoding="utf-8"))
    sheets_cfg = load_sheets_config()
    block_size = int(sheets_cfg.get("site_rotation_block_size", 3))
    site_order = sheets_cfg.get("site_rotation_order") or []

    raw_rows: list[list[str]] = []
    history_ids: list[int] = []
    for e in entries:
        raw_rows.append(
            [
                e["created_url"],
                e["report_title"],
                e["report_site_name"],
                e.get("author", sheets_cfg.get("default_author", "EDITOR")),
                args.date or e["batch_date"],
            ]
        )
        if e.get("history_id") is not None:
            history_ids.append(int(e["history_id"]))

    rotated = interleave_rows_by_site_chunk(raw_rows, block_size=block_size, site_order=site_order)
    client = SheetsReportClient()
    res = client.write_rows(rotated, dry_run=not args.write)
    print(json.dumps(res, indent=2, ensure_ascii=False))

    if args.write and history_ids:
        store = HistoryStore()
        for hid in history_ids:
            store.update_status(hid, status="reported")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contentops-pub",
        description="Human-in-the-loop multi-CMS blog validation, publishing, and Google Sheets reporting CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sites = sub.add_parser("list-sites", help="List configured sites and registered CMS adapters")
    p_sites.set_defaults(func=cmd_list_sites)

    p_pre = sub.add_parser("preflight", help="Check local clock, SEO footer SHA-256 checksum, and footer URLs")
    p_pre.add_argument("--skip-http", action="store_true", help="Verify checksum offline without HTTP requests")
    p_pre.set_defaults(func=cmd_preflight)

    p_sheet = sub.add_parser("inspect-sheet", help="Read-only inspection of the configured Google Sheet tab")
    p_sheet.add_argument("--limit", type=int, default=15)
    p_sheet.set_defaults(func=cmd_inspect_sheet)

    p_cms = sub.add_parser("inspect-cms", help="Read-only inspection of a configured site's CMS target")
    p_cms.add_argument("--site", required=True)
    p_cms.set_defaults(func=cmd_inspect_cms)

    p_crawl = sub.add_parser("crawl", help="Politely crawl official site pages and candidate images")
    p_crawl.add_argument("--site", required=True)
    p_crawl.add_argument("--max-pages", type=int, default=10)
    p_crawl.set_defaults(func=cmd_crawl)

    p_val = sub.add_parser("validate-batch", help="Validate a batch JSON manifest against site and image rules")
    p_val.add_argument("batch_json")
    p_val.set_defaults(func=cmd_validate_batch)

    p_pub = sub.add_parser("publish-batch", help="Publish validated articles sequentially with incremental saves")
    p_pub.add_argument("batch_json")
    p_pub.add_argument("--results-json", default="batches/cms_results.json")
    p_pub.add_argument("--sites", nargs="+", help="Optional subset/order of site keys to publish")
    p_pub.add_argument("--date", help="Optional target date override in YYYY-MM-DD format")
    p_pub.set_defaults(func=cmd_publish_batch)

    p_ver = sub.add_parser("verify-live", help="Verify HTTP 200 and SEO footer links on published URLs")
    p_ver.add_argument("results_json")
    p_ver.add_argument("--delay", type=float, default=0.5)
    p_ver.set_defaults(func=cmd_verify_live)

    p_rep = sub.add_parser("report-sheets", help="Rotate and write published entries to Google Sheets")
    p_rep.add_argument("results_json")
    p_rep.add_argument("--write", action="store_true", help="Commit rows to Google Sheets (default is dry-run)")
    p_rep.add_argument("--date", help="Optional report date string override (e.g. DD/MM/YYYY)")
    p_rep.set_defaults(func=cmd_report_sheets)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
