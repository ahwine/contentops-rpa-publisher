"""Adapter registry dispatching site publishing to Browser RPA, WordPress REST, or Generic REST."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from contentops_publisher.cms.adapters.browser_rpa import GenericBrowserRPAAdapter
from contentops_publisher.cms.adapters.rest_json_api import RestJsonApiAdapter
from contentops_publisher.cms.adapters.wordpress_rest import WordPressRestAdapter
from contentops_publisher.cms.base import BaseCMSAdapter, CMSPublishResult
from contentops_publisher.config import load_sites_config

_REGISTRY: dict[str, type[BaseCMSAdapter]] = {
    GenericBrowserRPAAdapter.adapter_type: GenericBrowserRPAAdapter,
    WordPressRestAdapter.adapter_type: WordPressRestAdapter,
    RestJsonApiAdapter.adapter_type: RestJsonApiAdapter,
}


def register_adapter(adapter_type: str, adapter_cls: type[BaseCMSAdapter]) -> None:
    _REGISTRY[adapter_type] = adapter_cls


def list_registered_adapters() -> list[str]:
    return sorted(_REGISTRY.keys())


def get_adapter(adapter_type: str, **init_kwargs: Any) -> BaseCMSAdapter:
    if adapter_type not in _REGISTRY:
        raise KeyError(
            f"Unknown CMS adapter '{adapter_type}'. Registered adapters: {list_registered_adapters()}"
        )
    return _REGISTRY[adapter_type](**init_kwargs)


def publish_articles_for_site(
    site_key: str,
    articles: list[dict[str, Any]],
    *,
    on_published: Callable[[dict[str, Any], CMSPublishResult], None] | None = None,
    target_date: tuple[int, int, int] | None = None,
    creds_path: Path | None = None,
    project_root: Path | None = None,
    adapter_instance: BaseCMSAdapter | None = None,
) -> list[CMSPublishResult]:
    cfg = load_sites_config(root=project_root)
    defaults = cfg.get("defaults") or {}
    site_cfg = cfg["sites"][site_key]
    adapter_type = site_cfg.get("adapter", GenericBrowserRPAAdapter.adapter_type)
    adapter = adapter_instance or get_adapter(adapter_type)
    return adapter.publish_batch(
        site_key,
        site_cfg,
        articles,
        defaults_cfg=defaults,
        on_published=on_published,
        target_date=target_date,
        creds_path=creds_path,
        project_root=project_root,
    )
