"""Minimal LLM text generation — produces brief, data-anchored summaries.

Design goal: Keep LLM-generated text to ~15% of page weight.
Each summary is 2-3 sentences, anchored to real numerical data.
Falls back to template-based generation when no LLM API is available.
"""

import hashlib
import logging
import os
import random
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


class LLMSummarizer:
    """Generate minimal, data-anchored text summaries for pages."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self._use_api = bool(self.api_key)
        if not self._use_api:
            logger.info("No OpenAI API key found; using template-based summaries")

    def summarize_pallet(self, listing: dict[str, Any]) -> str:
        """Generate a brief summary for a pallet auction listing."""
        # GSA auction feeds contain listing metadata, not retail MSRP. Keep the
        # description strictly tied to the published source fields.
        if str(listing.get("platform", "")).casefold() == "gsa auctions":
            return self._template_summarize_gsa_pallet(listing)
        if self._use_api:
            return self._api_summarize_pallet(listing)
        return self._template_summarize_pallet(listing)

    @staticmethod
    def _template_summarize_gsa_pallet(listing: dict[str, Any]) -> str:
        """Describe a GSA lot from its source metadata without invented estimates."""
        title = str(listing.get("title") or "GSA surplus lot").strip()
        auction_id = str(listing.get("auction_id") or "identifier unavailable")
        parts = [f"{title} is listed on GSA Auctions under lot {auction_id}."]

        description = listing.get("lot_description")
        if description:
            parts.append(f"Published lot description: {str(description).strip()}.")

        agency = listing.get("agency_name")
        bureau = listing.get("bureau_name")
        if agency and bureau:
            parts.append(f"Selling organization: {agency}, {bureau}.")
        elif agency or bureau:
            parts.append(f"Selling organization: {agency or bureau}.")

        location_parts = [
            listing.get("location_org"),
            listing.get("location_street"),
            listing.get("location_city"),
            listing.get("location_state"),
            listing.get("location_zip"),
        ]
        location = ", ".join(str(value).strip() for value in location_parts if value)
        if not location:
            location_parts = [
                listing.get("property_address"),
                listing.get("property_city"),
                listing.get("property_state"),
                listing.get("property_zip"),
            ]
            location = ", ".join(str(value).strip() for value in location_parts if value)
        if location:
            parts.append(f"Recorded property or pickup location: {location}.")

        if listing.get("auction_status"):
            parts.append(f"Auction status: {listing['auction_status']}.")
        if listing.get("current_bid") is not None:
            parts.append(f"Published high bid: ${float(listing['current_bid']):,.2f}.")
        if listing.get("num_bids") is not None:
            parts.append(f"Published bidder count: {listing['num_bids']}.")
        if listing.get("reserve_amount") is not None:
            parts.append(f"Published reserve: ${float(listing['reserve_amount']):,.2f}.")
        if listing.get("bid_increment") is not None:
            parts.append(f"Published bid increment: ${float(listing['bid_increment']):,.2f}.")
        if listing.get("start_time"):
            parts.append(f"Auction start: {listing['start_time']}.")
        if listing.get("end_time"):
            parts.append(f"Auction end: {listing['end_time']}.")

        if listing.get("number_of_items") is None:
            parts.append("The source record does not specify a reliable item count.")
        else:
            parts.append(f"The source record lists {listing['number_of_items']} item entries.")
        parts.append(
            "The public GSA auction feed does not publish retail MSRP, so this page does not estimate "
            "retail value, savings, or a per-item price."
        )
        return " ".join(parts)

    def summarize_hardware(self, record: dict[str, Any]) -> str:
        """Summarize observed asking-price evidence without inventing market claims.

        Hardware prices influence purchasing decisions, so this summary is
        deterministic and data-only even when an LLM key is configured.
        """
        return self._template_summarize_hardware(record)

    def _api_summarize_pallet(self, listing: dict[str, Any]) -> str:
        """Use OpenAI API to generate a pallet summary."""
        try:
            import requests

            prompt = (
                f"Write exactly 2 sentences about this liquidation auction. "
                f"Include specific numbers. No marketing language.\n"
                f"Title: {listing['title']}\n"
                f"MSRP: ${listing['total_msrp']:,.2f}\n"
                f"Current Bid: ${listing['current_bid']:,.2f}\n"
                f"Items: {listing['number_of_items']}\n"
                f"Platform: {listing['platform']}"
            )

            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 100,
                    "temperature": 0.7,
                },
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            logger.warning("API call failed, falling back to template: %s", e)
            return self._template_summarize_pallet(listing)

    def _api_summarize_hardware(self, record: dict[str, Any]) -> str:
        """Compatibility wrapper; hardware price summaries remain deterministic."""
        return self._template_summarize_hardware(record)

    def _template_summarize_pallet(self, listing: dict[str, Any]) -> str:
        """Generate a template-based pallet summary with randomized phrasing."""
        spread = listing.get("spread", listing["total_msrp"] - listing["current_bid"])
        spread_pct = listing.get("spread_pct", 0)
        if spread_pct == 0 and listing["total_msrp"] > 0:
            spread_pct = round((spread / listing["total_msrp"]) * 100, 1)
        cost_per = listing.get("cost_per_unit", 0)

        seed = int(hashlib.md5(listing.get("auction_id", "").encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)

        openers = [
            f"This {listing['platform']} lot contains {listing['number_of_items']} items "
            f"with a combined retail value of ${listing['total_msrp']:,.0f}.",
            f"Currently listed on {listing['platform']}, this {listing['number_of_items']}-item "
            f"lot carries a total MSRP of ${listing['total_msrp']:,.0f}.",
            f"A {listing['number_of_items']}-unit lot on {listing['platform']} with "
            f"${listing['total_msrp']:,.0f} in combined retail value.",
        ]

        closers = [
            f"At the current bid of ${listing['current_bid']:,.0f}, "
            f"the liquidation spread is ${spread:,.0f} ({spread_pct:.0f}% below MSRP) "
            f"at ${cost_per:,.2f} per unit.",
            f"The active bid of ${listing['current_bid']:,.0f} represents a "
            f"{spread_pct:.0f}% discount from retail, "
            f"pricing each item at approximately ${cost_per:,.2f}.",
            f"Bidding stands at ${listing['current_bid']:,.0f} — a ${spread:,.0f} spread "
            f"that works out to ${cost_per:,.2f} per unit.",
        ]

        return f"{rng.choice(openers)} {rng.choice(closers)}"

    def _template_summarize_hardware(self, record: dict[str, Any]) -> str:
        """Describe only listing observations that are present in the record."""
        observations = record.get("price_observations") or []
        count = len(observations)
        median_price = record.get("median_asking_price", record.get("avg_market_price"))
        minimum = record.get("min_price")
        maximum = record.get("max_price")
        sources = ", ".join(record.get("price_source_names") or [])
        observed_at = record.get("last_updated", "an unknown time")

        if not count or median_price is None:
            return (
                f"No verified asking-price observations are currently available for "
                f"{record['model']}. A price will appear when a source returns a matching listing."
            )

        source_text = f" from {sources}" if sources else ""
        range_text = ""
        if minimum is not None and maximum is not None:
            range_text = f" Observed asking prices range from ${minimum:,.2f} to ${maximum:,.2f} USD."
        return (
            f"The median observed asking price for {record['model']} is "
            f"${median_price:,.2f} USD, based on {count} matching listing(s){source_text} "
            f"(last collected {observed_at})."
            f"{range_text} These are asking prices, not confirmed completed-sale prices; "
            f"condition, configuration, shipping, and included components may differ."
        )
