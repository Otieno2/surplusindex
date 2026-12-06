from pathlib import Path

import main as app
from generators.site_generator import SiteGenerator


def _hardware_record(
    *,
    price: float = 1250.0,
    observed_at: str = "2026-12-06T03:00:00+00:00",
) -> dict:
    return {
        "component_type": "servers",
        "model": "Dell PowerEdge R740",
        "currency": "USD",
        "avg_market_price": price,
        "median_asking_price": price,
        "min_price": price - 50,
        "max_price": price + 50,
        "new_msrp": None,
        "refurbished_retail_price": None,
        "bulk_lot_avg_price_per_unit": None,
        "depreciation_pct": None,
        "price_sources": 1,
        "price_source_names": ["eBay"],
        "active_listings": 3,
        "price_observations": [
            {
                "source": "eBay",
                "title": "Dell PowerEdge R740 Server",
                "price": price,
                "currency": "USD",
                "condition": "Used",
                "listing_url": "https://example.test/listing/1",
                "listing_id": "listing-1",
                "observed_at": observed_at,
                "price_basis": "listing_asking_price",
            }
        ],
        "price_history": [],
        "market_demand_rating": "Not rated",
        "price_method": "median asking price of matching active listings",
        "data_note": "Asking prices are not completed-sale prices.",
        "last_updated": observed_at,
        "slug": "dell-poweredge-r740",
    }


def test_daily_price_history_appends_new_date_and_keeps_legacy_chart_field() -> None:
    previous = _hardware_record(price=1100.0, observed_at="2026-12-05T03:00:00+00:00")
    previous["price_history"] = [
        {"date": "2026-12-04", "avg_price": 1000.0},
        {
            "date": "2026-12-05",
            "avg_price": 1100.0,
            "active_listings": 2,
        },
    ]
    current = _hardware_record(price=1200.0, observed_at="2026-12-06T03:00:00+00:00")

    [result] = app._append_itad_price_history(
        [current],
        [previous],
        collected_at="2026-12-06T03:05:00+00:00",
    )

    assert [point["date"] for point in result["price_history"]] == [
        "2026-12-04",
        "2026-12-05",
        "2026-12-06",
    ]
    latest = result["price_history"][-1]
    assert latest["median_asking_price"] == 1200.0
    assert latest["avg_price"] == 1200.0
    assert latest["active_listings"] == 3
    assert latest["currency"] == "USD"
    assert latest["data_basis"] == "active_listing_asking_prices"


def test_same_day_rerun_replaces_snapshot_instead_of_duplicating() -> None:
    previous = _hardware_record(price=1100.0)
    previous["price_history"] = [
        {"date": "2026-12-06", "avg_price": 1100.0},
    ]
    current = _hardware_record(price=1180.0)

    [result] = app._append_itad_price_history(
        [current],
        [previous],
        collected_at="2026-12-06T04:00:00+00:00",
    )

    assert len(result["price_history"]) == 1
    assert result["price_history"][0]["median_asking_price"] == 1180.0


def test_history_limit_keeps_only_most_recent_daily_points() -> None:
    previous = _hardware_record()
    previous["price_history"] = [
        {"date": f"2025-01-{day:02d}", "avg_price": 1000 + day}
        for day in range(1, 29)
    ]
    current = _hardware_record(price=1300.0, observed_at="2026-12-06T03:00:00+00:00")

    [result] = app._append_itad_price_history(
        [current],
        [previous],
        max_points=5,
    )

    assert len(result["price_history"]) == 5
    assert result["price_history"][-1]["date"] == "2026-12-06"


def test_collect_data_carries_history_only_from_verified_live_dataset(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(app, "DATA_DIR", data_dir)

    old_record = _hardware_record(price=1000.0, observed_at="2026-12-05T03:00:00+00:00")
    old_record["price_history"] = [
        {"date": "2026-12-04", "avg_price": 950.0},
        {"date": "2026-12-05", "avg_price": 1000.0},
    ]
    app._write_dataset("itad", [old_record])
    (data_dir / app.DATA_STATUS_FILE).write_text(
        '{"mode":"live","datasets":{"itad":{"source":"live","status":"fresh"}}}',
        encoding="utf-8",
    )

    class StubScraper:
        def __init__(self, records: list[dict]) -> None:
            self.records = records

        def scrape(self) -> list[dict]:
            return self.records

        def close(self) -> None:
            pass

    fresh_record = _hardware_record(price=1125.0)
    monkeypatch.setattr(app, "PalletScraper", lambda: StubScraper([]))
    monkeypatch.setattr(
        app,
        "ITADScraper",
        lambda: StubScraper([fresh_record]),
    )

    _, itad, status = app.collect_data(demo=False)
    assert status["datasets"]["itad"]["source"] == "live"
    assert [point["date"] for point in itad[0]["price_history"]] == [
        "2026-12-04",
        "2026-12-05",
        "2026-12-06",
    ]

    saved = app._read_records("itad")
    assert saved[0]["price_history"] == itad[0]["price_history"]


def test_collect_data_does_not_import_demo_history_into_live_records(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(app, "DATA_DIR", data_dir)

    demo_record = _hardware_record(price=99999.0, observed_at="2026-12-04T03:00:00+00:00")
    demo_record["price_history"] = [
        {"date": "2026-12-04", "avg_price": 99999.0},
    ]
    app._write_dataset("itad", [demo_record])
    (data_dir / app.DATA_STATUS_FILE).write_text(
        '{"mode":"demo","datasets":{"itad":{"source":"synthetic_demo","status":"demo"}}}',
        encoding="utf-8",
    )

    class StubScraper:
        def __init__(self, records: list[dict]) -> None:
            self.records = records

        def scrape(self) -> list[dict]:
            return self.records

        def close(self) -> None:
            pass

    fresh_record = _hardware_record(price=1250.0)
    monkeypatch.setattr(app, "PalletScraper", lambda: StubScraper([]))
    monkeypatch.setattr(
        app,
        "ITADScraper",
        lambda: StubScraper([fresh_record]),
    )

    _, itad, _ = app.collect_data(demo=False)

    assert len(itad[0]["price_history"]) == 1
    assert itad[0]["price_history"][0]["median_asking_price"] == 1250.0
    assert itad[0]["price_history"][0]["date"] == "2026-12-06"


def test_hardware_page_renders_daily_median_history_chart(tmp_path: Path) -> None:
    record = _hardware_record(price=1200.0)
    record["price_history"] = [
        {
            "date": "2026-12-05",
            "median_asking_price": 1150.0,
            "avg_price": 1150.0,
            "active_listings": 2,
        },
        {
            "date": "2026-12-06",
            "median_asking_price": 1200.0,
            "avg_price": 1200.0,
            "active_listings": 3,
        },
    ]

    SiteGenerator(output_dir=str(tmp_path)).generate([], [record])
    page = (tmp_path / "hardware" / "dell-poweredge-r740.html").read_text(
        encoding="utf-8"
    )

    assert "Observed Asking-Price History" in page
    assert "Daily all-condition median of matching active listing asking prices" in page
    assert "historyPoints.map(h => h.date)" in page
    assert "h.median_asking_price ?? h.avg_price" in page
    assert "Matching listings:" in page
