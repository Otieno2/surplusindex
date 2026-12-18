import json
from pathlib import Path

import pytest
from click.exceptions import ClickException

import main as surplus_main


class StubScraper:
    def __init__(self, records):
        self.records = records

    def scrape(self):
        return self.records

    def close(self):
        return None


def _configure_data_dir(monkeypatch, tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(surplus_main, "DATA_DIR", data_dir)
    return data_dir


def test_empty_live_run_does_not_publish_leftover_demo_records(monkeypatch, tmp_path):
    data_dir = _configure_data_dir(monkeypatch, tmp_path)
    (data_dir / "pallets.json").write_text(json.dumps([{"title": "Synthetic pallet"}]))
    (data_dir / "itad.json").write_text(json.dumps([{"model": "Synthetic server"}]))
    (data_dir / "status.json").write_text(json.dumps({
        "mode": "demo",
        "datasets": {
            "pallets": {"source": "synthetic_demo", "status": "demo"},
            "itad": {"source": "synthetic_demo", "status": "demo"},
        },
    }))

    monkeypatch.setattr(surplus_main, "PalletScraper", lambda: StubScraper([]))
    monkeypatch.setattr(surplus_main, "ITADScraper", lambda: StubScraper([]))

    with pytest.raises(ClickException, match="No fresh live records"):
        surplus_main.collect_data(demo=False)

    assert json.loads((data_dir / "pallets.json").read_text()) == []
    assert json.loads((data_dir / "itad.json").read_text()) == []
    status = json.loads((data_dir / "status.json").read_text())
    assert status["mode"] == "live"
    assert status["datasets"]["pallets"]["source"] == "none"
    assert status["datasets"]["itad"]["source"] == "none"


def test_partial_live_run_preserves_only_last_verified_live_feed(monkeypatch, tmp_path):
    data_dir = _configure_data_dir(monkeypatch, tmp_path)
    old_time = "2026-12-05T03:00:00+00:00"
    old_pallets = [{"auction_id": "OLD-LIVE", "title": "Last live pallet"}]
    old_itad = [{"model": "Last live server", "avg_market_price": 500.0}]

    (data_dir / "pallets.json").write_text(json.dumps(old_pallets))
    (data_dir / "itad.json").write_text(json.dumps(old_itad))
    (data_dir / "status.json").write_text(json.dumps({
        "mode": "live",
        "datasets": {
            "pallets": {"source": "live", "status": "fresh", "last_successful_fetch": old_time},
            "itad": {"source": "live", "status": "fresh", "last_successful_fetch": old_time},
        },
    }))

    new_pallets = [{"auction_id": "NEW-LIVE", "title": "Fresh live pallet"}]
    monkeypatch.setattr(surplus_main, "PalletScraper", lambda: StubScraper(new_pallets))
    monkeypatch.setattr(surplus_main, "ITADScraper", lambda: StubScraper([]))

    pallets, itad, status = surplus_main.collect_data(demo=False)

    assert pallets == new_pallets
    assert itad == old_itad
    assert status["datasets"]["pallets"]["status"] == "fresh"
    assert status["datasets"]["pallets"]["source"] == "live"
    assert status["datasets"]["itad"]["status"] == "stale"
    assert status["datasets"]["itad"]["last_successful_fetch"] == old_time
    assert json.loads((data_dir / "itad.json").read_text()) == old_itad


def test_demo_records_are_explicitly_marked_as_synthetic(monkeypatch, tmp_path):
    data_dir = _configure_data_dir(monkeypatch, tmp_path)
    monkeypatch.setattr(surplus_main, "generate_demo_pallets", lambda count: [{"title": "Example"}])
    monkeypatch.setattr(surplus_main, "generate_demo_itad", lambda count: [{"model": "Example server"}])

    pallets, itad, status = surplus_main.collect_data(demo=True)

    assert len(pallets) == 1
    assert len(itad) == 1
    assert status["mode"] == "demo"
    assert status["datasets"]["pallets"]["source"] == "synthetic_demo"
    assert status["datasets"]["itad"]["status"] == "demo"
    assert (data_dir / "pallets.json").exists()


def test_generated_pages_display_demo_data_warning(tmp_path):
    from generators.site_generator import SiteGenerator

    status = {
        "mode": "demo",
        "datasets": {
            "pallets": {"status": "demo", "source": "synthetic_demo", "record_count": 1},
            "itad": {"status": "demo", "source": "synthetic_demo", "record_count": 0},
        },
    }
    generator = SiteGenerator(output_dir=str(tmp_path))
    generator.generate([], [], data_status=status)

    homepage = (tmp_path / "index.html").read_text()
    assert "DEMO DATA" in homepage
    assert "synthetic example records" in homepage


def test_pallet_dataset_reports_government_and_liquidation_counts_separately(monkeypatch, tmp_path):
    _configure_data_dir(monkeypatch, tmp_path)
    records = [
        {"auction_id": "GSA-1", "platform": "GSA Auctions", "title": "Government vehicle lot"},
        {"auction_id": "EBAY-1", "platform": "eBay", "title": "Customer returns liquidation pallet"},
        {"auction_id": "DL-1", "platform": "DirectLiquidation", "title": "Mixed merchandise pallet"},
    ]
    monkeypatch.setattr(surplus_main, "PalletScraper", lambda: StubScraper(records))
    monkeypatch.setattr(surplus_main, "ITADScraper", lambda: StubScraper([]))

    _, _, status = surplus_main.collect_data(demo=False)

    assert status["datasets"]["pallets"]["record_count"] == 3
    assert status["datasets"]["pallets"]["record_breakdown"] == {
        "government_surplus": 1,
        "liquidation_pallets": 2,
    }


def test_live_collection_merges_authorized_partner_feeds_and_keeps_gsa_separate(monkeypatch, tmp_path):
    _configure_data_dir(monkeypatch, tmp_path)
    partner_pallet = {
        "auction_id": "PARTNER-supplier-lot-1",
        "title": "Customer returns mixed electronics pallet",
        "platform": "Approved Supplier",
        "category": "electronics",
        "ask_price": 425.0,
        "current_bid": None,
        "total_msrp": None,
        "number_of_items": None,
        "source_url": "https://supplier.example/listings/lot-1",
    }
    hardware_observations = [{
        "source": "Approved Hardware Supplier",
        "title": "Refurbished Dell PowerEdge R740",
        "price": 650.0,
        "currency": "USD",
        "condition": "Refurbished",
        "condition_group": "refurbished",
        "listing_url": "https://supplier.example/products/r740",
        "listing_id": "R740-001",
        "observed_at": "2026-12-18T10:00:00+00:00",
        "price_basis": "listing_asking_price",
    }]
    partner_hardware = {
        "component_type": "servers",
        "model": "Dell PowerEdge R740",
        "currency": "USD",
        "median_asking_price": 650.0,
        "avg_market_price": 650.0,
        "min_price": 650.0,
        "max_price": 650.0,
        "price_sources": 1,
        "price_source_names": ["Approved Hardware Supplier"],
        "active_listings": 1,
        "condition_breakdown": [],
        "price_observations": hardware_observations,
        "price_history": [],
        "last_updated": "2026-12-18T10:00:00+00:00",
        "slug": "dell-poweredge-r740",
    }
    partner_status = {
        "pallets": {"accepted": 1, "skipped": 0, "status": "loaded"},
        "hardware": {"accepted": 1, "skipped": 0, "status": "loaded"},
        "warnings": [],
    }

    monkeypatch.setattr(surplus_main, "PalletScraper", lambda: StubScraper([
        {"auction_id": "GSA-1", "platform": "GSA Auctions", "title": "Government vehicle lot"}
    ]))
    monkeypatch.setattr(surplus_main, "ITADScraper", lambda: StubScraper([]))
    monkeypatch.setattr(
        surplus_main,
        "load_authorized_partner_feeds",
        lambda: ([partner_pallet], [partner_hardware], partner_status),
    )

    pallets, itad, status = surplus_main.collect_data(demo=False)

    assert len(pallets) == 2
    assert len(itad) == 1
    assert itad[0]["median_asking_price"] == 650.0
    assert status["datasets"]["pallets"]["record_breakdown"] == {
        "government_surplus": 1,
        "liquidation_pallets": 1,
    }
    assert status["partner_feeds"]["pallets"]["accepted"] == 1
    assert status["partner_feeds"]["hardware"]["accepted"] == 1
