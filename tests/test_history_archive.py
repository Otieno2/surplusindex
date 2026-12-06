import json
from pathlib import Path

import main as app


def _record(model: str, price: float, observed_at: str) -> dict:
    slug = model.lower().replace(" ", "-")
    return {
        "component_type": "servers",
        "model": model,
        "currency": "USD",
        "avg_market_price": price,
        "median_asking_price": price,
        "min_price": price - 50,
        "max_price": price + 50,
        "price_sources": 1,
        "price_source_names": ["eBay"],
        "active_listings": 2,
        "price_observations": [
            {
                "source": "eBay",
                "title": model,
                "price": price,
                "currency": "USD",
                "condition": "Used",
                "listing_url": f"https://example.test/{slug}",
                "listing_id": slug,
                "observed_at": observed_at,
                "price_basis": "listing_asking_price",
            }
        ],
        "price_history": [],
        "last_updated": observed_at,
        "slug": slug,
    }


def test_archive_round_trips_only_live_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(app, "DATA_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    records = [_record("Dell PowerEdge R740", 1200.0, "2026-12-06T03:00:00+00:00")]
    [enriched] = app._append_itad_price_history(
        records,
        [],
        collected_at="2026-12-06T03:00:00+00:00",
    )

    app._write_itad_price_history_archive(
        [enriched],
        generated_at="2026-12-06T03:05:00+00:00",
    )

    archive_path = tmp_path / "itad_price_history.json"
    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    assert payload["source"] == "live"
    [archived] = app._read_itad_price_history_archive()
    assert archived["model"] == "Dell PowerEdge R740"
    assert archived["price_history"][0]["median_asking_price"] == 1200.0

    payload["source"] = "synthetic_demo"
    archive_path.write_text(json.dumps(payload), encoding="utf-8")
    assert app._read_itad_price_history_archive() == []


def test_history_survives_model_disappearing_then_returning(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(app, "DATA_DIR", data_dir)

    class StubScraper:
        def __init__(self, records: list[dict]) -> None:
            self.records = records

        def scrape(self) -> list[dict]:
            return self.records

        def close(self) -> None:
            pass

    def collect(records: list[dict]) -> list[dict]:
        monkeypatch.setattr(app, "PalletScraper", lambda: StubScraper([]))
        monkeypatch.setattr(
            app,
            "ITADScraper",
            lambda: StubScraper(records),
        )
        _, itad, _ = app.collect_data(demo=False)
        return itad

    # Day 1: the R740 is observed and its first point is archived.
    day_one = _record(
        "Dell PowerEdge R740",
        1100.0,
        "2026-12-04T03:00:00+00:00",
    )
    [first_result] = collect([day_one])
    assert [point["date"] for point in first_result["price_history"]] == [
        "2026-12-04"
    ]

    # Day 2: the R740 is absent from the current scrape. Its detail record is
    # correctly absent from the live listing dataset, but its archive remains.
    day_two = _record(
        "Dell PowerEdge R640",
        900.0,
        "2026-12-05T03:00:00+00:00",
    )
    [second_result] = collect([day_two])
    assert second_result["model"] == "Dell PowerEdge R640"
    assert app._read_records("itad")[0]["model"] == "Dell PowerEdge R640"

    archived_models = {
        item["model"]: item
        for item in app._read_itad_price_history_archive()
    }
    assert "Dell PowerEdge R740" in archived_models
    assert archived_models["Dell PowerEdge R740"]["price_history"][0]["date"] == "2026-12-04"

    # Day 3: the R740 returns. Its old point is restored and today's point is
    # appended; the unobserved day is left as a genuine gap.
    day_three = _record(
        "Dell PowerEdge R740",
        1300.0,
        "2026-12-06T03:00:00+00:00",
    )
    [third_result] = collect([day_three])
    assert [point["date"] for point in third_result["price_history"]] == [
        "2026-12-04",
        "2026-12-06",
    ]
    assert [point["median_asking_price"] for point in third_result["price_history"]] == [
        1100.0,
        1300.0,
    ]
