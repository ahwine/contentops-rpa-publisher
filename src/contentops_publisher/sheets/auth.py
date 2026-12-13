"""Google Sheets API v4 authentication loading Service Account credentials outside the repository."""

from __future__ import annotations

import os
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build

from contentops_publisher.config import load_sheets_config

SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def resolve_credentials_path(project_root: Path | None = None) -> Path:
    cfg = load_sheets_config(root=project_root)
    env_name = cfg.get("credentials_env_var", "CONTENTOPS_GOOGLE_CREDS")
    raw = os.environ.get(env_name) or cfg.get(
        "credentials_default_path",
        "~/.config/contentops-publisher/service_account.json",
    )
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(
            f"Google Service Account JSON not found at {path}. Place it there or set {env_name}."
        )
    return path


def get_sheets_service(project_root: Path | None = None):
    creds_path = resolve_credentials_path(project_root=project_root)
    creds = service_account.Credentials.from_service_account_file(str(creds_path), scopes=SHEETS_SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)
