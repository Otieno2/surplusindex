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
        """Summarize only lot-specific GSA evidence, not repeated sale-level metadata."""
        parts: list[str] = []
        description = listing.get("lot_description")
        if description:
            parts.append(f"Lot description: {str(description).strip()}.")
        if listing.get("current_bid") is not None:
            parts.append(f"Published current high bid: ${float(listing['current_bid']):,.2f}.")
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
        """Describe only price, quantity, condition, and retail evidence present in a listing."""
        title = str(listing.get("title") or "This listing")
        platform = str(listing.get("platform") or "the source marketplace")
        parts = [f"{title} is listed on {platform}."]

        item_count = listing.get("number_of_items")
        if isinstance(item_count, (int, float)) and item_count > 0:
            parts.append(f"The source reports {int(item_count)} items.")

        condition = str(listing.get("condition") or "").strip()
        if condition and condition.casefold() not in {"unspecified", "unknown", "n/a", "mixed"}:
            parts.append(f"Reported condition: {condition}.")

        ask_price = listing.get("ask_price")
        current_bid = listing.get("current_bid")
        price = ask_price if ask_price is not None else current_bid
        if price is not None:
            label = "asking price" if ask_price is not None else "current bid"
            currency = str(listing.get("price_currency") or "USD").upper()
            parts.append(f"The published {label} is {currency} {float(price):,.2f}.")

        retail_value = listing.get("total_msrp")
        if isinstance(retail_value, (int, float)) and retail_value > 0:
            parts.append(f"The source reports a retail value of USD {float(retail_value):,.2f}.")

            if price is not None:
                spread = listing.get("spread")
                if spread is None:
                    spread = float(retail_value) - float(price)
                spread_pct = listing.get("spread_pct")
                if spread_pct is None and float(retail_value) > 0:
                    spread_pct = round((float(spread) / float(retail_value)) * 100, 1)
                if spread_pct is not None:
                    parts.append(
                        f"The difference from the reported retail value is USD {float(spread):,.2f} "
                        f"({float(spread_pct):.1f}%)."
                    )

        parts.append("Confirm availability, shipping, condition, and sale terms on the original listing.")
        return " ".join(parts)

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
