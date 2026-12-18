from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from generators.llm_summarizer import LLMSummarizer
from scrapers.itad_scraper import HARDWARE_CATEGORIES, ITADScraper
from scrapers.pallet_scraper import PalletScraper


def test_current_liquidation_page_parser_extracts_live_card() -> None:
    html = """
    <a href="/auction/view?id=123">Laptops, 100 Units, MSRP $85,065</a>
    <div>Closing: Today</div><div>Returns | 1 Pallet | 100 Items</div>
    <div>Current Bid: $1,400.00 (0 Bids)</div><div>Est. Retail: $85,065.00</div>
    """
    soup = BeautifulSoup(html, "lxml")
    cards = PalletScraper._find_liquidation_cards(soup)
    assert len(cards) == 1
    scraper = PalletScraper(delay_range=(0, 0))
    listing = scraper._extract_listing_data(cards[0], "Liquidation.com", "https://www.liquidation.com")
    assert listing is not None
    assert listing["current_bid"] == 1400.0
    assert listing["total_msrp"] == 85065.0
    assert listing["source_url"].endswith("/auction/view?id=123")


def test_gsa_api_payload_is_normalized() -> None:
    scraper = PalletScraper(delay_range=(0, 0))
    response = Mock()
    response.json.return_value = {
        "results": [{
            "SaleNo": "A1",
            "LotNo": 7,
            "LotSequence": 7,
            "ItemName": "Dell servers and switches",
            "HighBidAmount": "$250.00",
            "BiddersCount": 2,
            "ItemDescURL": "https://gsaauctions.gov/item/A1/7",
            "LotDescript": "Dell enterprise equipment; see source manifest.",
            "AgencyName": "Department of Example",
            "BureauName": "Field Operations",
            "PropertyAddr1": "EPA Warehouse",
            "PropertyAddr2": "Attn surplus office",
            "PropertyAddr3": "11029 Kenwood Road",
            "PropertyCity": "Denver",
            "PropertyState": "CO",
            "PropertyZip": "80202null",
            "LocationOrg": "Federal Surplus Property",
            "LocationStAddr": "800 Main Street",
            "LocationCity": "Springfield",
            "LocationST": "IL",
            "LocationZip": "62703null",
            "SaleLocation": "Denver Federal Center",
            "AuctionStatus": "A",
            "AucStartDt": "2026-12-10",
            "AucEndDt": "2026-12-20",
            "Reserve": "$300.00",
            "AucIncrement": "$25.00",
            "InactivityTime": 30,
            "Instruction1": "Inspection by appointment.",
            "ContractOfficer": "Jane Public",
            "COEmail": "auction@example.gov",
            "COPhone": "2025550100",
        }]
    }
    response.raise_for_status.return_value = None
    with patch.object(scraper.session, "get", return_value=response):
        records = scraper._fetch_gsa("/assets/gsaauctions/v2/auctions")

    listing = records[0]
    assert listing["auction_id"] == "GSA-A1-7"
    assert listing["lot_sequence"] == 7
    assert listing["current_bid"] == 250.0
    assert listing["source_url"].endswith("A1/7")
    assert listing["total_msrp"] is None
    assert listing["spread"] is None
    assert listing["spread_pct"] is None
    assert listing["number_of_items"] is None
    assert listing["cost_per_unit"] is None
    assert listing["auction_status"] == "Active"
    assert listing["lot_description"] == "Dell enterprise equipment; see source manifest."
    assert listing["agency_name"] == "Department of Example"
    assert listing["bureau_name"] == "Field Operations"
    assert listing["property_address"] == "EPA Warehouse, Attn surplus office, 11029 Kenwood Road"
    assert listing["property_city"] == "Denver"
    assert listing["property_zip"] == "80202"
    assert listing["sale_location"] == "Denver Federal Center"
    assert listing["location_street"] == "800 Main Street"
    assert listing["location_city"] == "Springfield"
    assert listing["location_state"] == "IL"
    assert listing["location_zip"] == "62703"
    assert listing["sale_bidders_count"] == 2
    assert listing["num_bids"] is None
    assert listing["reserve_amount"] == 300.0
    assert listing["bid_increment"] == 25.0
    assert listing["inactivity_time"] == 30
    assert listing["contract_officer"] == "Jane Public"
    assert listing["contract_officer_email"] == "auction@example.gov"
    assert listing["contract_officer_phone"] == "2025550100"


