"""Scraper for IT Asset Disposition (ITAD) hardware pricing — the 'Blue Book' index."""

import logging
import os
import re
from datetime import datetime, timezone
from statistics import median
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from scrapers.base_scraper import BaseScraper

logger = logging.getLogger(__name__)


# Enterprise hardware categories with common models to track
HARDWARE_CATEGORIES = {
    "servers": {
        "models": [
            "Dell PowerEdge R740",
            "Dell PowerEdge R640",
            "Dell PowerEdge R750",
            "Dell PowerEdge R650",
            # Additional exact models observed in the live PCLiquidations server catalogue.
            "Dell PowerEdge R340",
            "Dell PowerEdge R730",
            "Dell PowerEdge T320",
            "HP ProLiant DL120 G5",
            "HP ProLiant DL380 Gen9",
            "IBM X3250 M3",
            "Supermicro 5018D-MTF",
            "Supermicro SYS-5019A-FTN4",
            "HP ProLiant DL380 Gen10",
            "HP ProLiant DL360 Gen10",
            "HP ProLiant DL380 Gen11",
            "Lenovo ThinkSystem SR650",
            "Lenovo ThinkSystem SR630",
            "Cisco UCS C220 M5",
            "Cisco UCS C240 M5",
            "Supermicro SYS-6029P",
        ],
        "keywords": ["rack server", "tower server", "blade server"],
    },
    "networking": {
        "models": [
            "Cisco Catalyst 9300",
            "Cisco Catalyst 9200",
            "Cisco Nexus 9000",
            "Cisco ISR 4431",
            "Cisco ASR 1001-X",
            "Juniper EX4300",
            "Juniper SRX340",
            "Arista 7050X",
            "HP Aruba 2930F",
            "Meraki MS250",
            "Ubiquiti USW-Pro-48",
            "Fortinet FortiGate 60F",
        ],
        "keywords": ["network switch", "router", "firewall", "access point"],
    },
    "storage": {
        "models": [
            "Dell EMC PowerStore",
            "NetApp FAS2750",
            "NetApp AFF A250",
            "HPE MSA 2060",
            "Pure Storage FlashArray",
            "Synology RS1221+",
            "QNAP TS-873A",
            "Dell EqualLogic PS6210",
        ],
        "keywords": ["SAN", "NAS", "storage array", "JBOD"],
    },
    "workstations": {
        "models": [
            "Dell Precision 5820",
            "Dell Precision 7920",
            "HP Z6 G4",
            "HP Z8 G4",
            "Lenovo ThinkStation P520",
            "Lenovo ThinkStation P920",
            "Apple Mac Pro 2019",
        ],
        "keywords": ["workstation", "professional desktop"],
    },
    "memory": {
        "models": [
            "DDR4 32GB ECC RDIMM",
            "DDR4 64GB ECC RDIMM",
            "DDR4 16GB ECC RDIMM",
            "DDR5 32GB ECC RDIMM",
            "DDR5 64GB ECC RDIMM",
            "DDR4 32GB SODIMM",
            "DDR4 16GB Desktop",
            "DDR4 8GB Desktop",
            "DDR3 8GB Desktop",
            "DDR3 4GB Desktop",
        ],
        "keywords": ["RAM", "memory module", "DIMM", "SODIMM"],
    },
    "processors": {
        "models": [
            "Intel Xeon Gold 6248",
            "Intel Xeon Gold 6258R",
            "Intel Xeon Silver 4214",
            "Intel Xeon Platinum 8280",
            "AMD EPYC 7742",
            "AMD EPYC 7763",
            "Intel Core i9-13900K",
            "Intel Core i7-13700K",
        ],
        "keywords": ["CPU", "processor", "Xeon", "EPYC"],
    },
    "gpus": {
        "models": [
            "NVIDIA Tesla V100",
            "NVIDIA A100 40GB",
            "NVIDIA A100 80GB",
            "NVIDIA RTX A6000",
            "NVIDIA RTX 4090",
            "NVIDIA RTX 3090",
            "NVIDIA T4",
            "AMD Instinct MI250",
        ],
        "keywords": ["GPU", "graphics card", "accelerator"],
    },
}


