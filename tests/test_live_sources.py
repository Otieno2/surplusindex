from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from scrapers.itad_scraper import ITADScraper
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
            "ItemName": "Dell servers and switches",
            "HighBidAmount": "$250.00",
            "BiddersCount": 2,
            "LotInfo": [{"LotSequence": 1}],
            "ItemDescURL": "https://gsaauctions.gov/item/A1/7",
        }]
    }
    response.raise_for_status.return_value = None
    with patch.object(scraper.session, "get", return_value=response):
        records = scraper._fetch_gsa("/assets/gsaauctions/v2/auctions")
    assert records[0]["auction_id"] == "GSA-A1-7"
    assert records[0]["current_bid"] == 250.0
    assert records[0]["source_url"].endswith("A1/7")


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