def test_gsa_summary_contains_lot_evidence_not_repeated_sale_metadata() -> None:
    listing = {
        "platform": "GSA Auctions",
        "title": "HP Printer",
        "auction_id": "GSA-A1-7",
        "lot_description": "HP LaserJet printer; model 4250.",
        "current_bid": 125.0,
        "agency_name": "Environmental Protection Agency",
        "location_city": "Denver",
        "auction_status": "Active",
        "sale_bidders_count": 6,
        "reserve_amount": 0.0,
        "bid_increment": 10.0,
        "start_time": "2026-12-10",
        "end_time": "2026-12-17",
    }

    summary = LLMSummarizer().summarize_pallet(listing)

    assert "HP LaserJet printer; model 4250." in summary
    assert "125.00" in summary
    assert "Environmental Protection Agency" not in summary
    assert "Denver" not in summary
    assert "Active" not in summary
    assert "Bidders" not in summary
    assert "reserve" not in summary.lower()
    assert "bid increment" not in summary.lower()
    assert "2026-12-10" not in summary


def test_gsa_summary_is_empty_when_no_lot_specific_text_or_bid_exists() -> None:
    summary = LLMSummarizer().summarize_pallet({
        "platform": "GSA Auctions",
        "title": "HP Printer",
        "auction_id": "GSA-A1-7",
        "lot_description": None,
        "current_bid": None,
        "agency_name": "Environmental Protection Agency",
        "auction_status": "Active",
        "sale_bidders_count": 6,
    })

    assert summary == ""


def test_gsa_listing_without_optional_quantity_keeps_unknowns_unestimated() -> None:
    scraper = PalletScraper(delay_range=(0, 0))
    response = Mock()
    response.json.return_value = {
        "Results": [{
            "SaleNo": "B2",
            "LotNo": "9",
            "ItemName": "Office chairs",
            "HighBidAmount": "$75.00",
            "BiddersCount": 1,
            "LotDescript": "Stackable office chairs; details in source record.",
            "ItemDescURL": "https://gsaauctions.gov/item/B2/9",
        }]
    }
    response.raise_for_status.return_value = None
    with patch.object(scraper.session, "get", return_value=response):
        records = scraper._fetch_gsa("/assets/gsaauctions/v2/auctions")

    listing = records[0]
    assert listing["number_of_items"] is None
    assert listing["cost_per_unit"] is None
    assert listing["total_msrp"] is None
    assert listing["spread"] is None


def test_ebay_browse_results_require_exact_model_and_keep_listing_evidence(monkeypatch) -> None:
    monkeypatch.setenv("EBAY_CLIENT_ID", "client")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "secret")
    monkeypatch.delenv("EBAY_CAMPAIGN_ID", raising=False)
    scraper = ITADScraper(delay_range=(0, 0))
    token_response = Mock()
    token_response.json.return_value = {"access_token": "token"}
    token_response.raise_for_status.return_value = None
    search_response = Mock()
    search_response.headers = {"Date": "Sun, 06 Dec 2026 14:00:00 GMT"}
    search_response.json.return_value = {
        "itemSummaries": [
            {
                "itemId": "v1|123|0",
                "title": "Dell PowerEdge R740 8SFF Server",
                "price": {"value": "125.50", "currency": "USD"},
                "condition": "Used",
                "itemWebUrl": "https://www.ebay.com/itm/123",
            },
            {
                "itemId": "v1|456|0",
                "title": "Dell PowerEdge R640 Server",
                "price": {"value": "200", "currency": "USD"},
                "condition": "Used",
                "itemWebUrl": "https://www.ebay.com/itm/456",
            },
        ]
    }
    search_response.raise_for_status.return_value = None
    with patch.object(scraper.session, "post", return_value=token_response), patch.object(
        scraper.session, "get", return_value=search_response
    ):
        listings = scraper._search_ebay_listings("Dell PowerEdge R740")

    assert len(listings) == 1
    assert listings[0]["price"] == 125.5
    assert listings[0]["listing_id"] == "v1|123|0"
    assert listings[0]["listing_url"] == "https://www.ebay.com/itm/123"


