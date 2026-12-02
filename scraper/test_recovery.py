"""Recovery contracts: no successful refresh from empty, stale or invalid data."""
import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import scraper as core
import bulletin_source as archive


PROVENANCE = dict(repository=archive.REPO, commit="a" * 40, dataset_url="https://example.test/data.json",
                  sha256="b" * 64, retrieved_at="2026-12-01T12:00:00+00:00")


def rows_for(month="2026-12"):
    return [dict(bulletin=month, chart=chart, kind=archive.CATEGORY_KIND[category],
                 category=category, country=country, status="date", date="2022-12-15")
            for chart in archive.CHARTS for category in archive.CATEGORY_NAME
            if category != "EB5_UNRESERVED_I5_R5" for country in archive.COUNTRIES]


def test_complete_archive_and_aliases():
    rows = rows_for()
    for row in rows:
        if row["category"] == "EB5_UNRESERVED":
            row["category"] = "EB5_UNRESERVED_I5_R5"
    data = archive.convert_rows(rows, "2026-12", PROVENANCE)
    assert len(data["chart_a"]) == len(data["chart_b"]) == 75
    assert data["final_action"]["EB4"]["China"] == "2022-12-15"
    assert "/2027/" in data["url"]
    assert data["notices_available"] is False
    assert data["source"]["type"] == "community_archive"


def test_december_archive_matches_all_official_pdf_cells():
    fixtures = Path(__file__).parent / "fixtures"
    rows = json.loads((fixtures / "archive-2026-12.json").read_text(encoding="utf-8"))
    expected = json.loads((fixtures / "2026-12-expected.json").read_text(encoding="utf-8"))
    data = archive.convert_rows(rows, "2026-12", PROVENANCE)
    for chart in ("final_action", "filing"):
        assert set(data[chart]) == set(expected[chart])
        for category, values in expected[chart].items():
            assert [data[chart][category][country] for country in expected["countries"]] == values


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "unknown", "bad_date", "kind", "inconsistent_status"])
def test_bad_archive_rejected(mutation):
    rows = rows_for()
    if mutation == "missing": rows.pop()
    if mutation == "duplicate": rows.append(copy.deepcopy(rows[0]))
    if mutation == "unknown": rows[0]["category"] = "EB999"
    if mutation == "bad_date": rows[0]["date"] = "2026-02-30"
    if mutation == "kind": rows[0]["kind"] = "family"
    if mutation == "inconsistent_status": rows[0]["status"] = "current"
    with pytest.raises(ValueError): archive.convert_rows(rows, "2026-12", PROVENANCE)


def test_current_and_unavailable_preserved():
    rows = rows_for()
    rows[0].update(status="current", date="")
    rows[1].update(status="unavailable", date="")
    data = archive.convert_rows(rows, "2026-12", PROVENANCE)
    assert data["chart_a"][0]["cutoff_date"] == "Current"
    assert data["chart_a"][1]["cutoff_date"] is None


def test_empty_official_page_rejected(monkeypatch):
    response = Mock(text="<html><h1>Access denied</h1></html>")
    monkeypatch.setattr(core.requests, "get", Mock(return_value=response))
    with pytest.raises(ValueError): core.get_bulletin_urls()
    with pytest.raises(ValueError):
        core.parse_bulletin_page("https://travel.state.gov/visa-bulletin-for-december-2026.html")


def test_total_source_failure_preserves_snapshot(tmp_path, monkeypatch):
    (tmp_path / "index.json").write_text('{"bulletins":[],"updated_at":"old"}')
    before = (tmp_path / "index.json").read_bytes()
    monkeypatch.setattr(core, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core, "get_bulletin_urls", Mock(side_effect=requests.HTTPError("403")))
    monkeypatch.setattr(archive, "fetch_archived_bulletins", Mock(side_effect=RuntimeError("offline")))
    assert core.main(["--data-dir", str(tmp_path), "--no-notify"]) == 2
    assert (tmp_path / "index.json").read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.json"]


def test_valid_recovery_repeat_and_no_mail(tmp_path, monkeypatch):
    import notifier
    monkeypatch.setattr(core, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core, "get_bulletin_urls", Mock(side_effect=requests.HTTPError("403")))
    data = archive.convert_rows(rows_for(), "2026-12", PROVENANCE)
    monkeypatch.setattr(archive, "fetch_archived_bulletins", Mock(return_value=[data]))
    notify = Mock()
    monkeypatch.setattr(notifier, "notify_new_bulletin", notify)
    args = ["--data-dir", str(tmp_path), "--no-notify"]
    assert core.main(args) == 0
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert core.main(args) == 0
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    notify.assert_not_called()


def test_partial_batch_parse_failure_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA_DIR", str(tmp_path))
    good = archive.convert_rows(rows_for(), "2026-12", PROVENANCE)
    monkeypatch.setattr(core, "get_bulletin_urls", Mock(return_value=[{"url":"one"}, {"url":"two"}]))
    monkeypatch.setattr(core, "parse_bulletin_page", Mock(side_effect=[good, ValueError("missing table")]))
    assert core.main(["--data-dir", str(tmp_path), "--official-only", "--no-notify", "--history", "2"]) == 2
    assert list(tmp_path.iterdir()) == []


def test_atomic_replace_failure_preserves_old_file(tmp_path, monkeypatch):
    path = tmp_path / "test.json"
    path.write_text("old")
    monkeypatch.setattr(core.os, "replace", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError): core.atomic_json(str(path), {"new":True})
    assert path.read_text() == "old"
    assert list(tmp_path.iterdir()) == [path]


def test_invalid_official_date_rejected():
    data = archive.convert_rows(rows_for(), "2026-12", PROVENANCE)
    data["chart_a"][0]["cutoff_date"] = "2026-02-30"
    with pytest.raises(ValueError): core.validate_bulletin(data)


def test_stale_archive_fails(monkeypatch):
    monkeypatch.setattr(archive, "_resolve_commit", Mock(return_value="a"*40))
    monkeypatch.setattr(archive, "_download", Mock(return_value=json.dumps(rows_for("2000-01")).encode()))
    with pytest.raises(RuntimeError, match="stale"): archive.fetch_archived_bulletins(1)


def test_download_limit_closes_response(monkeypatch):
    response = Mock(headers={"Content-Length":str(archive.MAX_BYTES+1)})
    monkeypatch.setattr(archive, "_get", Mock(return_value=response))
    with pytest.raises(RuntimeError, match="exceeds"): archive._download("https://example.test/data")
    response.close.assert_called_once()
