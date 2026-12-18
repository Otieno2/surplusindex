from __future__ import annotations

import json
from pathlib import Path

from scrapers.gsa_history import read_gsa_history, record_gsa_observations


def gsa_record(**overrides):
    record = {
        "auction_id": "GSA-100-7",
        "platform": "GSA Auctions",
        "title": "Government test lot",
        "source_url": "https://www.gsaauctions.gov/auctions/preview/100",
        "scraped_at": "2026-12-18T10:00:00+00:00",
        "auction_status": "Active",
        "current_bid": 125.0,
        "end_time": "2026-12-22",
        "reserve_amount": 150.0,
        "bid_increment": 5.0,
    }
    record.update(overrides)
    return record


def test_first_live_collection_records_initial_gsa_observation(tmp_path: Path) -> None:
    archive_path = tmp_path / "gsa_auction_history.json"

    archive, summary = record_gsa_observations(
        [gsa_record()],
        archive_path,
        collected_at="2026-12-18T10:01:00+00:00",
    )

    assert summary["status"] == "tracking"
    assert summary["tracked_auctions"] == 1
    assert summary["observation_count"] == 1
    assert summary["new_observations"] == 1
    observation = archive["auctions"][0]["observations"][0]
    assert observation["event_type"] == "initial"
    assert observation["current_bid"] == 125.0
    assert observation["auction_status"] == "Active"
    assert observation["currency"] == "USD"
    assert archive_path.exists()


def test_unchanged_collection_does_not_duplicate_observation(tmp_path: Path) -> None:
    archive_path = tmp_path / "gsa_auction_history.json"
    record_gsa_observations([gsa_record()], archive_path)

    second = gsa_record(scraped_at="2026-12-19T10:00:00+00:00")
    archive, summary = record_gsa_observations(
        [second],
        archive_path,
        collected_at="2026-12-19T10:01:00+00:00",
    )

    observations = archive["auctions"][0]["observations"]
    assert len(observations) == 1
    assert summary["new_observations"] == 0
    assert summary["observation_count"] == 1
    assert archive["auctions"][0]["last_seen_at"] == "2026-12-19T10:00:00+00:00"


def test_bid_and_status_changes_append_a_single_update_event(tmp_path: Path) -> None:
    archive_path = tmp_path / "gsa_auction_history.json"
    record_gsa_observations([gsa_record()], archive_path)

    changed = gsa_record(
        scraped_at="2026-12-19T10:00:00+00:00",
        current_bid=175.0,
        auction_status="Preview",
    )
    archive, summary = record_gsa_observations(
        [changed],
        archive_path,
        collected_at="2026-12-19T10:01:00+00:00",
    )

    observations = archive["auctions"][0]["observations"]
    assert len(observations) == 2
    assert observations[-1]["event_type"] == "update"
    assert observations[-1]["current_bid"] == 175.0
    assert observations[-1]["auction_status"] == "Preview"
    assert observations[-1]["changed_fields"] == ["auction_status", "current_bid"]
    assert summary["updated_auctions"] == 1
    assert summary["new_observations"] == 1


def test_non_gsa_records_and_records_without_ids_are_ignored(tmp_path: Path) -> None:
    archive_path = tmp_path / "gsa_auction_history.json"
    records = [
        gsa_record(auction_id=""),
        gsa_record(auction_id="PALLET-1", platform="Partner Feed"),
    ]

    archive, summary = record_gsa_observations(records, archive_path)

    assert archive["auctions"] == []
    assert summary["tracked_auctions"] == 0
    assert summary["new_observations"] == 0
    assert not archive_path.exists()


def test_reader_does_not_import_non_live_archives(tmp_path: Path) -> None:
    archive_path = tmp_path / "gsa_auction_history.json"
    archive_path.write_text(
        json.dumps({"version": 1, "source": "synthetic_demo", "auctions": []}),
        encoding="utf-8",
    )

    archive = read_gsa_history(archive_path)

    assert archive["source"] == "live"
    assert archive["auctions"] == []
