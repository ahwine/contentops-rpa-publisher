"""Shared types, create-only URL guardrails, and base adapter contract for CMS publishing."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_FORBIDDEN_SEGMENTS = (
    "edit",
    "delete",
    "remove",
    "destroy",
    "trash",
    "purge",
    "drop",
    "users",
    "user",
    "settings",
    "setting",
    "plugins",
)


@dataclass(frozen=True)
class CMSPublishResult:
    site_key: str
    adapter_type: str
    created_url: str | None
    article_id: str | None
    submitted_at: str
    post_submit_location: str
    notes: str


def assert_create_only_url(
    url: str,
    allowed_domain: str,
    forbidden_segments: tuple[str, ...] = DEFAULT_FORBIDDEN_SEGMENTS,
) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    clean_domain = allowed_domain.lower().strip()
    if not host or (host != clean_domain and not host.endswith("." + clean_domain)):
        raise RuntimeError(f"Navigation blocked: '{url}' is outside allowed domain '{allowed_domain}'")

    segments = [seg.lower() for seg in parsed.path.split("/") if seg]
    for seg in segments:
        if seg in forbidden_segments:
            raise RuntimeError(f"Create-only guardrail blocked forbidden path segment '{seg}' in '{url}'")


def extract_json_path(payload: Any, dotted_path: str) -> Any:
    cur = payload
    for part in dotted_path.split("."):
        if not part:
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def assign_json_path(target: dict[str, Any], dotted_path: str, value: Any) -> None:
    parts = [p for p in dotted_path.split(".") if p]
    cur = target
    for key in parts[:-1]:
        nxt = cur.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[key] = nxt
        cur = nxt
    if parts:
        cur[parts[-1]] = value


class BaseCMSAdapter(ABC):
    adapter_type: str = "base"

    @abstractmethod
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
        raise NotImplementedError

    def inspect_target(
        self,
        site_key: str,
        site_cfg: dict[str, Any],
        *,
        creds_path: Path | None = None,
    ) -> dict[str, Any]:
        return {
            "site_key": site_key,
            "adapter_type": self.adapter_type,
            "domain": site_cfg.get("domain"),
            "notes": "Read-only DOM inspection is supported by generic_browser_rpa.",
        }
