from unittest.mock import MagicMock

import pytest

from contentops_publisher.sheets.client import SheetsReportClient, interleave_rows_by_site_chunk


def test_interleave_rows_rotates_every_three_per_site():
    order = ("Acme Industrial", "Nordic Materials", "Aurora Machinery")
    raw = []
    for site in ("Aurora Machinery", "Acme Industrial", "Nordic Materials"):
        for i in range(1, 7):
            raw.append([f"https://example.com/{i}", f"{site} Title {i}", site, "EDITOR_A", "14/12/2026"])

    rotated = interleave_rows_by_site_chunk(raw, block_size=3, site_order=order)
    assert len(rotated) == 18
    assert [r[2] for r in rotated[0:3]] == ["Acme Industrial"] * 3
    assert [r[2] for r in rotated[3:6]] == ["Nordic Materials"] * 3
    assert [r[2] for r in rotated[6:9]] == ["Aurora Machinery"] * 3
    assert [r[2] for r in rotated[9:12]] == ["Acme Industrial"] * 3


def test_sheets_client_enforces_dropdowns_and_raw_literal_dates():
    mock_service = MagicMock()
    spreadsheets = mock_service.spreadsheets.return_value
    spreadsheets.get.return_value.execute.return_value = {
        "sheets": [{"properties": {"sheetId": 0, "title": "Editorial Log"}}]
    }

    sample_rows = [
        ["https://acme-industrial.example.com/en/blog/detail/id/10", "Packaging Tolerance Guide", "Acme Industrial", "EDITOR_A", "09/12/2026"],
        ["https://nordic-materials.example.com/?p=22", "Acoustic Roof Sheet Overview", "Nordic Materials", "EDITOR_A", "09/12/2026"],
    ]

    values_api = spreadsheets.values.return_value
    values_api.get.return_value.execute.side_effect = [
        {"values": [["No", "URL", "Title", "Site", "Author", "Date"], ["", "", "", "", "", ""]]},
        {"values": []},
        {"values": sample_rows},
    ]

    client = SheetsReportClient(service=mock_service)
    res = client.write_rows(sample_rows, dry_run=False)
    assert res["target_range"] == "'Editorial Log'!B3:F4"
    assert res["rows_count"] == 2

    update_calls = values_api.update.call_args_list
    assert len(update_calls) == 2
    assert update_calls[0].kwargs["valueInputOption"] == "USER_ENTERED"
    assert update_calls[1].kwargs["valueInputOption"] == "RAW"
    assert update_calls[1].kwargs["range"] == "'Editorial Log'!F3:F4"
    assert update_calls[1].kwargs["body"] == {"values": [["09/12/2026"], ["09/12/2026"]]}

    with pytest.raises(ValueError, match="not in"):
        client.validate_rows_payload(
            [["https://example.com/1", "Bad Site Row", "Unknown Corp", "EDITOR_A", "09/12/2026"]]
        )
