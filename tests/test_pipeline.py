import json
from pathlib import Path

from bs4 import BeautifulSoup
from click.testing import CliRunner

import main as main_module

from generators.similarity_checker import SimilarityChecker
from generators.site_generator import SiteGenerator
from scrapers.itad_scraper import ITADScraper
from scrapers.pallet_scraper import PalletScraper


def test_live_itad_record_renders_without_demo_only_fields(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setitem(ITADScraper.SOURCES["pcliquidations"], "enabled", True)
    monkeypatch.setitem(ITADScraper.SOURCES["servermonkey"], "enabled", True)
    monkeypatch.delenv("SURPLUSINDEX_EBAY_DATA_USE_APPROVED", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = ITADScraper(delay_range=(0, 0))
    scraper.fetch_page = lambda url: BeautifulSoup(
        '<article class="product-card"><h2 class="product-title">Dell PowerEdge R740 Server</h2>'
        '<span class="price">$1,200.00</span><a href="/r740">Details</a></article>',
        "lxml",
    )

    record = scraper._scrape_model("Dell PowerEdge R740", "servers")
    assert record is not None
    assert record["median_asking_price"] == 1200.0
    assert record["new_msrp"] is None
    assert record["refurbished_retail_price"] is None
    assert record["bulk_lot_avg_price_per_unit"] is None
    assert record["market_demand_rating"] == "Not rated"
    assert record["active_listings"] == 2
    assert len(record["price_observations"]) == 2

    SiteGenerator(output_dir=str(tmp_path)).generate([], [record])
    assert (tmp_path / "hardware" / "dell-poweredge-r740.html").exists()



def test_itad_html_parser_ignores_pagewide_and_wrong_model_prices() -> None:
    scraper = ITADScraper(delay_range=(0, 0))
    soup = BeautifulSoup(
        '<div class="price">$9,999.00</div>'
        '<article class="product-card"><h2 class="product-title">Dell PowerEdge R740</h2>'
        '<span class="price">$1,200.00</span><a href="/r740">View</a></article>'
        '<article class="product-card"><h2 class="product-title">Dell PowerEdge R640</h2>'
        '<span class="price">$800.00</span><a href="/r640">View</a></article>',
        "lxml",
    )

    observations = scraper._extract_html_observations(
        soup,
        "ExampleStore",
        "https://example.test",
        "Dell PowerEdge R740",
    )

    assert len(observations) == 1
    assert observations[0]["price"] == 1200.0
    assert observations[0]["currency"] == "USD"
    assert observations[0]["listing_url"] == "https://example.test/r740"


def test_itad_parser_rejects_price_without_matching_product_card() -> None:
    scraper = ITADScraper(delay_range=(0, 0))
    soup = BeautifulSoup(
        '<h1>Dell PowerEdge R740</h1><div class="price">$1,200.00</div>',
        "lxml",
    )

    assert scraper._extract_best_price(soup, "ExampleStore", "Dell PowerEdge R740") is None


def test_itad_model_match_requires_every_model_token() -> None:
    assert ITADScraper._matches_model("Dell PowerEdge R740", "Dell PowerEdge R740 8 Bay Server")
    assert not ITADScraper._matches_model("Dell PowerEdge R740", "Dell PowerEdge R640 Server")


def test_pallet_source_url_uses_card_link() -> None:
    scraper = PalletScraper(delay_range=(0, 0))
    card = BeautifulSoup(
        '<div><h3>Lot</h3><span class="msrp">$1000</span>'
        '<span class="bid">$100</span><a href="/auction/A1">Details</a></div>',
        "lxml",
    ).div

    listing = scraper._extract_listing_data(card, "Liquidation.com", "https://liquidation.com")
    assert listing is not None
    assert listing["source_url"] == "https://liquidation.com/auction/A1"


def test_template_slug_matches_generated_filename(tmp_path: Path) -> None:
    listing = {
        "auction_id": "A/1?x",
        "title": "Lot",
        "category": "general merchandise",
        "platform": "Example",
        "condition": "New",
        "total_msrp": 100.0,
        "current_bid": 10.0,
        "spread": 90.0,
        "spread_pct": 90.0,
        "number_of_items": 1,
        "cost_per_unit": 10.0,
        "hours_remaining": 1,
        "num_bids": 0,
        "source_url": "https://example.test/auction/A1",
    }
    SiteGenerator(output_dir=str(tmp_path)).generate([listing], [])

    detail = (tmp_path / "pallets" / "a-1-x.html").read_text()
    assert "/pallets/a-1-x.html" in detail
    assert "/category/pallets-general-merchandise.html" in detail


def test_gsa_listing_page_uses_source_details_and_omits_unpublished_pricing(tmp_path: Path) -> None:
    listing = {
        "auction_id": "GSA-A1-7",
        "title": "Dell enterprise equipment",
        "platform": "GSA Auctions",
        "category": "government-surplus",
        "total_msrp": None,
        "current_bid": 250.0,
        "spread": None,
        "spread_pct": None,
        "number_of_items": None,
        "cost_per_unit": None,
        "condition": None,
        "hours_remaining": 0,
        "num_bids": None,
        "sale_bidders_count": 2,
        "auction_status": "Active",
        "lot_sequence": 7,
        "lot_description": "Dell enterprise equipment; see source manifest.",
        "agency_name": "Department of Example",
        "bureau_name": "Field Operations",
        "property_address": "EPA Warehouse, 11029 Kenwood Road",
        "property_city": "Denver",
        "property_state": "CO",
        "property_zip": "80202",
        "sale_location": "Denver Federal Center",
        "location_org": "Federal Surplus Property",
        "location_street": "800 Main Street",
        "location_city": "Springfield",
        "location_state": "IL",
        "location_zip": "62703",
        "reserve_amount": 300.0,
        "bid_increment": 25.0,
        "inactivity_time": 30,
        "contract_officer": "Jane Public",
        "contract_officer_email": "auction@example.gov",
        "contract_officer_phone": "2025550100",
        "instructions": ["Inspection by appointment."],
        "source_url": "https://www.gsaauctions.gov/auctions/preview/12345",
    }
    history = {
        "version": 1,
        "source": "live",
        "auctions": [{
            "auction_id": "GSA-A1-7",
            "title": "Dell enterprise equipment",
            "source_url": listing["source_url"],
            "observations": [
                {
                    "observed_at": "2026-12-18T10:00:00+00:00",
                    "auction_status": "Active",
                    "current_bid": 250.0,
                    "end_time": "2026-12-22",
                    "reserve_amount": 300.0,
                    "bid_increment": 25.0,
                    "currency": "USD",
                    "event_type": "initial",
                    "changed_fields": ["auction_status", "current_bid"],
                },
                {
                    "observed_at": "2026-12-19T10:00:00+00:00",
                    "auction_status": "Active",
                    "current_bid": 275.0,
                    "end_time": "2026-12-22",
                    "reserve_amount": 300.0,
                    "bid_increment": 25.0,
                    "currency": "USD",
                    "event_type": "update",
                    "changed_fields": ["current_bid"],
                },
            ],
        }],
    }
    SiteGenerator(output_dir=str(tmp_path)).generate([listing], [], gsa_history=history)

    detail = (tmp_path / "pallets" / "gsa-a1-7.html").read_text(encoding="utf-8")
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(detail, "lxml")
    page_text = soup.get_text(" ", strip=True)
    summary = soup.select_one("[data-similarity-summary]")
    sale_metadata = soup.select_one("section[aria-labelledby='gsa-details-heading'] [data-similarity-exclude]")

    assert "Dell enterprise equipment; see source manifest." in page_text
    assert "Department of Example" in page_text
    assert "Denver" in page_text
    assert "Federal Surplus Property" in page_text
    assert "800 Main Street" in page_text
    assert "Inspection by appointment." in page_text
    assert "Bidders on this sale" in page_text
    assert "Jane Public" in page_text
    assert "2025550100" in page_text
    assert "250.00" in page_text
    assert summary is not None
    summary_text = summary.get_text(" ", strip=True)
    assert "Dell enterprise equipment; see source manifest." in summary_text
    assert "250.00" in summary_text
    assert "Department of Example" not in summary_text
    assert "Denver" not in summary_text
    assert "Active" not in summary_text
    assert sale_metadata is not None
    assert "Total MSRP" not in page_text
    assert "Spread Rank" not in page_text
    assert "$0.00" not in page_text
    assert "Business financing available" not in page_text
    assert "No retail valuation" in page_text
    assert "Auction history" in page_text
    assert "Initial observation" in page_text
    assert "275.00" in page_text
    assert 'id="gsaBidHistoryChart"' in detail
    assert "/api/gsa-auction-history.json" in detail
    assert "GSA auction history coverage" in home
    assert "1" in home
    assert "2" in home
    assert "Recorded observations" in home


def test_live_collection_writes_gsa_history_and_status(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(main_module, "DATA_DIR", tmp_path)
    gsa_listing = {
        "auction_id": "GSA-TEST-77",
        "platform": "GSA Auctions",
        "title": "Government test asset",
        "source_url": "https://www.gsaauctions.gov/auctions/preview/77",
        "scraped_at": "2026-12-18T10:00:00+00:00",
        "auction_status": "Active",
        "current_bid": 90.0,
        "end_time": "2026-12-22",
        "reserve_amount": None,
        "bid_increment": 5.0,
    }
    monkeypatch.setattr(main_module.PalletScraper, "scrape", lambda self: [gsa_listing])
    monkeypatch.setattr(main_module.PalletScraper, "close", lambda self: None)
    monkeypatch.setattr(main_module.ITADScraper, "scrape", lambda self: [])
    monkeypatch.setattr(main_module.ITADScraper, "close", lambda self: None)
    monkeypatch.setattr(
        main_module,
        "load_authorized_partner_feeds",
        lambda: ([], [], {"warnings": []}),
    )

    pallets, hardware, status = main_module.collect_data(demo=False)

    archive = json.loads((tmp_path / "gsa_auction_history.json").read_text(encoding="utf-8"))
    assert len(pallets) == 1
    assert hardware == []
    assert archive["auctions"][0]["auction_id"] == "GSA-TEST-77"
    assert archive["auctions"][0]["observations"][0]["current_bid"] == 90.0
    assert status["gsa_auction_history"]["tracked_auctions"] == 1
    assert status["gsa_auction_history"]["new_observations"] == 1


def test_similarity_sampling_is_deterministic(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"{i}.html").write_text(f"<main>Unique page content {i} with enough words to inspect.</main>")

    checker = SimilarityChecker()
    first = checker.check_pages(str(tmp_path), sample_size=3)
    second = checker.check_pages(str(tmp_path), sample_size=3)
    assert first == second


def test_similarity_checker_marks_violations_as_failed(tmp_path: Path) -> None:
    content = "<main>Same page content repeated enough words for similarity checking.</main>"
    (tmp_path / "a.html").write_text(content)
    (tmp_path / "b.html").write_text(content)

    result = SimilarityChecker(max_similarity=0.4).check_pages(str(tmp_path))
    assert result["total_violations"] == 1
    assert result["passed"] is False



def test_similarity_checker_ignores_repeated_ui_and_fallback_summaries(tmp_path: Path) -> None:
    page_one = """
    <html><body><main>
      <nav>Dashboard repeated breadcrumb text</nav>
      <section data-similarity-exclude="true">
        Total MSRP Current Bid Spread Items Cost per unit Value Breakdown
        Similar Auctions Need Financing for bulk purchases
      </section>
      <h1>Warehouse network switch liquidation lot A</h1>
      <p data-similarity-summary="true">
        This GSA lot contains 12 items with a combined retail value of $5,000.
        At the current bid of $500, the liquidation spread is $4,500
        (90% below MSRP) at $41.67 per unit.
      </p>
      <p>Lot A contains managed Ethernet switches with mixed port counts,
      documented power supplies, and a manifest identifying each unit by model.</p>
    </main></body></html>
    """
    page_two = """
    <html><body><main>
      <nav>Dashboard repeated breadcrumb text</nav>
      <section data-similarity-exclude="true">
        Total MSRP Current Bid Spread Items Cost per unit Value Breakdown
        Similar Auctions Need Financing for bulk purchases
      </section>
      <h1>Office workstation and monitor liquidation lot B</h1>
      <p data-similarity-summary="true">
        Currently listed on GSA, this 24-item lot carries a total MSRP of $8,400.
        The active bid of $840 represents a 90% discount from retail,
        pricing each item at approximately $35.00 per unit.
      </p>
      <p>Lot B includes desktop workstations, display panels, keyboard sets,
      and docking equipment with a separate manifest for the available units.</p>
    </main></body></html>
    """
    (tmp_path / "lot-a.html").write_text(page_one, encoding="utf-8")
    (tmp_path / "lot-b.html").write_text(page_two, encoding="utf-8")

    assert SimilarityChecker._is_template_pallet_summary(
        "This GSA lot contains 12 items with a combined retail value of $5,000. "
        "At the current bid of $500, the liquidation spread is $4,500 "
        "(90% below MSRP) at $41.67 per unit."
    )
    assert not SimilarityChecker._is_template_pallet_summary(
        "This lot contains unusual lab equipment with original manufacturer documentation."
    )

    checker = SimilarityChecker()
    extracted = checker._extract_text(tmp_path / "lot-a.html")
    assert extracted is not None
    assert "Total MSRP" not in extracted
    assert "liquidation spread" not in extracted
    assert "managed Ethernet switches" in extracted

    result = checker.check_pages(str(tmp_path), sample_size=10)
    assert result["pairs_checked"] == 1
    assert result["passed"] is True



def test_manual_build_defaults_to_dry_run_and_never_publishes_demo_data() -> None:
    workflow = Path(".github/workflows/daily_build.yml").read_text(encoding="utf-8")
    guard = (
        "github.event_name != 'workflow_dispatch' || "
        "(github.event.inputs.deploy_site == 'true' && "
        "github.event.inputs.use_demo_data != 'true')"
    )

    assert "deploy_site:" in workflow
    assert "default: 'false'" in workflow
    assert "demo-data runs cannot publish" in workflow
    assert workflow.count(guard) == 2
    assert "Continue the build after a similarity warning; this alone does not publish the site" in workflow



def test_similarity_check_writes_full_json_report_before_failing(tmp_path: Path, monkeypatch) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    repeated = (
        "<html><body><main><h1>GSA lot detail</h1>"
        "This listing contains the same detailed description of network switches, "
        "enterprise equipment, power supplies, and included accessories. "
        "The source listing includes model identifiers and condition notes."
        "</main></body></html>"
    )
    (output_dir / "first.html").write_text(repeated, encoding="utf-8")
    (output_dir / "second.html").write_text(repeated, encoding="utf-8")
    monkeypatch.setattr(main_module, "OUTPUT_DIR", output_dir)

    report_path = tmp_path / "diagnostics" / "similarity_report.json"
    result = CliRunner().invoke(
        main_module.cli,
        [
            "check",
            "--sample-size",
            "10",
            "--report-json",
            str(report_path),
        ],
    )

    assert result.exit_code != 0
    assert report_path.exists()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert report["total_violations"] == 1
    assert report["violations"][0]["page_a"] in {"first.html", "second.html"}
    assert report["violations"][0]["page_b"] in {"first.html", "second.html"}


def test_similarity_report_keeps_all_violations_not_only_first_twenty(tmp_path: Path) -> None:
    checker = SimilarityChecker(max_similarity=0.0)
    repeated = (
        "<main>Repeated listing content with enough terms to compare "
        "server hardware model details and manufacturer configuration.</main>"
    )
    for index in range(8):
        (tmp_path / f"listing-{index}.html").write_text(repeated, encoding="utf-8")

    report = checker.check_pages(str(tmp_path), sample_size=10)

    assert report["total_violations"] == len(report["violations"])
    assert report["total_violations"] > 20


def test_partner_pallet_asking_price_is_not_rendered_as_a_current_bid(tmp_path: Path) -> None:
    listing = {
        "auction_id": "PARTNER-feed-lot-123",
        "title": "Customer Returns Liquidation Pallet",
        "category": "general-merchandise",
        "platform": "Approved Partner Feed",
        "total_msrp": None,
        "ask_price": 450.0,
        "current_bid": None,
        "price_currency": "USD",
        "price_basis": "listing_asking_price",
        "spread": None,
        "spread_pct": None,
        "number_of_items": 120,
        "cost_per_unit": None,
        "condition": "Used",
        "hours_remaining": 0,
        "num_bids": None,
        "source_url": "https://supplier.example/listings/LOT-123",
    }
    SiteGenerator(output_dir=str(tmp_path)).generate([listing], [])

    homepage = BeautifulSoup(
        (tmp_path / "index.html").read_text(encoding="utf-8"),
        "lxml",
    )
    assert "Ask: $450.00" in homepage.get_text(" ", strip=True)

    detail = BeautifulSoup(
        (tmp_path / "pallets" / "partner-feed-lot-123.html").read_text(encoding="utf-8"),
        "lxml",
    )
    detail_text = detail.get_text(" ", strip=True)
    assert "Asking Price" in detail_text
    assert "$450.00" in detail_text
    assert "Not reported" not in detail_text
