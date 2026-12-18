"""Import authorized supplier-provided listing and hardware price CSV feeds.

Files are intentionally plain CSV so a supplier export or an approved manual
collection can be reviewed before it is used by the public SurplusIndex site.
Rows are accepted only when their publication authorization and source evidence
are explicitly supplied. This module never invents a price, quantity, condition,
or completed-sale value.
"""

from __future__ import annotations

import csv
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_FEED_DIR = Path("partner_feeds")
PALLET_FEED = "pallet_listings.csv"
HARDWARE_FEED = "hardware_price_observations.csv"


def _truthy(value: Any) -> bool:
    return str(value or "").strip().casefold() in {"true", "yes", "1", "approved"}


def _https_url(value: Any) -> str | None:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return url


def _positive_number(value: Any, *, maximum: float = 500000.0) -> float | None:
    try:
        number = float(str(value or "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or number >= maximum:
        return None
    return number


def _positive_integer(value: Any) -> int | None:
    number = _positive_number(value, maximum=100000000.0)
    if number is None or not number.is_integer():
        return None
    return int(number)


def _valid_observed_at(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat()


def _read_csv(path: Path, required: set[str]) -> tuple[list[dict[str, str]], str | None]:
    if not path.exists():
        return [], None
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = {str(column or "").strip() for column in (reader.fieldnames or [])}
            missing = required - headers
            if missing:
                return [], f"{path}: missing required columns: {', '.join(sorted(missing))}"
            rows = [dict(row) for row in reader if row and any(str(v or "").strip() for v in row.values())]
    except (OSError, csv.Error, UnicodeError) as exc:
        return [], f"{path}: could not read CSV: {exc}"
    return rows, None


def _pallet_category(value: Any) -> str:
    category = re.sub(r"[^a-z0-9]+", "-", str(value or "general-merchandise").casefold()).strip("-")
    return category or "general-merchandise"


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-") or "partner"


def _load_pallet_rows(path: Path) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    required = {
        "source",
        "source_listing_id",
        "title",
        "source_url",
        "category",
        "price_type",
        "price",
        "price_currency",
        "observed_at",
        "authorized_for_publication",
        "authorization_reference",
    }
    rows, error = _read_csv(path, required)
    counts = {"accepted": 0, "skipped": 0}
    warnings: list[str] = [error] if error else []
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for line_number, row in enumerate(rows, start=2):
        source = str(row.get("source") or "").strip()
        listing_id = str(row.get("source_listing_id") or "").strip()
        title = str(row.get("title") or "").strip()
        source_url = _https_url(row.get("source_url"))
        observed_at = _valid_observed_at(row.get("observed_at"))
        price_type = str(row.get("price_type") or "").strip().casefold()
        price = _positive_number(row.get("price"))
        currency = str(row.get("price_currency") or "").strip().upper()
        authorized = _truthy(row.get("authorized_for_publication"))
        authorization_reference = str(row.get("authorization_reference") or "").strip()

        if not (
            source and listing_id and title and source_url and observed_at
            and price_type in {"asking_price", "current_bid"}
            and price is not None and currency == "USD"
            and authorized and authorization_reference
        ):
            counts["skipped"] += 1
            warnings.append(
                f"{path}:{line_number}: skipped; require an authorized publication record, "
                "HTTPS source URL, observed timestamp, USD price, and valid price type."
            )
            continue

        key = (source.casefold(), listing_id)
        if key in seen:
            counts["skipped"] += 1
            warnings.append(f"{path}:{line_number}: duplicate source listing ID skipped.")
            continue
        seen.add(key)

        retail_value = _positive_number(row.get("total_msrp"))
        item_count = _positive_integer(row.get("number_of_items"))
        asking_price = price if price_type == "asking_price" else None
        current_bid = price if price_type == "current_bid" else None
        comparable_price = asking_price if asking_price is not None else current_bid
        spread = round(retail_value - comparable_price, 2) if retail_value and comparable_price is not None else None
        spread_pct = round((spread / retail_value) * 100, 1) if spread is not None and retail_value else None
        category = _pallet_category(row.get("category"))
        records.append(
            {
                "auction_id": f"PARTNER-{_slug(source)}-{_slug(listing_id)}",
                "title": title,
                "platform": source,
                "category": category,
                "total_msrp": retail_value,
                "current_bid": current_bid,
                "ask_price": asking_price,
                "price_currency": currency,
                "price_basis": "listing_asking_price" if asking_price is not None else "current_bid",
                "spread": spread,
                "spread_pct": spread_pct,
                "number_of_items": item_count,
                "cost_per_unit": (
                    round(comparable_price / item_count, 2)
                    if comparable_price is not None and item_count
                    else None
                ),
                "condition": str(row.get("condition") or "Unspecified").strip() or "Unspecified",
                "hours_remaining": 0,
                "num_bids": _positive_integer(row.get("num_bids")),
                "end_time": str(row.get("end_time") or "").strip() or None,
                "scraped_at": observed_at,
                "source_url": source_url,
                "affiliate_url": _https_url(row.get("affiliate_url")),
                "affiliate_tracked": bool(_https_url(row.get("affiliate_url"))),
                "authorization_reference": authorization_reference,
            }
        )
        counts["accepted"] += 1

    if warnings:
        for warning in warnings:
            logger.warning("%s", warning)
    return records, counts, warnings


def _condition_group(condition: Any) -> str:
    value = re.sub(r"[\\s_-]+", " ", str(condition or "").casefold()).strip()
    if not value or value in {"unspecified", "unknown", "n/a", "na", "none", "not specified"}:
        return "unspecified"
    if re.search(r"\\b(for parts|parts only|not working|salvage|as is)\\b", value):
        return "for_parts"
    if re.search(r"\\b(open box|openbox)\\b", value):
        return "open_box"
    if re.search(r"\\b(refurbished|refurb|reconditioned|remanufactured|renewed)\\b", value):
        return "refurbished"
    if re.search(r"\\b(new|brand new)\\b", value):
        return "new"
    if re.search(r"\\b(used|pre owned|preowned|second hand|secondhand|like new|excellent|very good|good|acceptable|fair)\\b", value):
        return "used"
    return "other"


def _load_hardware_rows(path: Path) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    required = {
        "source",
        "source_listing_id",
        "model",
        "component_type",
        "title",
        "listing_url",
        "price",
        "currency",
        "condition",
        "observed_at",
        "price_basis",
        "authorized_for_publication",
        "authorization_reference",
    }
    rows, error = _read_csv(path, required)
    counts = {"accepted": 0, "skipped": 0}
    warnings: list[str] = [error] if error else []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()

    for line_number, row in enumerate(rows, start=2):
        source = str(row.get("source") or "").strip()
        listing_id = str(row.get("source_listing_id") or "").strip()
        model = str(row.get("model") or "").strip()
        component = str(row.get("component_type") or "").strip().casefold()
        title = str(row.get("title") or "").strip()
        listing_url = _https_url(row.get("listing_url"))
        price = _positive_number(row.get("price"))
        currency = str(row.get("currency") or "").strip().upper()
        condition = str(row.get("condition") or "Unspecified").strip() or "Unspecified"
        observed_at = _valid_observed_at(row.get("observed_at"))
        price_basis = str(row.get("price_basis") or "").strip().casefold()
        authorized = _truthy(row.get("authorized_for_publication"))
        authorization_reference = str(row.get("authorization_reference") or "").strip()

        if not (
            source and listing_id and model and component and title and listing_url
            and price is not None and currency == "USD" and observed_at
            and price_basis == "listing_asking_price"
            and authorized and authorization_reference
        ):
            counts["skipped"] += 1
            warnings.append(
                f"{path}:{line_number}: skipped; require authorized publication, HTTPS listing URL, "
                "observed timestamp, USD asking price, and exact model identity."
            )
            continue

        key = (source.casefold(), listing_id)
        if key in seen:
            counts["skipped"] += 1
            warnings.append(f"{path}:{line_number}: duplicate source listing ID skipped.")
            continue
        seen.add(key)

        groups[(component, model.casefold())].append(
            {
                "source": source,
                "title": title,
                "price": round(price, 2),
                "currency": currency,
                "condition": condition,
                "condition_group": _condition_group(condition),
                "listing_url": listing_url,
                "listing_id": listing_id,
                "observed_at": observed_at,
                "price_basis": "listing_asking_price",
                "authorization_reference": authorization_reference,
            }
        )
        counts["accepted"] += 1

    records: list[dict[str, Any]] = []
    condition_labels = {
        "new": "New",
        "open_box": "Open box",
        "refurbished": "Refurbished",
        "used": "Used",
        "for_parts": "For parts / not working",
        "unspecified": "Unspecified",
        "other": "Other / unclassified",
    }
    for (component, _), observations in groups.items():
        observations.sort(key=lambda item: (item["observed_at"], item["source"], item["listing_id"]))
        prices = sorted(float(item["price"]) for item in observations)
        by_condition: dict[str, list[float]] = defaultdict(list)
        for item in observations:
            by_condition[item["condition_group"]].append(float(item["price"]))
        condition_breakdown = []
        for group, group_prices in by_condition.items():
            condition_breakdown.append(
                {
                    "condition_group": group,
                    "condition_label": condition_labels[group],
                    "listing_count": len(group_prices),
                    "median_asking_price": round(float(median(group_prices)), 2),
                    "min_price": round(min(group_prices), 2),
                    "max_price": round(max(group_prices), 2),
                }
            )
        first = observations[0]
        model = next(
            str(row.get("model") or "").strip()
            for row in rows
            if str(row.get("model") or "").strip().casefold() == _
            and str(row.get("component_type") or "").strip().casefold() == component
        )
        source_names = sorted({str(item["source"]) for item in observations})
        records.append(
            {
                "component_type": component,
                "model": model,
                "currency": "USD",
                "avg_market_price": round(float(median(prices)), 2),
                "median_asking_price": round(float(median(prices)), 2),
                "min_price": round(min(prices), 2),
                "max_price": round(max(prices), 2),
                "new_msrp": None,
                "refurbished_retail_price": None,
                "bulk_lot_avg_price_per_unit": None,
                "depreciation_pct": None,
                "price_sources": len(source_names),
                "price_source_names": source_names,
                "active_listings": len(observations),
                "condition_breakdown": condition_breakdown,
                "price_observations": observations[:100],
                "price_history": [],
                "market_demand_rating": "Not rated",
                "price_method": "median of authorized supplier-provided asking prices; conditions shown separately",
                "data_note": (
                    "Prices are supplier-provided asking prices, not completed-sale prices. "
                    "Compare model configuration and condition before drawing conclusions. "
                    "Shipping, taxes, warranty, included components, and currency conversion may differ."
                ),
                "last_updated": max(str(item["observed_at"]) for item in observations),
                "slug": _slug(model),
            }
        )

    if warnings:
        for warning in warnings:
            logger.warning("%s", warning)
    return records, counts, warnings


def load_authorized_partner_feeds(
    feed_dir: str | Path = DEFAULT_FEED_DIR,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load the two approved CSV feeds without inventing or estimating records."""
    directory = Path(feed_dir)
    pallet_records, pallet_counts, pallet_warnings = _load_pallet_rows(directory / PALLET_FEED)
    hardware_records, hardware_counts, hardware_warnings = _load_hardware_rows(directory / HARDWARE_FEED)
    status = {
        "pallets": {
            "file": str(directory / PALLET_FEED),
            **pallet_counts,
            "status": "loaded" if pallet_counts["accepted"] else "no_authorized_rows",
        },
        "hardware": {
            "file": str(directory / HARDWARE_FEED),
            **hardware_counts,
            "status": "loaded" if hardware_counts["accepted"] else "no_authorized_rows",
        },
        "warnings": pallet_warnings + hardware_warnings,
    }
    return pallet_records, hardware_records, status


def merge_hardware_records(*datasets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge source observations for the same model into one comparable model row."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    existing_history: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    display_models: dict[tuple[str, str], str] = {}

    for dataset in datasets:
        for record in dataset:
            model = str(record.get("model") or "").strip()
            component = str(record.get("component_type") or "").strip().casefold()
            if not model or not component:
                continue
            key = (component, model.casefold())
            display_models.setdefault(key, model)
            points = record.get("price_observations")
            if isinstance(points, list):
                grouped[key].extend(item for item in points if isinstance(item, dict))
            history = record.get("price_history")
            if isinstance(history, list):
                existing_history[key].extend(item for item in history if isinstance(item, dict))

    merged: list[dict[str, Any]] = []
    labels = {
        "new": "New",
        "open_box": "Open box",
        "refurbished": "Refurbished",
        "used": "Used",
        "for_parts": "For parts / not working",
        "unspecified": "Unspecified",
        "other": "Other / unclassified",
    }
    for key, raw_observations in grouped.items():
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for item in raw_observations:
            try:
                price = float(item.get("price"))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(price) or price <= 0:
                continue
            identity = str(item.get("listing_id") or item.get("listing_url") or (
                f"{item.get('title', '')}:{price}"
            ))
            unique[(str(item.get("source") or "").casefold(), identity)] = item
        observations = list(unique.values())
        if not observations:
            continue
        prices = sorted(float(item["price"]) for item in observations)
        by_condition: dict[str, list[float]] = defaultdict(list)
        for item in observations:
            group = str(item.get("condition_group") or _condition_group(item.get("condition")))
            item["condition_group"] = group
            by_condition[group].append(float(item["price"]))
        condition_breakdown = []
        for group, group_prices in by_condition.items():
            condition_breakdown.append(
                {
                    "condition_group": group,
                    "condition_label": labels.get(group, "Other / unclassified"),
                    "listing_count": len(group_prices),
                    "median_asking_price": round(float(median(group_prices)), 2),
                    "min_price": round(min(group_prices), 2),
                    "max_price": round(max(group_prices), 2),
                }
            )
        source_names = sorted({str(item.get("source") or "") for item in observations if item.get("source")})
        model = display_models[key]
        history = existing_history[key]
        history_by_date: dict[str, dict[str, Any]] = {}
        for point in history:
            date_value = str(point.get("date") or "")[:10]
            if date_value:
                history_by_date[date_value] = point
        merged.append(
            {
                "component_type": key[0],
                "model": model,
                "currency": "USD",
                "avg_market_price": round(float(median(prices)), 2),
                "median_asking_price": round(float(median(prices)), 2),
                "min_price": round(min(prices), 2),
                "max_price": round(max(prices), 2),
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
                    key=lambda item: (str(item.get("observed_at") or ""), float(item["price"])),
                )[:100],
                "price_history": [history_by_date[date] for date in sorted(history_by_date)],
                "market_demand_rating": "Not rated",
                "price_method": "median of source-reported asking prices; conditions shown separately",
                "data_note": (
                    "Asking prices are not completed-sale prices. Compare model configuration and condition "
                    "before drawing conclusions. Shipping, taxes, warranty, and included components may differ."
                ),
                "last_updated": max(str(item.get("observed_at") or "") for item in observations),
                "slug": _slug(model),
            }
        )
    return merged