def test_ebay_campaign_header_uses_returned_affiliate_url(monkeypatch) -> None:
    monkeypatch.setenv("EBAY_CLIENT_ID", "client")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "secret")
    monkeypatch.setenv("EBAY_CAMPAIGN_ID", "1234567890")
    scraper = ITADScraper(delay_range=(0, 0))
    token_response = Mock()
    token_response.json.return_value = {"access_token": "token"}
    token_response.raise_for_status.return_value = None
    search_response = Mock()
    search_response.headers = {}
    search_response.json.return_value = {
        "itemSummaries": [{
            "itemId": "v1|123|0",
            "title": "Dell PowerEdge R740 Server",
            "price": {"value": "125.50", "currency": "USD"},
            "condition": "Used",
            "itemWebUrl": "https://www.ebay.com/itm/123",
            "itemAffiliateWebUrl": "https://www.ebay.com/itm/123?campid=1234567890",
        }]
    }
    search_response.raise_for_status.return_value = None

    with patch.object(scraper.session, "post", return_value=token_response), patch.object(
        scraper.session, "get", return_value=search_response
    ) as get_mock:
        listings = scraper._search_ebay_listings("Dell PowerEdge R740")

    request_headers = get_mock.call_args.kwargs["headers"]
    assert request_headers["X-EBAY-C-ENDUSERCTX"].startswith("affiliateCampaignId=1234567890")
    assert listings[0]["affiliate_tracked"] is True
    assert listings[0]["listing_url"].endswith("campid=1234567890")



def test_pcliquidations_catalogue_models_match_live_server_titles() -> None:
    catalogue_models = HARDWARE_CATEGORIES["servers"]["models"]
    live_title_examples = {
        "Dell PowerEdge R340": "Dell PowerEdge R340 Rack Server Xeon E-2246G 3.6GHz",
        "Dell PowerEdge R730": "Dell PowerEdge R730 Rack Server Intel Xeon E5-2640 v4 2.40GHz",
        "Dell PowerEdge T320": "Dell PowerEdge T320 Tower Server Xeon E5-1410 2.80GHz",
        "HP ProLiant DL120 G5": "HP ProLiant DL120 G5 1U Rack Server Xeon X3430 2.40GHz",
        "HP ProLiant DL380 Gen9": "HP ProLiant DL380 Gen9 Rack-Mounted Server 2x Xeon E5-2687W V4",
        "IBM X3250 M3": "IBM X3250 M3 Rack Server Xeon 3400 series 2.53Ghz",
        "Supermicro 5018D-MTF": "Supermicro SuperServer 5018D-MTF Intel Xeon E3-1230 v3 8GB DDR3",
        "Supermicro SYS-5019A-FTN4": "Supermicro Super Server SYS-5019A-FTN4 Intel Atom C3758 Grade A",
    }

    for model, title in live_title_examples.items():
        assert model in catalogue_models
        assert ITADScraper._matches_model(model, title)


