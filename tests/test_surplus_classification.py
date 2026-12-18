from datetime import date, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

from generators.site_generator import SiteGenerator, classify_surplus_asset


def test_gsa_surplus_classifier_uses_specific_asset_types() -> None:
    cases = [
        ("Sikorsky UH-60A Blackhawk, SN: 80-23465", "aircraft"),
        ("MISC AIRCRAFT PARTS", "aircraft"),
        ("Philips IntelliVue MX40 Wearable Patient Monitor", "medical-equipment"),
        ("2021 Chevrolet Silverado", "vehicles"),
        ("Bobcat Skid Steer Loaders", "industrial-machinery"),
        ("CPAP Machines", "medical-equipment"),
        ("VERATHON BLADDER SCANNERS", "medical-equipment"),
        ("Rooftop Air Conditioner", "appliances-hvac"),
        ("Laboratory Microscope", "laboratory-equipment"),
        ("Knee Milling Machine", "industrial-machinery"),
        ("HP Toner Cartridges", "office-equipment"),
        ("Exercise Equipment", "exercise-equipment"),
    ]
    for title, expected in cases:
        assert classify_surplus_asset({"platform": "GSA Auctions", "title": title}) == expected


def test_gsa_records_render_under_government_surplus_not_pallets(tmp_path: Path) -> None:
    listing = {
        "auction_id": "GSA-TEST-1",
        "title": "2021 Chevrolet Silverado",
        "platform": "GSA Auctions",
        "category": "government-surplus",
        "total_msrp": None,
        "current_bid": 1000.0,
        "spread": None,
        "spread_pct": None,
        "number_of_items": None,
        "cost_per_unit": None,
        "condition": None,
        "hours_remaining": 0,
        "num_bids": None,
        "source_url": "https://www.gsaauctions.gov/auctions/preview/test",
        "lot_description": "Government vehicle auction lot.",
        "auction_status": "active",
        "end_time": (date.today() + timedelta(days=3)).isoformat(),
        "location_city": "Dallas",
        "location_state": "TX",
        "reserve_amount": None,
        "bid_increment": None,
        "sale_bidders_count": None,
        "instructions": [],
    }
    SiteGenerator(output_dir=str(tmp_path)).generate([listing], [])

    home = BeautifulSoup((tmp_path / "index.html").read_text(encoding="utf-8"), "lxml")
    home_text = home.get_text(" ", strip=True)
    assert "Government Surplus" in home_text
    assert "No liquidation pallet listings have been collected yet." in home_text
    assert "No verified hardware price observations yet." in home_text
    assert "No verified auction listings have been collected yet." not in home_text
    assert home.find(id="government-surplus") is not None
    assert home.find(id="liquidation-pallets") is not None
    assert home.find(id="hardware-index") is not None
    assert "Active auctions" in home_text
    assert "Preview lots" in home_text
    assert "Active lots closing within 7 days" in home_text
    assert (tmp_path / "category" / "surplus-vehicles.html").exists()
    assert (tmp_path / "category" / "surplus-government-surplus.html").exists()

    detail = BeautifulSoup(
        (tmp_path / "pallets" / "gsa-test-1.html").read_text(encoding="utf-8"),
        "lxml",
    )
    assert "/category/surplus-vehicles.html" in str(detail)
    assert "Vehicles" in detail.get_text(" ", strip=True)

    category_page = BeautifulSoup(
        (tmp_path / "category" / "surplus-government-surplus.html").read_text(encoding="utf-8"),
        "lxml",
    )
    assert category_page.find(id="auction-search-filter") is not None
    assert category_page.find(id="auction-status-filter") is not None
    assert category_page.find(id="auction-state-filter") is not None
    assert "Dallas" in category_page.get_text(" ", strip=True)
    assert "TX" in category_page.get_text(" ", strip=True)
    assert "Original GSA listing" in category_page.get_text(" ", strip=True)
