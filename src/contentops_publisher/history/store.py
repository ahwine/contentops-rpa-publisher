"""Local SQLite store tracking drafted, published, and reported articles."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from contentops_publisher.config import get_project_root, now_local

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_date TEXT NOT NULL,
    site_key TEXT NOT NULL,
    report_site_name TEXT NOT NULL,
    titles_json TEXT NOT NULL,
    report_title TEXT NOT NULL,
    topic_angle TEXT NOT NULL,
    keywords TEXT NOT NULL,
    source_urls TEXT NOT NULL,
    image_url TEXT,
    image_source_page TEXT,
    cms_article_id TEXT,
    cms_url TEXT,
    author TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class HistoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_project_root() / "data" / "history.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def record_article(
        self,
        *,
        batch_date: str,
        site_key: str,
        report_site_name: str,
        titles_by_lang: dict[str, str],
        report_title: str,
        topic_angle: str,
        keywords: list[str],
        source_urls: list[str],
        image_url: str | None,
        image_source_page: str | None,
        author: str,
        status: str = "drafted",
        cms_article_id: str | None = None,
        cms_url: str | None = None,
    ) -> int:
        now_iso = now_local().isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO articles (
                    batch_date, site_key, report_site_name,
                    titles_json, report_title,
                    topic_angle, keywords, source_urls,
                    image_url, image_source_page,
                    cms_article_id, cms_url, author, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_date,
                    site_key,
                    report_site_name,
                    json.dumps(titles_by_lang, ensure_ascii=False),
                    report_title,
                    topic_angle,
                    json.dumps(keywords, ensure_ascii=False),
                    json.dumps(source_urls, ensure_ascii=False),
                    image_url,
                    image_source_page,
                    cms_article_id,
                    cms_url,
                    author,
                    status,
                    now_iso,
                ),
            )
            return int(cur.lastrowid)

    def update_status(
        self,
        record_id: int,
        *,
        status: str,
        cms_article_id: str | None = None,
        cms_url: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET status = ?,
                    cms_article_id = COALESCE(?, cms_article_id),
                    cms_url = COALESCE(?, cms_url)
                WHERE id = ?
                """,
                (status, cms_article_id, cms_url, record_id),
            )

    def list_articles(self, site_key: str | None = None) -> list[dict[str, Any]]:
        # Keep drafted and cancelled items in dedup queries so rejected angles are not recycled.
        query = "SELECT * FROM articles"
        params: tuple[Any, ...] = ()
        if site_key:
            query += " WHERE site_key = ?"
            params = (site_key,)
        query += " ORDER BY id DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["titles_by_lang"] = json.loads(item.pop("titles_json") or "{}")
            item["keywords"] = json.loads(item["keywords"] or "[]")
            item["source_urls"] = json.loads(item["source_urls"] or "[]")
            results.append(item)
        return results