def test_pcliquidations_product_links_are_parsed_without_known_card_classes() -> None:
    scraper = ITADScraper(delay_range=(0, 0))
    soup = BeautifulSoup(
        """
        <main>
          <span class="price">Page-wide promotional price $99.99</span>
          <div class="grid-tile">
            <a href="/p148744-dell-poweredge-r340-rack">
              <h3>Dell PowerEdge R340 Rack Server Xeon E-2246G 3.6GHz</h3>
            </a>
            <div class="pricing">
              <span class="sale-price">USD$514.95</span>
              <span class="old-price">$1,312.99</span>
            </div>
            <span class="condition">Refurbished - Grade B</span>
          </div>
          <div class="grid-tile">
            <a href="/p153496-hp-proliant-dl380-gen9">
              <h3>HP ProLiant DL380 Gen9 Rack Server Xeon E5-2697A V4</h3>
            </a>
            <div class="pricing">
              <span class="sale-price">$999.95</span>
              <span class="old-price">$2,275.99</span>
            </div>
          </div>
        </main>
        """,
        "lxml",
    )

    r340 = scraper._extract_html_observations(
        soup,
        "pcliquidations",
        "https://www.pcliquidations.com",
        "Dell PowerEdge R340",
    )
    dl380 = scraper._extract_html_observations(
        soup,
        "pcliquidations",
        "https://www.pcliquidations.com",
        "HP ProLiant DL380 Gen9",
    )

    assert len(r340) == 1
    assert r340[0]["price"] == 514.95
    assert r340[0]["currency"] == "USD"
    assert r340[0]["condition"] == "Refurbished - Grade B"
    assert r340[0]["listing_url"] == (
        "https://www.pcliquidations.com/p148744-dell-poweredge-r340-rack"
    )
    assert len(dl380) == 1
    assert dl380[0]["price"] == 999.95
    assert dl380[0]["listing_url"] == (
        "https://www.pcliquidations.com/p153496-hp-proliant-dl380-gen9"
    )


def test_itad_price_record_separates_condition_groups() -> None:
    scraper = ITADScraper(delay_range=(0, 0))
    scraper._search_ebay_listings = lambda model: [
        {
            "source": "eBay",
            "title": "Dell PowerEdge R740 Server - Used",
            "price": 100.0,
            "currency": "USD",
            "condition": "Used",
            "listing_url": "https://example.test/used-100",
            "listing_id": "used-100",
        },
        {
            "source": "eBay",
            "title": "Dell PowerEdge R740 Server - Certified Refurbished",
            "price": 180.0,
            "currency": "USD",
            "condition": "Certified Refurbished",
            "listing_url": "https://example.test/refurb-180",
            "listing_id": "refurb-180",
        },
    ]

    def fetch_page(url: str):
        if "pcliquidations.com" in url:
            html = """
            <article class="product-card">
              <h2 class="product-title">Dell PowerEdge R740 Server</h2>
              <span class="condition">Used - Good</span>
              <span class="price">$120.00</span>
              <a href="/used-120">Details</a>
            </article>
            """
        else:
            html = """
            <article class="product-card">
              <h2 class="product-title">Dell PowerEdge R740 Server</h2>
              <span class="condition">Refurbished</span>
              <span class="price">$200.00</span>
              <a href="/refurb-200">Details</a>
            </article>
            """
        return BeautifulSoup(html, "lxml")

    scraper.fetch_page = fetch_page
    record = scraper._scrape_model("Dell PowerEdge R740", "servers")

    assert record is not None
    assert record["active_listings"] == 4
    assert record["median_asking_price"] == 150.0
    groups = {item["condition_group"]: item for item in record["condition_breakdown"]}
    assert groups["used"]["listing_count"] == 2
    assert groups["used"]["median_asking_price"] == 110.0
    assert groups["refurbished"]["listing_count"] == 2
    assert groups["refurbished"]["median_asking_price"] == 190.0
    assert all(item.get("condition_group") for item in record["price_observations"])


def test_itad_condition_normalizer_is_conservative() -> None:
    assert ITADScraper._condition_group("New") == "new"
    assert ITADScraper._condition_group("Open Box") == "open_box"
    assert ITADScraper._condition_group("Certified Refurbished") == "refurbished"
    assert ITADScraper._condition_group("Used - Good") == "used"
    assert ITADScraper._condition_group("For parts or not working") == "for_parts"
    assert ITADScraper._condition_group("Seller grade B") == "other"
    assert ITADScraper._condition_group("") == "unspecified"



