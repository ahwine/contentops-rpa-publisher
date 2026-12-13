"""Configurable Google Sheets reporting client with row rotation and locale-safe date writes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contentops_publisher.config import load_sheets_config
from contentops_publisher.sheets.auth import get_sheets_service


def interleave_rows_by_site_chunk(
    rows: list[list[str]],
    *,
    block_size: int = 3,
    site_order: tuple[str, ...] | list[str] = (),
    site_col_index: int = 2,
) -> list[list[str]]:
    buckets: dict[str, list[list[str]]] = {name: [] for name in site_order}
    for row in rows:
        site_name = row[site_col_index].strip() if len(row) > site_col_index else ""
        buckets.setdefault(site_name, []).append(row)

    ordered_keys = list(site_order) + [k for k in buckets if k not in site_order]
    output: list[list[str]] = []
    while any(buckets[k] for k in ordered_keys):
        for name in ordered_keys:
            if buckets[name]:
                output.extend(buckets[name][:block_size])
                del buckets[name][:block_size]
    return output


@dataclass(frozen=True)
class SheetInspection:
    spreadsheet_id: str
    target_sheet_name: str
    target_sheet_id: int
    headers: list[str]
    total_populated_rows: int
    next_empty_row: int
    recent_rows: list[list[str]]
    all_titles: list[tuple[str, str]]
    dropdowns: dict[str, list[str]]


class SheetsReportClient:
    def __init__(self, project_root: Path | None = None, service: Any | None = None) -> None:
        self.cfg = load_sheets_config(root=project_root)
        self.spreadsheet_id: str = self.cfg["spreadsheet_id"]
        self.tab_name: str = self.cfg["target_sheet_name"]
        self.header_row: int = int(self.cfg.get("header_row", 2))
        self.data_start_row: int = int(self.cfg.get("data_start_row", 3))
        self.data_start_col: str = self.cfg.get("data_start_col", "B")
        self.data_end_col: str = self.cfg.get("data_end_col", "F")
        self.date_write_mode: str = self.cfg.get("date_write_mode", "RAW_LITERAL")
        dropdowns = self.cfg.get("dropdowns") or {}
        self.allowed_sites = set(dropdowns.get("Site") or dropdowns.get("Company") or [])
        self.allowed_authors = set(dropdowns.get("Author") or [])
        self.service = service or get_sheets_service(project_root=project_root)

    def _verify_target_tab(self) -> int:
        meta = self.service.spreadsheets().get(
            spreadsheetId=self.spreadsheet_id,
            fields="sheets(properties(sheetId,title,gridProperties(rowCount)))",
        ).execute()
        for sheet in meta.get("sheets", []):
            props = sheet.get("properties", {})
            if props.get("title") == self.tab_name:
                return int(props["sheetId"])
        raise RuntimeError(f"Target tab '{self.tab_name}' not found in spreadsheet {self.spreadsheet_id}.")

    def inspect(self, recent_limit: int = 15) -> SheetInspection:
        sheet_id = self._verify_target_tab()
        resp = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"'{self.tab_name}'!A1:{self.data_end_col}",
            valueRenderOption="FORMATTED_VALUE",
        ).execute()
        values: list[list[str]] = resp.get("values", [])
        headers = values[self.header_row - 1] if len(values) >= self.header_row else []

        last_populated = self.data_start_row - 1
        all_titles: list[tuple[str, str]] = []
        populated_rows: list[list[str]] = []
        for row_idx, row in enumerate(values[self.data_start_row - 1 :], start=self.data_start_row):
            padded = [(row[i] if i < len(row) else "") for i in range(6)]
            data_cols = padded[1:6]
            if any(cell.strip() for cell in data_cols):
                last_populated = row_idx
                populated_rows.append(padded)
                title = data_cols[1].strip()
                site_label = data_cols[2].strip()
                if title:
                    all_titles.append((title, f"{self.tab_name} ({site_label}) row {row_idx}"))

        return SheetInspection(
            spreadsheet_id=self.spreadsheet_id,
            target_sheet_name=self.tab_name,
            target_sheet_id=sheet_id,
            headers=headers,
            total_populated_rows=len(populated_rows),
            next_empty_row=last_populated + 1,
            recent_rows=populated_rows[-recent_limit:],
            all_titles=all_titles,
            dropdowns=self.cfg.get("dropdowns") or {},
        )

    def validate_rows_payload(self, rows: list[list[str]]) -> None:
        for idx, row in enumerate(rows, start=1):
            if len(row) != 5:
                raise ValueError(f"Row {idx} must contain 5 columns (URL, Title, Site, Author, Date), got {len(row)}")
            link, title, site_name, author, date_str = row
            if not title.strip():
                raise ValueError(f"Row {idx}: Title cannot be empty")
            if self.allowed_sites and site_name not in self.allowed_sites:
                raise ValueError(f"Row {idx}: Site '{site_name}' not in {sorted(self.allowed_sites)}")
            if self.allowed_authors and author not in self.allowed_authors:
                raise ValueError(f"Row {idx}: Author '{author}' not in {sorted(self.allowed_authors)}")
            if len(date_str) != 10 or date_str[2] not in ("/", "-") or date_str[5] not in ("/", "-"):
                raise ValueError(f"Row {idx}: Date '{date_str}' must use DD/MM/YYYY or YYYY-MM-DD (10 chars)")
            if not link.startswith("http"):
                raise ValueError(f"Row {idx}: URL '{link}' must start with http(s)")

    def write_rows(self, rows: list[list[str]], dry_run: bool = False) -> dict[str, Any]:
        self.validate_rows_payload(rows)
        info = self.inspect(recent_limit=5)
        start_row = info.next_empty_row
        end_row = start_row + len(rows) - 1
        target_range = f"'{self.tab_name}'!{self.data_start_col}{start_row}:{self.data_end_col}{end_row}"

        existing_resp = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"'{self.tab_name}'!{self.data_start_col}{self.data_start_row}:{self.data_end_col}{max(self.data_start_row, start_row - 1)}",
            valueRenderOption="FORMATTED_VALUE",
        ).execute()
        existing_keys = {
            (
                (r[1].strip().lower() if len(r) > 1 else ""),
                (r[2].strip() if len(r) > 2 else ""),
                (r[4].strip() if len(r) > 4 else ""),
            )
            for r in existing_resp.get("values", [])
        }
        for row in rows:
            key = (row[1].strip().lower(), row[2].strip(), row[4].strip())
            if key in existing_keys:
                raise RuntimeError(f"Duplicate row prevented in '{self.tab_name}': {key}")

        if dry_run:
            return {
                "dry_run": True,
                "target_range": target_range,
                "rows_count": len(rows),
                "rows": rows,
            }

        self.service.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id,
            range=target_range,
            valueInputOption="USER_ENTERED",
            body={"values": rows},
        ).execute()

        # Prevent en_US spreadsheets from flipping DD/MM/YYYY into MM/DD/YYYY dates.
        if self.date_write_mode == "RAW_LITERAL":
            date_range = f"'{self.tab_name}'!{self.data_end_col}{start_row}:{self.data_end_col}{end_row}"
            self.service.spreadsheets().values().update(
                spreadsheetId=self.spreadsheet_id,
                range=date_range,
                valueInputOption="RAW",
                body={"values": [[r[4]] for r in rows]},
            ).execute()

        verify_resp = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=target_range,
            valueRenderOption="FORMATTED_VALUE",
        ).execute()
        written_rows = verify_resp.get("values", [])
        if len(written_rows) != len(rows):
            raise RuntimeError(
                f"Read-back verification failed: expected {len(rows)} rows at {target_range}, got {len(written_rows)}"
            )
        return {
            "dry_run": False,
            "target_range": target_range,
            "rows_count": len(written_rows),
            "written_rows": written_rows,
        }
