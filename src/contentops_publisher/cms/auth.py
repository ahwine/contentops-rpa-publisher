"""External CMS credential loader keeping passwords and tokens outside the repository."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CMS_CREDS_PATH = Path("~/.config/contentops-publisher/credentials.json")


@dataclass(frozen=True)
class CMSCredential:
    site_key: str
    auth_type: str
    admin_login_url: str = ""
    blog_section_url: str = ""
    username_or_email: str = ""
    password: str = ""
    api_token: str = ""
    auth_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    default_category: str = ""
    publish_status: str = "publish"
    notes: str = ""

    def __repr__(self) -> str:
        return (
            f"CMSCredential(site_key={self.site_key!r}, auth_type={self.auth_type!r}, "
            f"admin_login_url={self.admin_login_url!r}, "
            f"username_or_email={self.username_or_email!r}, secret='***')"
        )


def _env_override(site_key: str, field: str) -> str | None:
    prefix = f"CONTENTOPS_SITE_{site_key.upper().replace('-', '_')}_"
    return os.environ.get(prefix + field.upper())


def load_cms_credentials(site_key: str, creds_path: Path | None = None) -> CMSCredential:
    raw_path = (
        str(creds_path)
        if creds_path
        else (os.environ.get("CONTENTOPS_CREDENTIALS_PATH") or str(DEFAULT_CMS_CREDS_PATH))
    )
    path = Path(raw_path).expanduser().resolve()

    entry: dict[str, Any] = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if site_key in data and isinstance(data[site_key], dict):
            entry = dict(data[site_key])

    auth_type = (_env_override(site_key, "auth_type") or entry.get("auth_type") or "browser_session").strip()
    login_url = (_env_override(site_key, "admin_login_url") or entry.get("admin_login_url") or "").strip()
    user = (_env_override(site_key, "username") or entry.get("username_or_email") or "").strip()
    pw = _env_override(site_key, "password") or entry.get("password") or entry.get("app_password") or ""
    token = _env_override(site_key, "token") or entry.get("api_token") or entry.get("api_key") or ""

    if auth_type == "browser_session" and (not login_url or not user or not pw):
        raise ValueError(
            f"Incomplete browser_session credentials for '{site_key}' (checked {path} and CONTENTOPS_SITE_* env vars): "
            "admin_login_url, username_or_email, and password are required."
        )
    if auth_type == "basic_auth" and (not user or not pw):
        raise ValueError(
            f"Incomplete basic_auth credentials for '{site_key}' (checked {path} and CONTENTOPS_SITE_* env vars): "
            "username_or_email and password/app_password are required."
        )
    if auth_type == "bearer_token" and not token:
        raise ValueError(
            f"Incomplete bearer_token credentials for '{site_key}' (checked {path} and CONTENTOPS_SITE_* env vars): "
            "api_token or api_key is required."
        )

    return CMSCredential(
        site_key=site_key,
        auth_type=auth_type,
        admin_login_url=login_url,
        blog_section_url=(entry.get("blog_section_url") or "").strip(),
        username_or_email=user,
        password=pw,
        api_token=token,
        auth_header=(entry.get("auth_header") or "Authorization").strip(),
        auth_scheme=(entry.get("auth_scheme") or "Bearer").strip(),
        default_category=(entry.get("default_category") or "").strip(),
        publish_status=(entry.get("publish_status") or "publish").strip(),
        notes=(entry.get("notes") or "").strip(),
    )