def test_pcliquidations_uses_public_catalogue_and_caches_page(monkeypatch) -> None:
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = ITADScraper(delay_range=(0, 0))
    calls: list[str] = []
    html = """
    <ul class="products">
      <li class="product-item" data-product-id="165230">
        <a href="/dell-poweredge-r740-rack/p/165230">
          <h2 class="product-title">Dell PowerEdge R740 Rackmount Server</h2>
          <span class="price">$999.00</span>
        </a>
      </li>
    </ul>
    """

    def fetch_page(url: str):
        calls.append(url)
        if url == "https://www.pcliquidations.com/refurbished-servers":
            return BeautifulSoup(html, "lxml")
        return None

    scraper.fetch_page = fetch_page

    r740 = scraper._scrape_model("Dell PowerEdge R740", "servers")
    r640 = scraper._scrape_model("Dell PowerEdge R640", "servers")

    assert r740 is not None
    assert r740["active_listings"] == 1
    assert r740["price_observations"][0]["price"] == 999.0
    assert r740["price_observations"][0]["listing_url"] == (
        "https://www.pcliquidations.com/dell-poweredge-r740-rack/p/165230"
    )
    assert r640 is None
    assert calls.count("https://www.pcliquidations.com/refurbished-servers") == 1
    assert not any("/search?query=" in url for url in calls)


def test_itad_warns_once_when_ebay_credentials_are_missing(monkeypatch, caplog) -> None:
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = ITADScraper(delay_range=(0, 0))

    assert scraper._search_ebay_listings("Dell PowerEdge R740") == []
    assert scraper._search_ebay_listings("Dell PowerEdge R640") == []
    assert caplog.text.count("eBay Browse API is disabled") == 1



def test_servermonkey_catalog_follows_model_page_and_labels_starting_price(monkeypatch) -> None:
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = ITADScraper(delay_range=(0, 0))
    catalogue_url = "https://www.servermonkey.com/dell-rack-server"
    detail_url = (
        "https://www.servermonkey.com/servers/refurbished-dell/"
        "dell-poweredge-14th-generation/rackmount-servers/dell-poweredge-r740.html"
    )
    calls: list[str] = []
    catalogue_html = """
    <nav>
      <a href="/servers/refurbished-dell/dell-poweredge-14th-generation/rackmount-servers/dell-poweredge-r740.html">
        Dell PowerEdge R740
      </a>
      <a href="/servers/refurbished-dell/dell-poweredge-14th-generation/rackmount-servers/dell-poweredge-r640.html">
        Dell PowerEdge R640
      </a>
    </nav>
    """
    detail_html = """
    <main>
      <ul class="productGrid">
        <li class="product">
          <article data-entity-id="740-16">
            <a href="/r740-16x25">
              <h2 class="product-title">Refurbished Dell PowerEdge R740 16x2.5</h2>
            </a>
            <span class="price">730.00</span>
            <span class="currency" data-currency="USD"></span>
            <span>Starting price</span>
          </article>
        </li>
        <li class="product">
          <article data-entity-id="740-8">
            <a href="/r740-8x35">
              <h2 class="product-title">Refurbished Dell PowerEdge R740 8x3.5</h2>
            </a>
            <span class="price">$525.00</span>
          </article>
        </li>
        <li class="product">
          <article data-entity-id="640-8">
            <a href="/r640-8x25">
              <h2 class="product-title">Refurbished Dell PowerEdge R640 8x2.5</h2>
            </a>
            <span class="price">$610.00</span>
          </article>
        </li>
      </ul>
    </main>
    """

    def fetch_page(url: str):
        calls.append(url)
        if url == catalogue_url:
            return BeautifulSoup(catalogue_html, "lxml")
        if url == detail_url:
            return BeautifulSoup(detail_html, "lxml")
        return None

    scraper.fetch_page = fetch_page
    record = scraper._scrape_model("Dell PowerEdge R740", "servers")

    assert record is not None
    assert record["active_listings"] == 2
    assert {item["price"] for item in record["price_observations"]} == {730.0, 525.0}
    assert {item["price_basis"] for item in record["price_observations"]} == {
        "configuration_starting_price"
    }
    assert {item["condition_group"] for item in record["price_observations"]} == {
        "refurbished"
    }
    assert all(item["source"] == "servermonkey" for item in record["price_observations"])
    assert detail_url in calls
    assert calls.count(catalogue_url) == 1
    assert calls.count(detail_url) == 1
    assert not any("/search?type=product" in url for url in calls)


