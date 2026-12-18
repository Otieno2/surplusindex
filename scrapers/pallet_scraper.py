"""Scraper for liquidation pallet auctions across major platforms."""

import logging
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from scrapers.base_scraper import BaseScraper

logger = logging.getLogger(__name__)


class PalletScraper(BaseScraper):
    """Scrapes pallet auction listings from liquidation platforms.

    Targets public search/category pages. Extracts:
    - Auction ID, title, platform
    - Total MSRP, current bid
    - Number of items, end time
    - Category/condition
    """

    SOURCES = {
        "liquidation_com": {
            "base_url": "https://www.liquidation.com",
            "enabled": False,
            "disabled_reason": "The marketplace user agreement prohibits spiders, crawlers, and data mining. Re-enable only with an authorized feed or written permission.",
            "categories": [
                "/wholesale-computers.html",
                "/consumer-electronics.html",
                "/general-merchandise.html",
            ],
        },
        "directliquidation": {
            "base_url": "https://www.directliquidation.com",
            "categories": [
                "/search?sort=newestListings",
                "/electronics",
            ],
        },
        "gsa": {
            "base_url": "https://api.gsa.gov",
            "categories": ["/assets/gsaauctions/v2/auctions"],
        },
    }

    def get_source_name(self) -> str:
        return "Liquidation Pallet Auctions"

    def scrape(self) -> list[dict[str, Any]]:
        """Scrape all configured pallet auction sources."""
        all_listings: list[dict[str, Any]] = []

        for source_name, config in self.SOURCES.items():
            if config.get("enabled", True) is False:
                logger.info(
                    "Skipping %s: %s",
                    source_name,
                    config.get("disabled_reason", "source is disabled"),
                )
                continue
            logger.info("Scraping %s...", source_name)
            for category_path in config["categories"]:
                if source_name == "gsa":
                    listings = self._fetch_gsa(category_path)
                    all_listings.extend(listings)
                    logger.info("Found %d listings from GSA Auctions", len(listings))
                    continue

                url = urljoin(config["base_url"], category_path)
                soup = self.fetch_page(url)
                if soup is None:
                    logger.warning("Failed to fetch %s", url)
                    continue

                parser = getattr(self, f"_parse_{source_name}", None)
                if parser:
                    listings = parser(soup, config["base_url"], category_path)
                    all_listings.extend(listings)
                    logger.info("Found %d listings from %s%s", len(listings), source_name, category_path)

        ebay_listings = self._fetch_ebay_pallets()
        all_listings.extend(ebay_listings)
        logger.info("Collected %d eligible liquidation-pallet listings from eBay", len(ebay_listings))

        self.close()
        return all_listings

    def _fetch_ebay_pallets(self) -> list[dict[str, Any]]:
        """Collect pallet listings through eBay's official Browse API.

        Only listings whose titles identify both a pallet and liquidation-type
        inventory are retained. Fixed-price listings remain asking prices;
        auction listings remain current bids. Currency is never inferred.
        """
        client_id = os.getenv("EBAY_CLIENT_ID", "").strip()
        client_secret = os.getenv("EBAY_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            logger.warning(
                "eBay pallet collection is disabled: configure EBAY_CLIENT_ID and "
                "EBAY_CLIENT_SECRET as GitHub Actions secrets."
            )
            return []

        try:
            self._throttle()
            token_response = self.session.post(
                "https://api.ebay.com/identity/v1/oauth2/token",
                auth=(client_id, client_secret),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "grant_type": "client_credentials",
                    "scope": "https://api.ebay.com/oauth/api_scope",
                },
                timeout=30,
            )
            token_response.raise_for_status()
            token = token_response.json()["access_token"]
        except (KeyError, OSError, requests.RequestException, ValueError) as exc:
            logger.warning("Could not obtain an eBay Browse API token for pallet collection: %s", exc)
            return []

        request_headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        }
        campaign_id = os.getenv("EBAY_CAMPAIGN_ID", "").strip()
        if campaign_id and re.fullmatch(r"\d{10}", campaign_id):
            request_headers["X-EBAY-C-ENDUSERCTX"] = (
                f"affiliateCampaignId={campaign_id},affiliateReferenceId=surplusindex-pallets"
            )

        queries = (
            "liquidation pallet",
            "customer returns pallet",
            "overstock pallet",
            "shelf pulls pallet",
        )
        collected: dict[str, dict[str, Any]] = {}
        for query in queries:
            try:
                self._throttle()
                response = self.session.get(
                    "https://api.ebay.com/buy/browse/v1/item_summary/search",
                    params={"q": query, "limit": 50},
                    headers=request_headers,
                    timeout=30,
                )
                response.raise_for_status()
                payload = response.json()
            except (OSError, requests.RequestException, ValueError) as exc:
                logger.warning("eBay pallet search failed for %r: %s", query, exc)
                continue

            observed_at = response.headers.get("Date") or datetime.now(timezone.utc).isoformat()
            for item in payload.get("itemSummaries", []):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                lowered = title.casefold()
                liquidation_terms = (
                    "liquidation",
                    "return",
                    "returns",
                    "overstock",
                    "shelf pull",
                    "shelf pulls",
                    "wholesale",
                    "salvage",
                    "mixed merchandise",
                )
                if "pallet" not in lowered or not any(term in lowered for term in liquidation_terms):
                    continue

                item_id = str(item.get("itemId") or "").strip()
                listing_url = str(item.get("itemAffiliateWebUrl") or item.get("itemWebUrl") or "").strip()
                if not item_id or not listing_url:
                    continue

                buying_options = {
                    str(value).upper() for value in (item.get("buyingOptions") or [])
                }
                is_auction = "AUCTION" in buying_options
                price_info = (
                    item.get("currentBidPrice") or item.get("price") or {}
                    if is_auction
                    else item.get("price") or {}
                )
                try:
                    price = float(str(price_info.get("value") or "").replace(",", ""))
                except (TypeError, ValueError):
                    continue
                currency = str(price_info.get("currency") or "").upper()
                if currency != "USD" or not 1.0 < price < 500000.0:
                    continue

                count_match = re.search(
                    r"\b(\d{1,5})\s*(?:units|items|pcs|pieces)\b",
                    title,
                    re.IGNORECASE,
                )
                category = self._classify_ebay_pallet_category(title)
                condition = str(item.get("condition") or item.get("conditionDescription") or "Unspecified")
                end_time = str(item.get("itemEndDate") or "") or None
                try:
                    bid_count = int(item["bidCount"]) if item.get("bidCount") is not None else None
                except (TypeError, ValueError):
                    bid_count = None

                record = {
                    "auction_id": f"EBAY-{re.sub(r'[^A-Za-z0-9]+', '-', item_id).strip('-')}",
                    "title": title,
                    "platform": "eBay",
                    "category": category,
                    "total_msrp": None,
                    "current_bid": round(price, 2) if is_auction else None,
                    "ask_price": None if is_auction else round(price, 2),
                    "price_currency": currency,
                    "price_basis": "current_bid" if is_auction else "listing_asking_price",
                    "spread": None,
                    "spread_pct": None,
                    "number_of_items": int(count_match.group(1)) if count_match else None,
                    "cost_per_unit": None,
                    "condition": condition,
                    "hours_remaining": self._estimate_hours_remaining(end_time),
                    "num_bids": bid_count,
                    "end_time": end_time,
                    "scraped_at": observed_at,
                    "source_url": listing_url,
                    "affiliate_url": item.get("itemAffiliateWebUrl") or None,
                    "affiliate_tracked": bool(item.get("itemAffiliateWebUrl")),
                    "item_location": item.get("itemLocation") or {},
                }
                collected[item_id] = record

        return list(collected.values())

    @staticmethod
    def _classify_ebay_pallet_category(title: str) -> str:
        """Assign a broad browse category without inferring pallet contents."""
        value = title.casefold()
        if any(word in value for word in ("electronics", "laptop", "computer", "phone", "tablet", "tv")):
            return "electronics"
        if any(word in value for word in ("clothing", "apparel", "shoes", "fashion")):
            return "apparel"
        if any(word in value for word in ("furniture", "home goods", "household")):
            return "home-goods"
        return "general-merchandise"

    def _parse_liquidation_com(
        self, soup: BeautifulSoup, base_url: str, category_path: str
    ) -> list[dict[str, Any]]:
        listings: list[dict[str, Any]] = []
        cards = self._find_liquidation_cards(soup)

        for card in cards:
            if not isinstance(card, Tag):
                continue
            listing = self._extract_listing_data(card, "Liquidation.com", base_url)
            if listing:
                listing["category"] = category_path.strip("/").split("/")[-1]
                listings.append(listing)

        return listings

    def _parse_directliquidation(
        self, soup: BeautifulSoup, base_url: str, category_path: str
    ) -> list[dict[str, Any]]:
        listings: list[dict[str, Any]] = []
        cards = self._find_direct_liquidation_cards(soup)

        for card in cards:
            if not isinstance(card, Tag):
                continue
            listing = self._extract_listing_data(card, "DirectLiquidation", base_url)
            if listing:
                listing["category"] = category_path.strip("/").split("/")[-1]
                listings.append(listing)

        return listings

    def _parse_bstock(
        self, soup: BeautifulSoup, base_url: str, category_path: str
    ) -> list[dict[str, Any]]:
        listings: list[dict[str, Any]] = []
        cards = soup.select(".listing-card, .auction-card, [data-lot-id]")

        for card in cards:
            if not isinstance(card, Tag):
                continue
            listing = self._extract_listing_data(card, "B-Stock", base_url)
            if listing:
                listing["category"] = "general"
                listings.append(listing)

        return listings

    @staticmethod
    def _find_liquidation_cards(soup: BeautifulSoup) -> list[Tag]:
        cards: list[Tag] = []
        seen: set[str] = set()
        for link in soup.select("a[href*='/auction/view?id=']"):
            href = str(link.get("href", ""))
            if href in seen:
                continue
            seen.add(href)
            container = link.find_parent(
                lambda tag: isinstance(tag, Tag)
                and "Current Bid" in tag.get_text(" ", strip=True)
            )
            cards.append(container or link.parent)
        return cards

    @staticmethod
    def _find_direct_liquidation_cards(soup: BeautifulSoup) -> list[Tag]:
        cards = soup.select(".listing-card, .product-item, [data-listing-id]")
        if cards:
            return [card for card in cards if isinstance(card, Tag)]
        return [
            link.find_parent("article") or link.parent
            for link in soup.select("a[href*='/listing'], a[href*='/product']")
        ]

    @staticmethod
    def _gsa_value(item: dict[str, Any], *keys: str) -> Any:
        """Return the first populated GSA API field across supported key casing."""
        for key in keys:
            value = item.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if not text or text.casefold() in {"null", "none", "nan"}:
                continue
            return value
        return None

    @staticmethod
    def _normalize_gsa_zip(value: Any) -> str | None:
        """Normalize the numeric ZIP field, including API values suffixed with 'null'."""
        if value is None:
            return None
        digits = re.sub(r"\D", "", str(value))
        if not digits or len(digits) > 9:
            return None
        if len(digits) <= 5:
            return digits.zfill(5)
        return digits if len(digits) == 9 else None

    def _fetch_gsa(self, path: str) -> list[dict[str, Any]]:
        """Fetch GSA lot and sale fields using the GSA field-reference names."""
        api_key = os.getenv("GSA_API_KEY", "DEMO_KEY")
        url = f"{self.SOURCES['gsa']['base_url']}{path}"
        try:
            self._throttle()
            response = self.session.get(
                url,
                params={"api_key": api_key, "format": "JSON"},
                headers=self.headers,
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("GSA Auctions API failed: %s", exc)
            return []

        listings: list[dict[str, Any]] = []
        for item in payload.get("Results", payload.get("results", [])):
            title = str(
                self._gsa_value(item, "itemName", "ItemName") or "GSA surplus lot"
            ).strip()
            if not title:
                continue

            raw_high_bid = self._gsa_value(item, "highBidAmount", "HighBidAmount")
            high_bid = self._parse_money(raw_high_bid) if raw_high_bid is not None else None

            sale_no = self._gsa_value(item, "saleNo", "SaleNo") or "unknown"
            lot_no = self._gsa_value(item, "lotNo", "LotNo") or "unknown"
            raw_lot_sequence = self._gsa_value(item, "lotSequence", "LotSequence")
            try:
                lot_sequence = int(raw_lot_sequence) if raw_lot_sequence is not None else None
            except (TypeError, ValueError):
                lot_sequence = None

            start_time = self._gsa_value(item, "aucStartDt", "AucStartDt")
            end_time = self._gsa_value(item, "aucEndDt", "AucEndDt")
            status_keys = ("auctionStatus", "AuctionStatus")
            raw_status = self._gsa_value(item, *status_keys)
            if raw_status is None and any(key in item for key in status_keys):
                # The GSA field reference defines a blank status as Scheduled.
                auction_status = "Scheduled"
            else:
                status_code = str(raw_status).strip().upper() if raw_status is not None else ""
                auction_status = {"A": "Active", "P": "Preview"}.get(
                    status_code, str(raw_status).strip() if raw_status is not None else None
                )

            property_agency = self._gsa_value(item, "propertyAddr1", "PropertyAddr1")
            property_address_line2 = self._gsa_value(item, "propertyAddr2", "PropertyAddr2")
            property_street_address = self._gsa_value(item, "propertyAddr3", "PropertyAddr3")
            property_address = ", ".join(
                str(value).strip()
                for value in (property_agency, property_address_line2, property_street_address)
                if value is not None and str(value).strip()
            ) or None

            location_org = self._gsa_value(item, "locationOrg", "LocationOrg")
            location_street = self._gsa_value(item, "locationStAddr", "LocationStAddr")
            location_city = self._gsa_value(item, "locationCity", "LocationCity")
            location_state = self._gsa_value(item, "locationST", "LocationST")
            location_zip = self._normalize_gsa_zip(
                self._gsa_value(item, "locationZip", "LocationZip")
            )
            property_city = self._gsa_value(item, "propertyCity", "PropertyCity")
            property_state = self._gsa_value(item, "propertyState", "PropertyState")
            property_zip = self._normalize_gsa_zip(
                self._gsa_value(item, "propertyZip", "PropertyZip")
            )

            instructions = [
                str(value).strip()
                for value in (
                    self._gsa_value(item, "instruction1", "Instruction1"),
                    self._gsa_value(item, "instruction2", "Instruction2"),
                    self._gsa_value(item, "instruction3", "Instruction3"),
                )
                if value is not None and str(value).strip()
            ]
            raw_reserve = self._gsa_value(item, "reserve", "Reserve")
            raw_increment = self._gsa_value(item, "aucIncrement", "AucIncrement")
            raw_bidders = self._gsa_value(item, "biddersCount", "BiddersCount")
            raw_inactivity = self._gsa_value(item, "inactivityTime", "InactivityTime")
            raw_url = self._gsa_value(item, "itemDescURL", "ItemDescURL")
            raw_image = self._gsa_value(item, "imageURL", "ImageURL")
            raw_contract_officer = self._gsa_value(item, "contractOfficer", "ContractOfficer")
            raw_contract_email = self._gsa_value(item, "cOEmail", "COEmail")
            raw_contract_phone = self._gsa_value(item, "cOPhone", "COPhone")

            try:
                sale_bidders_count = int(raw_bidders) if raw_bidders is not None else None
            except (TypeError, ValueError):
                sale_bidders_count = None
            try:
                inactivity_time = int(raw_inactivity) if raw_inactivity is not None else None
            except (TypeError, ValueError):
                inactivity_time = None

            listings.append({
                "auction_id": f"GSA-{sale_no}-{lot_no}",
                "title": title,
                "platform": "GSA Auctions",
                "total_msrp": None,
                "current_bid": high_bid,
                "spread": None,
                "spread_pct": None,
                # The documented GSA auction fields do not provide a reliable item count.
                "number_of_items": None,
                "cost_per_unit": None,
                "condition": None,
                "hours_remaining": self._estimate_hours_remaining(end_time),
                "end_time": end_time,
                "start_time": start_time,
                "auction_status": auction_status,
                "lot_sequence": lot_sequence,
                "lot_description": self._gsa_value(item, "lotDescript", "LotDescript"),
                # The fields below describe the sale or pickup/property location, not a
                # per-lot retail valuation or condition.
                "sale_location": self._gsa_value(item, "saleLocation", "SaleLocation"),
                "sale_bidders_count": sale_bidders_count,
                "num_bids": None,
                "agency_name": self._gsa_value(item, "agencyName", "AgencyName"),
                "bureau_name": self._gsa_value(item, "bureauName", "BureauName"),
                "property_agency": property_agency,
                "property_address_line2": property_address_line2,
                "property_street_address": property_street_address,
                "property_address": property_address,
                "property_city": property_city,
                "property_state": property_state,
                "property_zip": property_zip,
                "location_org": location_org,
                "location_street": location_street,
                "location_city": location_city,
                "location_state": location_state,
                "location_zip": location_zip,
                "reserve_amount": self._parse_money(raw_reserve) if raw_reserve is not None else None,
                "bid_increment": self._parse_money(raw_increment) if raw_increment is not None else None,
                "inactivity_time": inactivity_time,
                "instructions": instructions,
                "contract_officer": raw_contract_officer,
                "contract_officer_email": raw_contract_email,
                "contract_officer_phone": raw_contract_phone,
                "image_url": raw_image,
                "scraped_at": datetime.now(timezone.utc).isoformat(),
                "source_url": urljoin("https://www.gsaauctions.gov/", str(raw_url)) if raw_url else "https://www.gsaauctions.gov/",
                "category": "government-surplus",
            })
        return listings

    @staticmethod
    def _parse_money(value: Any) -> float:
        match = re.search(r"[\d,]+(?:\.\d+)?", str(value or ""))
        return float(match.group(0).replace(",", "")) if match else 0.0

    def _extract_listing_data(
        self, card: Tag, platform: str, base_url: str
    ) -> dict[str, Any] | None:
        """Generic extraction from a listing card element."""
        title_el = card.select_one(
            "h3, h4, .title, .lot-title, .listing-title, [class*='title'], "
            "a[href*='/auction/view?id=']"
        )
        title = title_el.get_text(strip=True) if title_el else None
        if not title:
            return None

        auction_id = (
            card.get("data-auction-id")
            or card.get("data-listing-id")
            or card.get("data-lot-id")
            or self._generate_id(platform, title)
        )

        msrp = self._extract_price(card, ["msrp", "retail", "original"])
        current_bid = self._extract_price(card, ["bid", "price", "current"])
        text = card.get_text(" ", strip=True)
        msrp = msrp or self._extract_labeled_money(text, ["Est. Retail", "MSRP", "Retail"])
        current_bid = current_bid or self._extract_labeled_money(text, ["Current Bid", "Current Price"])
        item_count = self._extract_number(card, ["items", "units", "quantity", "count"])
        end_time = self._extract_end_time(card)

        if not msrp and not current_bid:
            return None

        msrp_val = msrp or 0.0
        bid_val = current_bid or 0.0
        spread = msrp_val - bid_val if msrp_val > bid_val else 0.0
        spread_pct = (spread / msrp_val * 100) if msrp_val > 0 else 0.0
        cost_per_unit = bid_val / item_count if item_count and item_count > 0 else 0.0

        condition = self._extract_condition(card)
        hours_remaining = self._estimate_hours_remaining(end_time)
        link = card.select_one("a[href]")
        source_url = urljoin(base_url, str(link["href"])) if link and link.get("href") else base_url
        # Only use a publisher-generated tracking destination supplied after
        # Liquidation.com/CJ approval. Never manufacture affiliate URLs.
        affiliate_url = (
            os.getenv("LIQUIDATION_AFFILIATE_URL", "").strip()
            if platform.casefold() == "liquidation.com"
            else ""
        )

        return {
            "auction_id": str(auction_id),
            "title": title,
            "platform": platform,
            "total_msrp": round(msrp_val, 2),
            "current_bid": round(bid_val, 2),
            "spread": round(spread, 2),
            "spread_pct": round(spread_pct, 1),
            "number_of_items": item_count or 1,
            "cost_per_unit": round(cost_per_unit, 2),
            "condition": condition,
            "hours_remaining": hours_remaining,
            "num_bids": self._extract_number(card, ["bids", "bid-count"]) or 0,
            "end_time": end_time,
            "scraped_at": datetime.now(timezone.utc).isoformat(),
            "source_url": source_url,
            "affiliate_url": affiliate_url or None,
            "affiliate_tracked": bool(affiliate_url),
        }

    def _extract_price(self, card: Tag, keywords: list[str]) -> float | None:
        for kw in keywords:
            el = card.select_one(f"[class*='{kw}'], [data-{kw}]")
            if el:
                text = el.get_text(strip=True)
                match = re.search(r"[\$£€]?([\d,]+\.?\d*)", text)
                if match:
                    return float(match.group(1).replace(",", ""))
            attr_val = card.get(f"data-{kw}")
            if attr_val:
                try:
                    return float(str(attr_val).replace(",", "").replace("$", ""))
                except ValueError:
                    pass
        return None

    @staticmethod
    def _extract_labeled_money(text: str, labels: list[str]) -> float | None:
        label_pattern = "|".join(re.escape(label) for label in labels)
        match = re.search(
            rf"(?:{label_pattern})\s*:?\s*\$?([\d,]+(?:\.\d+)?)",
            text,
            re.IGNORECASE,
        )
        return float(match.group(1).replace(",", "")) if match else None

    def _extract_number(self, card: Tag, keywords: list[str]) -> int | None:
        for kw in keywords:
            el = card.select_one(f"[class*='{kw}'], [data-{kw}]")
            if el:
                text = el.get_text(strip=True)
                match = re.search(r"(\d+)", text)
                if match:
                    return int(match.group(1))
        text = card.get_text()
        patterns = [r"(\d+)\s*(?:items|units|pcs|pieces)", r"Lot of (\d+)"]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                return int(match.group(1))
        return None

    def _extract_end_time(self, card: Tag) -> str | None:
        time_el = card.select_one("time, [data-end-time], [class*='countdown'], [class*='timer']")
        if time_el:
            datetime_attr = time_el.get("datetime")
            if datetime_attr:
                return str(datetime_attr)
            data_end = time_el.get("data-end-time")
            if data_end:
                return str(data_end)
        return None

    @staticmethod
    def _extract_condition(card: Tag) -> str:
        """Extract condition label from the card."""
        cond_el = card.select_one("[class*='condition'], [data-condition]")
        if cond_el:
            attr = cond_el.get("data-condition")
            if attr:
                return str(attr)
            return cond_el.get_text(strip=True)
        text = card.get_text()
        for label in ["Like New", "Refurbished", "Used", "As-Is", "Salvage", "New"]:
            if label.lower() in text.lower():
                return label
        return "Mixed"

    @staticmethod
    def _estimate_hours_remaining(end_time: str | None) -> int:
        """Estimate hours remaining from an ISO end_time string."""
        if not end_time:
            return 0
        try:
            end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
            delta = end_dt - datetime.now(timezone.utc)
            return max(int(delta.total_seconds() / 3600), 0)
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _generate_id(platform: str, title: str) -> str:
        slug = re.sub(r"[^a-z0-9]", "", title.lower()[:20])
        return f"{platform[:3].upper()}-{slug}-{int(datetime.now(timezone.utc).timestamp()) % 100000}"
