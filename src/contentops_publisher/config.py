"""Project paths, YAML/JSON configuration loaders, and timezone helpers."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

DEFAULT_TZ = ZoneInfo("Asia/Jakarta")


def get_project_root() -> Path:
    env_root = os.environ.get("CONTENTOPS_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def get_timezone(tz_name: str | None = None) -> ZoneInfo:
    if tz_name:
        return ZoneInfo(tz_name)
    env_tz = os.environ.get("CONTENTOPS_TIMEZONE")
    return ZoneInfo(env_tz) if env_tz else DEFAULT_TZ


def now_local(tz_name: str | None = None) -> datetime:
    return datetime.now(get_timezone(tz_name))


def format_report_date(dt: datetime | None = None, fmt: str = "%d/%m/%Y", tz_name: str | None = None) -> str:
    tz = get_timezone(tz_name)
    target = dt or datetime.now(tz)
    if target.tzinfo is None:
        target = target.replace(tzinfo=tz)
    else:
        target = target.astimezone(tz)
    return target.strftime(fmt)


def resolve_config_file(primary_rel: str, fallback_rel: str | None = None, root: Path | None = None) -> Path:
    base = root or get_project_root()
    primary = base / primary_rel
    if primary.exists():
        return primary
    if fallback_rel:
        fallback = base / fallback_rel
        if fallback.exists():
            return fallback
    raise FileNotFoundError(f"Configuration file not found: {primary}")


def load_yaml_config(primary_rel: str, fallback_rel: str | None = None, root: Path | None = None) -> dict[str, Any]:
    path = resolve_config_file(primary_rel, fallback_rel=fallback_rel, root=root)
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return data


def load_sites_config(root: Path | None = None) -> dict[str, Any]:
    return load_yaml_config("config/sites.yaml", fallback_rel="config/sites.example.yaml", root=root)


def load_sheets_config(root: Path | None = None) -> dict[str, Any]:
    return load_yaml_config("config/sheets_config.yaml", fallback_rel="config/sheets_config.example.yaml", root=root)


def load_seo_footers(root: Path | None = None) -> tuple[dict[str, Any], Path, Path]:
    base = root or get_project_root()
    live_json = base / "templates" / "seo_footers.json"
    live_sha = base / "templates" / "seo_footers_checksums.sha256"
    if live_json.exists() and live_sha.exists():
        return json.loads(live_json.read_text(encoding="utf-8")), live_json, live_sha

    ex_json = base / "templates" / "seo_footers.example.json"
    ex_sha = base / "templates" / "seo_footers.example.sha256"
    if ex_json.exists() and ex_sha.exists():
        return json.loads(ex_json.read_text(encoding="utf-8")), ex_json, ex_sha

    raise FileNotFoundError("Missing SEO footer template and SHA-256 checksum files in templates/")