def test_servermonkey_model_lookup_requires_all_model_tokens() -> None:
    catalogue = BeautifulSoup(
        """
        <a href="/r740.html">Dell PowerEdge R740</a>
        <a href="/r640.html">Dell PowerEdge R640</a>
        """,
        "lxml",
    )

    assert ITADScraper._find_model_page_url(
        catalogue,
        "Dell PowerEdge R740",
        "https://www.servermonkey.com",
    ) == "https://www.servermonkey.com/r740.html"
    assert ITADScraper._find_model_page_url(
        catalogue,
        "Dell PowerEdge R750",
        "https://www.servermonkey.com",
    ) is None

    hpe_catalogue = BeautifulSoup(
        '<a href="/dl380.html">HPE ProLiant DL380</a>',
        "lxml",
    )
    assert ITADScraper._matches_model(
        "HP ProLiant DL380",
        hpe_catalogue.get_text(" ", strip=True),
    )


def test_pcliquidations_fallback_reads_product_slug_and_plain_text_sale_price() -> None:
    scraper = ITADScraper(delay_range=(0, 0))
    soup = BeautifulSoup(
        """
        <main>
          <span class="site-promo">Special offer $99.99</span>
          <div class="catalog-tile">
            <a href="/p148744-dell-poweredge-r340-rack">
              <img alt="Dell PowerEdge R340 Rack Server" />
            </a>
            <div>USD$514.95</div>
            <div>Was $1,312.99</div>
            <div>Refurbished - Grade B</div>
          </div>
        </main>
        """,
        "lxml",
    )

    records = scraper._extract_html_observations(
        soup,
        "pcliquidations",
        "https://www.pcliquidations.com",
        "Dell PowerEdge R340",
    )

    assert len(records) == 1
    assert records[0]["price"] == 514.95
    assert records[0]["currency"] == "USD"
    assert records[0]["listing_url"] == (
        "https://www.pcliquidations.com/p148744-dell-poweredge-r340-rack"
    )



def test_liquidation_affiliate_link_is_only_attached_when_configured(monkeypatch) -> None:
    html = """
    <a href="/auction/view?id=456">Servers, 10 Units, MSRP $12,000</a>
    <div>Current Bid: $250.00</div><div>Est. Retail: $12,000.00</div>
    """
    soup = BeautifulSoup(html, "lxml")
    card = PalletScraper._find_liquidation_cards(soup)[0]
    scraper = PalletScraper(delay_range=(0, 0))

    monkeypatch.setenv(
        "LIQUIDATION_AFFILIATE_URL",
        "https://publisher.example.test/approved-cj-tracking-link",
    )
    liquidation = scraper._extract_listing_data(
        card, "Liquidation.com", "https://www.liquidation.com"
    )
    direct = scraper._extract_listing_data(
        card, "DirectLiquidation", "https://www.directliquidation.com"
    )

    assert liquidation is not None
    assert liquidation["affiliate_tracked"] is True
    assert liquidation["affiliate_url"] == (
        "https://publisher.example.test/approved-cj-tracking-link"
    )
    assert liquidation["source_url"].endswith("/auction/view?id=456")
    assert direct is not None
    assert direct["affiliate_tracked"] is False
    assert direct["affiliate_url"] is None


def test_liquidation_listing_has_no_affiliate_link_without_approved_url(monkeypatch) -> None:
    monkeypatch.delenv("LIQUIDATION_AFFILIATE_URL", raising=False)
    scraper = PalletScraper(delay_range=(0, 0))
    soup = BeautifulSoup(
        '<a href="/auction/view?id=789">Laptops, 10 Units, MSRP $5,000</a>'
        '<div>Current Bid: $100</div><div>Est. Retail: $5,000</div>',
        "lxml",
    )
    card = PalletScraper._find_liquidation_cards(soup)[0]
    listing = scraper._extract_listing_data(
        card, "Liquidation.com", "https://www.liquidation.com"
    )

    assert listing is not None
    assert listing["affiliate_tracked"] is False
    assert listing["affiliate_url"] is None


