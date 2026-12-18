import csv
from pathlib import Path

from scrapers.partner_feed import load_authorized_partner_feeds, merge_hardware_records


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def test_authorized_pallet_feed_keeps_asks_separate_from_bids(tmp_path: Path) -> None:
    fields = [
        "source", "source_listing_id", "title", "source_url", "category",
        "price_type", "price", "price_currency", "total_msrp", "number_of_items",
        "condition", "num_bids", "end_time", "observed_at", "affiliate_url",
        "authorized_for_publication", "authorization_reference",
    ]
    rows = [
        {
            "source": "Approved Wholesale Partner",
            "source_listing_id": "LOT-100",
            "title": "Customer Returns Electronics Pallet",
            "source_url": "https://supplier.example/listings/LOT-100",
            "category": "electronics",
            "price_type": "asking_price",
            "price": "450.00",
            "price_currency": "USD",
            "total_msrp": "",
            "number_of_items": "",
            "condition": "Mixed customer returns",
            "num_bids": "",
            "end_time": "",
            "observed_at": "2026-12-18T10:00:00+00:00",
            "affiliate_url": "",
            "authorized_for_publication": "true",
            "authorization_reference": "agreement-ref-001",
        },
        {
            "source": "Unapproved Provider",
            "source_listing_id": "LOT-200",
            "title": "Unapproved pallet listing",
            "source_url": "https://supplier.example/listings/LOT-200",
            "category": "general",
            "price_type": "asking_price",
            "price": "500",
            "price_currency": "USD",
            "observed_at": "2026-12-18T10:00:00+00:00",
            "authorized_for_publication": "false",
            "authorization_reference": "",
        },
    ]
    _write_csv(tmp_path / "pallet_listings.csv", fields, rows)

    pallets, hardware, status = load_authorized_partner_feeds(tmp_path)

    assert hardware == []
    assert len(pallets) == 1
    assert pallets[0]["ask_price"] == 450.0
    assert pallets[0]["current_bid"] is None
    assert pallets[0]["total_msrp"] is None
    assert pallets[0]["number_of_items"] is None
    assert pallets[0]["platform"] == "Approved Wholesale Partner"
    assert "authorization_reference" not in pallets[0]
    assert status["pallets"]["accepted"] == 1
    assert status["pallets"]["skipped"] == 1


def test_hardware_feed_builds_model_medians_from_authorized_observations(tmp_path: Path) -> None:
    fields = [
        "source", "source_listing_id", "model", "component_type", "title",
        "listing_url", "price", "currency", "condition", "observed_at",
        "price_basis", "authorized_for_publication", "authorization_reference",
    ]
    rows = [
        {
            "source": "Authorized Server Supplier A",
            "source_listing_id": "SKU-740-A",
            "model": "Dell PowerEdge R740",
            "component_type": "servers",
            "title": "Refurbished Dell PowerEdge R740 8SFF",
            "listing_url": "https://supplier-a.example/products/SKU-740-A",
            "price": "500.00",
            "currency": "USD",
            "condition": "Refurbished",
            "observed_at": "2026-12-18T09:00:00+00:00",
            "price_basis": "listing_asking_price",
            "authorized_for_publication": "yes",
            "authorization_reference": "agreement-ref-a",
        },
        {
            "source": "Authorized Server Supplier B",
            "source_listing_id": "SKU-740-B",
            "model": "Dell PowerEdge R740",
            "component_type": "servers",
            "title": "Used Dell PowerEdge R740 8SFF",
            "listing_url": "https://supplier-b.example/products/SKU-740-B",
            "price": "700.00",
            "currency": "USD",
            "condition": "Used",
            "observed_at": "2026-12-18T10:00:00+00:00",
            "price_basis": "listing_asking_price",
            "authorized_for_publication": "true",
            "authorization_reference": "agreement-ref-b",
        },
        {
            "source": "Unauthorized Supplier",
            "source_listing_id": "SKU-740-C",
            "model": "Dell PowerEdge R740",
            "component_type": "servers",
            "title": "Dell PowerEdge R740",
            "listing_url": "https://supplier-c.example/products/SKU-740-C",
            "price": "999.00",
            "currency": "USD",
            "condition": "New",
            "observed_at": "2026-12-18T10:00:00+00:00",
            "price_basis": "listing_asking_price",
            "authorized_for_publication": "false",
            "authorization_reference": "",
        },
    ]
    _write_csv(tmp_path / "hardware_price_observations.csv", fields, rows)

    pallets, hardware, status = load_authorized_partner_feeds(tmp_path)

    assert pallets == []
    assert len(hardware) == 1
    record = hardware[0]
    assert record["model"] == "Dell PowerEdge R740"
    assert record["median_asking_price"] == 600.0
    assert record["min_price"] == 500.0
    assert record["max_price"] == 700.0
    assert record["active_listings"] == 2
    assert record["price_sources"] == 2
    assert {item["condition_group"] for item in record["price_observations"]} == {
        "refurbished",
        "used",
    }
    assert all("authorization_reference" not in item for item in record["price_observations"])
    assert status["hardware"]["accepted"] == 2
    assert status["hardware"]["skipped"] == 1


def test_partner_hardware_records_merge_observations_for_the_same_model() -> None:
    first = {
        "component_type": "servers",
        "model": "Dell PowerEdge R740",
        "price_observations": [
            {
                "source": "Partner A",
                "listing_id": "A-1",
                "listing_url": "https://partner-a.example/A-1",
                "title": "Dell PowerEdge R740",
                "price": 500.0,
                "currency": "USD",
                "condition": "Refurbished",
                "observed_at": "2026-12-18T09:00:00+00:00",
                "price_basis": "listing_asking_price",
            }
        ],
        "price_history": [],
    }
    second = {
        "component_type": "servers",
        "model": "dell poweredge r740",
        "price_observations": [
            {
                "source": "Partner B",
                "listing_id": "B-1",
                "listing_url": "https://partner-b.example/B-1",
                "title": "Dell PowerEdge R740",
                "price": 700.0,
                "currency": "USD",
                "condition": "Used",
                "observed_at": "2026-12-18T10:00:00+00:00",
                "price_basis": "listing_asking_price",
            }
        ],
        "price_history": [],
    }

    merged = merge_hardware_records([first], [second])

    assert len(merged) == 1
    assert merged[0]["median_asking_price"] == 600.0
    assert merged[0]["active_listings"] == 2
    assert merged[0]["price_sources"] == 2


def test_partner_feed_templates_do_not_create_fake_observations_when_empty(tmp_path: Path) -> None:
    (tmp_path / "pallet_listings.csv").write_text("source,source_listing_id,title,source_url,category,price_type,price,price_currency,total_msrp,number_of_items,condition,num_bids,end_time,observed_at,affiliate_url,authorized_for_publication,authorization_reference\n")
    (tmp_path / "hardware_price_observations.csv").write_text("source,source_listing_id,model,component_type,title,listing_url,price,currency,condition,observed_at,price_basis,authorized_for_publication,authorization_reference\n")

    pallets, hardware, status = load_authorized_partner_feeds(tmp_path)

    assert pallets == []
    assert hardware == []
    assert status["pallets"]["accepted"] == 0
    assert status["hardware"]["accepted"] == 0