class ITADScraper(BaseScraper):
    """Collect source-backed asking prices for used enterprise hardware.

    The index is intentionally based on observable listing asking prices, not
    completed sales. It does not infer MSRP, bulk prices, depreciation, or demand.
    """

    SOURCES = {
        "pcliquidations": {
            "base_url": "https://www.pcliquidations.com",
            "enabled": False,
            "disabled_reason": "Automated access is prohibited by the site terms without a separate written agreement.",
            "search_path": "/refurbished-servers",
            "search_by_model": False,
            "categories": ("servers",),
        },
        "servermonkey": {
            "base_url": "https://www.servermonkey.com",
            "enabled": False,
            "disabled_reason": "The current collector receives HTTP 403; no attempt will be made to bypass that restriction.",
            "search_path": "/dell-rack-server",
            "search_by_model": False,
            "model_detail_pages": True,
            "categories": ("servers",),
        },
    }

    PRODUCT_CARD_SELECTORS = (
        "[data-product-id]",
        "[data-sku]",
        ".product-card",
        ".product-item",
        ".productGrid-item",
        ".product-listing",
        "li.product",
        "article.product",
    )
    PRICE_SELECTORS = (
        '[itemprop="price"]',
        "[data-price]",
        ".sale-price",
        ".product-price",
        ".price",
        "[class*='price']",
    )

    def get_source_name(self) -> str:
        return "IT Asset Disposition Hardware Asking Price Index"

    def scrape(self) -> list[dict[str, Any]]:
        """Scrape each configured hardware model from available sources."""
        all_records: list[dict[str, Any]] = []
        try:
            for category, config in HARDWARE_CATEGORIES.items():
                logger.info("Scraping category: %s", category)
                for model in config["models"]:
                    record = self._scrape_model(model, category)
                    if record:
                        all_records.append(record)
                        logger.info(
                            "Collected %d asking-price observations for %s",
                            record["active_listings"],
                            model,
                        )
        finally:
            self.close()
        return all_records

    @staticmethod
    def _model_tokens(value: str) -> set[str]:
        tokens = set(re.findall(r"[a-z0-9]+", value.lower()))
        # ServerMonkey labels Hewlett Packard Enterprise as HPE while the
        # tracked catalogue historically uses HP.
        if "hpe" in tokens:
            tokens.remove("hpe")
            tokens.add("hp")
        return tokens

    @classmethod
    def _find_model_page_url(
        cls,
        catalogue: BeautifulSoup,
        model: str,
        base_url: str,
    ) -> str | None:
        """Find a direct product/model page link using the strict model matcher."""
        matches: list[str] = []
        for anchor in catalogue.select("a[href]"):
            label = anchor.get_text(" ", strip=True) or str(
                anchor.get("title") or anchor.get("aria-label") or ""
            )
            if not cls._matches_model(model, label):
                # Some catalogues show the model title beside a generic
                # "Details" link. Inspect only the nearest product-like
                # ancestors; never search the whole page for a loose match.
                for parent in anchor.parents:
                    if parent.name not in {"li", "article"}:
                        continue
                    title_node = parent.select_one(
                        "h1, h2, h3, h4, .product-title, "
                        "[itemprop='name'], [class*='title']"
                    )
                    parent_label = (
                        title_node.get_text(" ", strip=True)
                        if title_node
                        else ""
                    )
                    if cls._matches_model(model, parent_label):
                        label = parent_label
                        break
            if not cls._matches_model(model, label):
                continue
            href = str(anchor.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            url = urljoin(base_url, href)
            if url.rstrip("/") == base_url.rstrip("/"):
                continue
            if url not in matches:
                matches.append(url)
        return matches[0] if matches else None

    @classmethod
    def _matches_model(cls, model: str, title: str) -> bool:
        """Require every model token in the product title to avoid loose matches."""
        required = cls._model_tokens(model)
        available = cls._model_tokens(title)
        return bool(required) and required.issubset(available)

    @staticmethod
    def _condition_group(condition: Any) -> str:
        """Map a source condition label into a conservative comparison group."""
        value = re.sub(r"[\s_-]+", " ", str(condition or "").casefold()).strip()
        if not value or value in {"unspecified", "unknown", "n/a", "na", "none", "not specified"}:
            return "unspecified"
        if re.search(r"\b(for parts|parts only|not working|salvage|as is)\b", value):
            return "for_parts"
        if re.search(r"\b(open box|openbox)\b", value):
            return "open_box"
        if re.search(r"\b(refurbished|refurb|reconditioned|remanufactured|renewed)\b", value):
            return "refurbished"
        if re.search(r"\b(new|brand new)\b", value):
            return "new"
        if re.search(r"\b(used|pre owned|preowned|second hand|secondhand|like new|excellent|very good|good|acceptable|fair)\b", value):
            return "used"
        return "other"

    @staticmethod
    def _parse_price_and_currency(
        raw_value: str,
        currency_hint: str | None = None,
    ) -> tuple[float, str] | None:
        """Parse a price only when its currency is known."""
        raw = raw_value.strip()
        currency = (currency_hint or "").upper().strip()

        symbol_match = re.search(r"(US\$|CA\$|C\$|AU\$|A\$|£|€|\$)", raw, re.IGNORECASE)
        if symbol_match:
            symbol = symbol_match.group(1).upper()
            symbol_currencies = {
                "US$": "USD",
                "CA$": "CAD",
                "C$": "CAD",
                "AU$": "AUD",
                "A$": "AUD",
                "£": "GBP",
                "€": "EUR",
                "$": "USD",
            }
            currency = symbol_currencies.get(symbol, currency)

        amount_match = re.search(r"(?<![A-Za-z])([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])", raw)
        if not amount_match or currency not in {"USD", "CAD", "AUD", "GBP", "EUR"}:
            return None

        try:
            amount = float(amount_match.group(1).replace(",", ""))
        except ValueError:
            return None

        if not 1.0 < amount < 500000.0:
            return None
        return amount, currency

    def _extract_card_price(self, card: Tag) -> tuple[float, str] | None:
        """Extract one explicit price from a single product card."""
        currency_hint = (
            card.get("data-currency")
            or card.get("currency")
            or None
        )
        currency_node = card.select_one('[itemprop="priceCurrency"], [data-currency]')
        if currency_node is not None:
            currency_hint = (
                currency_node.get("content")
                or currency_node.get("data-currency")
                or currency_node.get_text(" ", strip=True)
                or currency_hint
            )

        seen: set[int] = set()
        for selector in self.PRICE_SELECTORS:
            for node in card.select(selector):
                if id(node) in seen:
                    continue
                seen.add(id(node))
                raw_value = (
                    node.get("content")
                    or node.get("data-price")
                    or node.get_text(" ", strip=True)
                )
                if not raw_value:
                    continue
                price = self._parse_price_and_currency(str(raw_value), str(currency_hint or ""))
                if price is not None:
                    return price

        # Some live catalogue themes render the sale price as plain text rather
        # than inside a recognised price class. Only inspect this individual
        # product card, and prefer an explicitly marked current price. Ignore
        # struck-through / old-price nodes so page-wide promotions cannot leak
        # into a listing observation.
        for node in card.find_all(string=re.compile(r"(?:USD\s*\$|US\s*\$|\$)\s*[\d,]+(?:\.\d{1,2})?")):
            parent = node.parent if isinstance(node.parent, Tag) else None
            if parent is None:
                continue
            classes = " ".join(parent.get("class", [])).casefold()
            if any(marker in classes for marker in ("old", "was", "original", "strike", "compare")):
                continue
            price = self._parse_price_and_currency(str(node), str(currency_hint or ""))
            if price is not None:
                return price
        return None

    def _extract_html_observations(
        self,
        soup: BeautifulSoup,
        source: str,
        base_url: str,
        model: str,
    ) -> list[dict[str, Any]]:
        """Extract a matching model's price from one identifiable product card.

        The PCLiquidations catalogue uses product-detail links whose paths start
        with a numeric product ID (for example, /p153496-product-name). When its
        card wrapper does not match a known selector, use that link to locate the
        smallest surrounding card containing exactly one product URL, a matching
        title, and an explicit price. This avoids treating page-wide prices as
        individual listings.
        """
        cards: list[Tag] = []
        seen_cards: set[int] = set()
        for selector in self.PRODUCT_CARD_SELECTORS:
            for candidate in soup.select(selector):
                if isinstance(candidate, Tag) and id(candidate) not in seen_cards:
                    seen_cards.add(id(candidate))
                    cards.append(candidate)

        if source.casefold() == "pcliquidations":
            product_path = re.compile(r"/p\d+(?:-|/)", re.IGNORECASE)
            for anchor in soup.select("a[href]"):
                href = str(anchor.get("href") or "").strip()
                if not product_path.search(href):
                    continue

                # A standard selector is sufficient only if that candidate
                # already contains both a matching model title and a parseable
                # price. Otherwise continue upward to find the actual card.
                already_parsed = False
                for candidate in cards:
                    if anchor not in candidate.select("a[href]"):
                        continue
                    title_node = candidate.select_one(
                        "h1, h2, h3, h4, .product-title, [itemprop='name'], [class*='title']"
                    )
                    candidate_title = (
                        title_node.get_text(" ", strip=True)
                        if title_node
                        else str(candidate.get("data-name") or candidate.get("aria-label") or "")
                    )
                    if (
                        self._matches_model(model, candidate_title)
                        and self._extract_card_price(candidate) is not None
                    ):
                        already_parsed = True
                        break
                if already_parsed:
                    continue

                parent = anchor.parent
                depth = 0
                while isinstance(parent, Tag) and parent.name not in {"body", "html"} and depth < 8:
                    parent_product_urls = {
                        str(link.get("href") or "").strip()
                        for link in parent.select("a[href]")
                        if product_path.search(str(link.get("href") or ""))
                    }
                    # A parent containing multiple product links is a grid or
                    # category wrapper, not an individual listing card.
                    if len(parent_product_urls) > 1:
                        break

                    title_node = parent.select_one(
                        "h1, h2, h3, h4, .product-title, [itemprop='name'], [class*='title']"
                    )
                    title = (
                        title_node.get_text(" ", strip=True)
                        if title_node
                        else anchor.get_text(" ", strip=True)
                        or str(anchor.get("title") or anchor.get("aria-label") or "")
                    )
                    href_path = str(anchor.get("href") or "").split("?", 1)[0]
                    slug = re.sub(r"^/p\d+[-/]", "", href_path, flags=re.IGNORECASE)
                    slug_title = re.sub(r"[-_/]+", " ", slug).strip()
                    # Current PCL catalogue cards can expose the product title
                    # only through the /p<id>-<product-slug> link, with the
                    # visible title and price rendered in generic sibling nodes.
                    if not self._matches_model(model, title) and self._matches_model(model, slug_title):
                        title = slug_title
                    if not self._matches_model(model, title):
                        # Last-resort text check remains scoped to this one
                        # product card (the loop stops before multi-product grids).
                        card_text = parent.get_text(" ", strip=True)
                        if self._matches_model(model, card_text):
                            title = slug_title if self._matches_model(model, slug_title) else card_text
                    if self._matches_model(model, title) and self._extract_card_price(parent):
                        if title_node is None:
                            parent["data-name"] = title
                        if id(parent) not in seen_cards:
                            seen_cards.add(id(parent))
                            cards.append(parent)
                        break

                    parent = parent.parent
                    depth += 1

        observations: list[dict[str, Any]] = []
        observed_at = datetime.now(timezone.utc).isoformat()
        for card in cards:
            title_node = card.select_one(
                "h1, h2, h3, h4, .product-title, [itemprop='name'], [class*='title']"
            )
            title = (
                title_node.get_text(" ", strip=True)
                if title_node
                else str(card.get("data-name") or card.get("aria-label") or "")
            )
            if not self._matches_model(model, title):
                continue

            price = self._extract_card_price(card)
            if price is None:
                continue

            price_value, currency = price
            product_link = next(
                (
                    link for link in card.select("a[href]")
                    if source.casefold() == "pcliquidations"
                    and product_path.search(str(link.get("href") or ""))
                ),
                None,
            ) if source.casefold() == "pcliquidations" else None
            link = product_link or card.select_one("a[href]")
            listing_url = urljoin(base_url, str(link.get("href"))) if link else ""
            condition_node = card.select_one(
                ".condition, [itemprop='itemCondition'], [class*='condition']"
            )
            condition = condition_node.get_text(" ", strip=True) if condition_node else "Unspecified"

            observations.append({
                "source": source,
                "title": title,
                "price": round(price_value, 2),
                "currency": currency,
                "condition": condition,
                "listing_url": listing_url,
                "listing_id": "",
                "observed_at": observed_at,
                "price_basis": "listing_asking_price",
            })

        return observations

    def _scrape_model(self, model: str, category: str) -> dict[str, Any] | None:
        """Build a price record from matching, currency-consistent observations."""
        observations = self._search_ebay_listings(model)

        page_cache = getattr(self, "_itad_source_page_cache", None)
        if page_cache is None:
            page_cache = self._itad_source_page_cache = {}

        for source_name, config in self.SOURCES.items():
            if config.get("enabled", True) is False:
                logger.info(
                    "Skipping %s: %s",
                    source_name,
                    config.get("disabled_reason", "source is disabled"),
                )
                continue
            allowed_categories = config.get("categories")
            if allowed_categories and category not in allowed_categories:
                continue
            catalogue_url = config["base_url"] + config["search_path"]
            if catalogue_url not in page_cache:
                page_cache[catalogue_url] = self.fetch_page(catalogue_url)
            catalogue = page_cache[catalogue_url]
            if catalogue is None:
                continue

            if config.get("model_detail_pages"):
                product_url = self._find_model_page_url(
                    catalogue,
                    model,
                    config["base_url"],
                )
                if not product_url:
                    logger.info(
                        "%s catalogue has no exact model page for %s",
                        source_name,
                        model,
                    )
                    continue
                if product_url not in page_cache:
                    page_cache[product_url] = self.fetch_page(product_url)
                soup = page_cache[product_url]
            else:
                soup = catalogue
                product_url = catalogue_url

            if soup is None:
                continue

            source_observations = self._extract_html_observations(
                soup,
                source_name,
                config["base_url"],
                model,
            )
            logger.info(
                "%s matched %d priced listing(s) for %s",
                source_name,
                len(source_observations),
                model,
            )
            if config.get("model_detail_pages"):
                for item in source_observations:
                    item["price_basis"] = "configuration_starting_price"
                    item["price_note"] = (
                        "Seller-published starting price for a configurable server chassis"
                    )
                    if ITADScraper._condition_group(item.get("condition")) == "unspecified":
                        if "refurbished" in str(item.get("title", "")).casefold():
                            item["condition"] = "Refurbished"
            observations.extend(source_observations)

        # The current UI and index use USD. Do not combine currencies without a
        # dated exchange-rate conversion service and an explicit conversion note.
        usd_observations = [
            item for item in observations
            if item.get("currency") == "USD"
            and isinstance(item.get("price"), (int, float))
            and 1.0 < float(item["price"]) < 500000.0
        ]

        # Deduplicate the same listing when a source repeats it on a page.
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for item in usd_observations:
            identity = str(item.get("listing_id") or item.get("listing_url") or (
                f"{item.get('title', '')}:{item.get('price')}"
            ))
            unique[(str(item.get("source", "")), identity)] = item
        observations = list(unique.values())

        if not observations:
            return None

        # Retain the seller's condition wording and assign a conservative group
        # for like-for-like price comparisons.
        grouped_observations: dict[str, list[dict[str, Any]]] = {}
        for item in observations:
            group = self._condition_group(item.get("condition"))
            item["condition_group"] = group
            grouped_observations.setdefault(group, []).append(item)

        condition_labels = {
            "new": "New",
            "open_box": "Open box",
            "refurbished": "Refurbished",
            "used": "Used",
            "for_parts": "For parts / not working",
            "unspecified": "Unspecified",
            "other": "Other / unclassified",
        }
        condition_order = (
            "new", "open_box", "refurbished", "used",
            "for_parts", "unspecified", "other",
        )
        condition_breakdown = []
        for group in condition_order:
            group_items = grouped_observations.get(group, [])
            if not group_items:
                continue
            group_prices = sorted(float(item["price"]) for item in group_items)
            condition_breakdown.append({
                "condition_group": group,
                "condition_label": condition_labels[group],
                "listing_count": len(group_items),
                "median_asking_price": round(float(median(group_prices)), 2),
                "min_price": round(group_prices[0], 2),
                "max_price": round(group_prices[-1], 2),
            })

        prices = sorted(float(item["price"]) for item in observations)
        median_price = float(median(prices))
        source_names = sorted({str(item["source"]) for item in observations})

        return {
            "component_type": category,
            "model": model,
            "currency": "USD",
            # Kept for template compatibility; the value is the median of
            # observed asking prices, not a completed-sale market valuation.
            "avg_market_price": round(median_price, 2),
            "median_asking_price": round(median_price, 2),
            "min_price": round(prices[0], 2),
            "max_price": round(prices[-1], 2),
            "new_msrp": None,
            "refurbished_retail_price": None,
            "bulk_lot_avg_price_per_unit": None,
            "depreciation_pct": None,
            "price_sources": len(source_names),
            "price_source_names": source_names,
            "active_listings": len(observations),
            "condition_breakdown": condition_breakdown,
            "price_observations": sorted(
                observations,
                key=lambda item: float(item["price"]),
            )[:100],
            "price_history": [],
            "market_demand_rating": "Not rated",
            "price_method": "overall median of source-reported asking and configuration starting prices; condition-specific medians are shown separately",
            "data_note": (
                "Asking prices are not completed-sale prices. "
                "Some ServerMonkey observations are seller-published starting prices for configurable server chassis, not fixed full-system quotes. "
                "The overall median may combine different conditions and price bases; inspect each listing's price-basis label and configuration before comparing. "
                "Shipping, taxes, and included components may also differ."
            ),
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "slug": re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-"),
        }

    def _extract_best_price(self, soup: BeautifulSoup, source: str, model: str = "") -> float | None:
        """Compatibility helper returning the median from strict matching product cards."""
        if not model:
            return None
        base_url = self.SOURCES.get(source, {}).get("base_url", "")
        observations = self._extract_html_observations(soup, source, base_url, model)
        usd_prices = [
            float(item["price"])
            for item in observations
            if item.get("currency") == "USD"
        ]
        return round(float(median(usd_prices)), 2) if usd_prices else None

    def _search_ebay_listings(self, model: str) -> list[dict[str, Any]]:
        """Search eBay only after explicit policy approval for this use case.

        SurplusIndex must not use marketplace content to build an external price
        index unless the marketplace has authorized that specific use in writing.
        """
        approved = os.getenv("SURPLUSINDEX_EBAY_DATA_USE_APPROVED", "").strip().lower() == "true"
        if not approved:
            if not getattr(self, "_ebay_policy_notice_logged", False):
                logger.warning(
                    "eBay Browse API is disabled pending written approval for use in SurplusIndex's external price index."
                )
                self._ebay_policy_notice_logged = True
            return []

        client_id = os.getenv("EBAY_CLIENT_ID")
        client_secret = os.getenv("EBAY_CLIENT_SECRET")
        if not client_id or not client_secret:
            if not getattr(self, "_ebay_credentials_warning_logged", False):
                logger.warning(
                    "eBay Browse API is disabled: configure EBAY_CLIENT_ID and "
                    "EBAY_CLIENT_SECRET as GitHub Actions secrets to enable this source."
                )
                self._ebay_credentials_warning_logged = True
            return []

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        request_headers = {
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        }
        campaign_id = os.getenv("EBAY_CAMPAIGN_ID", "").strip()
        if campaign_id:
            if re.fullmatch(r"\d{10}", campaign_id):
                reference_id = f"surplusindex-{re.sub(r'[^a-z0-9]+', '-', model.lower()).strip('-')[:48]}"
                request_headers["X-EBAY-C-ENDUSERCTX"] = (
                    f"affiliateCampaignId={campaign_id},affiliateReferenceId={reference_id}"
                )
            else:
                logger.warning("EBAY_CAMPAIGN_ID must be the 10-digit campaign ID supplied by eBay Partner Network.")

        try:
            token_response = self.session.post(
                "https://api.ebay.com/identity/v1/oauth2/token",
                auth=(client_id, client_secret),
                headers=headers,
                data={
                    "grant_type": "client_credentials",
                    "scope": "https://api.ebay.com/oauth/api_scope",
                },
                timeout=30,
            )
            token_response.raise_for_status()
            token = token_response.json()["access_token"]
            request_headers["Authorization"] = f"Bearer {token}"
            response = self.session.get(
                "https://api.ebay.com/buy/browse/v1/item_summary/search",
                params={
                    "q": model,
                    "limit": 50,
                    "filter": "conditions:{USED|REFURBISHED}",
                },
                headers=request_headers,
                timeout=30,
            )
            response.raise_for_status()
            items = response.json().get("itemSummaries", [])
        except (OSError, KeyError, requests.RequestException, ValueError) as exc:
            logger.warning("eBay Browse API failed for %s: %s", model, exc)
            return []

        observed_at = response.headers.get("Date") or datetime.now(timezone.utc).isoformat()
        observations: list[dict[str, Any]] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            if not self._matches_model(model, title):
                continue

            price_info = item.get("price") or {}
            parsed_price = self._parse_price_and_currency(
                str(price_info.get("value") or ""),
                str(price_info.get("currency") or ""),
            )
            if parsed_price is None:
                continue

            price, currency = parsed_price
            observations.append({
                "source": "eBay",
                "title": title,
                "price": round(price, 2),
                "currency": currency,
                "condition": str(item.get("condition") or "Unspecified"),
                "listing_url": str(
                    item.get("itemAffiliateWebUrl")
                    or item.get("itemWebUrl")
                    or ""
                ),
                "listing_id": str(item.get("itemId") or ""),
                "observed_at": observed_at,
                "price_basis": "listing_asking_price",
                "affiliate_tracked": bool(item.get("itemAffiliateWebUrl")),
            })

        return observations

    def _search_ebay(self, model: str) -> list[float]:
        """Backward-compatible price-only view of the eBay listing observations."""
        return [
            float(item["price"])
            for item in self._search_ebay_listings(model)
            if item.get("currency") == "USD"
        ]