def test_ebay_browse_api_collects_only_real_liquidation_pallet_listings(monkeypatch) -> None:
    monkeypatch.setenv("EBAY_CLIENT_ID", "client")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "secret")
    monkeypatch.delenv("EBAY_CAMPAIGN_ID", raising=False)
    scraper = PalletScraper(delay_range=(0, 0))
    scraper._throttle = lambda: None

    token_response = Mock()
    token_response.json.return_value = {"access_token": "token", "expires_in": 7200}
    token_response.raise_for_status.return_value = None

    search_response = Mock()
    search_response.headers = {"Date": "Fri, 18 Dec 2026 12:00:00 GMT"}
    search_response.json.return_value = {
        "itemSummaries": [
            {
                "itemId": "v1|PALLET-123|0",
                "title": "Customer Returns Liquidation Pallet - 120 Units",
                "price": {"value": "450.00", "currency": "USD"},
                "buyingOptions": ["FIXED_PRICE"],
                "condition": "Used",
                "itemWebUrl": "https://www.ebay.com/itm/PALLET-123",
                "itemEndDate": "2026-12-25T12:00:00.000Z",
            },
            {
                "itemId": "v1|PALLET-456|0",
                "title": "Wholesale Overstock Pallet of Electronics",
                "currentBidPrice": {"value": "275.00", "currency": "USD"},
                "price": {"value": "275.00", "currency": "USD"},
                "buyingOptions": ["AUCTION"],
                "condition": "Used",
                "itemWebUrl": "https://www.ebay.com/itm/PALLET-456",
            },
            {
                "itemId": "v1|WOOD-1|0",
                "title": "Wooden shipping pallet",
                "price": {"value": "22.00", "currency": "USD"},
                "buyingOptions": ["FIXED_PRICE"],
                "itemWebUrl": "https://www.ebay.com/itm/WOOD-1",
            },
            {
                "itemId": "v1|CAD-1|0",
                "title": "Liquidation pallet of customer returns",
                "price": {"value": "300.00", "currency": "CAD"},
                "buyingOptions": ["FIXED_PRICE"],
                "itemWebUrl": "https://www.ebay.com/itm/CAD-1",
            },
        ]
    }
    search_response.raise_for_status.return_value = None

    with patch.object(scraper.session, "post", return_value=token_response) as post_mock, patch.object(
        scraper.session, "get", return_value=search_response
    ) as get_mock:
        records = scraper._fetch_ebay_pallets()

    assert post_mock.call_count == 1
    assert get_mock.call_count == 4
    assert len(records) == 2

    fixed_price = next(item for item in records if item["auction_id"] == "EBAY-v1-PALLET-123-0")
    auction = next(item for item in records if item["auction_id"] == "EBAY-v1-PALLET-456-0")
    assert fixed_price["ask_price"] == 450.0
    assert fixed_price["current_bid"] is None
    assert fixed_price["total_msrp"] is None
    assert fixed_price["number_of_items"] == 120
    assert fixed_price["condition"] == "Used"
    assert fixed_price["source_url"] == "https://www.ebay.com/itm/PALLET-123"
    assert auction["ask_price"] is None
    assert auction["current_bid"] == 275.0
    assert auction["price_basis"] == "current_bid"


def test_liquidation_com_crawler_is_disabled_without_authorized_feed() -> None:
    assert PalletScraper.SOURCES["liquidation_com"]["enabled"] is False


def test_ebay_pallet_collector_requires_github_actions_credentials(monkeypatch) -> None:
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = PalletScraper(delay_range=(0, 0))

    with patch.object(scraper.session, "post") as post_mock:
        assert scraper._fetch_ebay_pallets() == []

    post_mock.assert_not_called()
