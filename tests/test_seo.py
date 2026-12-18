import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
from bs4 import BeautifulSoup

from generators.similarity_checker import SimilarityChecker
from generators.site_generator import SiteGenerator


SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def test_production_sitemap_and_robots_use_absolute_site_urls(tmp_path: Path) -> None:
    generator = SiteGenerator(
        output_dir=str(tmp_path),
        base_url="https://otieno2.github.io/surplusindex/",
    )

    generator.generate([], [])

    sitemap = ET.parse(tmp_path / "sitemap.xml")
    locations = [
        node.text
        for node in sitemap.findall(".//sm:loc", SITEMAP_NS)
    ]

    assert locations
    assert all(
        location.startswith("https://otieno2.github.io/surplusindex/")
        for location in locations
    )

    robots = (tmp_path / "robots.txt").read_text()
    assert "User-agent: *" in robots
    assert "Allow: /" in robots
    assert "Sitemap: https://otieno2.github.io/surplusindex/sitemap.xml" in robots

    homepage = (tmp_path / "index.html").read_text()
    assert (
        '<link rel="canonical" href="https://otieno2.github.io/surplusindex/">'
        in homepage
    )


def test_local_build_without_site_url_does_not_emit_relative_sitemap_urls(tmp_path: Path) -> None:
    generator = SiteGenerator(output_dir=str(tmp_path))
    generator.generate([], [])

    sitemap = ET.parse(tmp_path / "sitemap.xml")
    locations = sitemap.findall(".//sm:loc", SITEMAP_NS)

    assert locations == []
    robots = (tmp_path / "robots.txt").read_text()
    assert "Sitemap:" not in robots


def test_site_url_must_be_absolute_http_or_https() -> None:
    with pytest.raises(ValueError, match="absolute HTTP"):
        SiteGenerator(base_url="/surplusindex")


def test_site_url_must_not_contain_query_or_fragment() -> None:
    with pytest.raises(ValueError, match="query string or fragment"):
        SiteGenerator(base_url="https://example.test/surplusindex?preview=1")



def _gsa_listing(auction_id: str, lot_description: str = "", instructions: list[str] | None = None) -> dict:
    return {
        "auction_id": auction_id,
        "title": "Patient monitor surplus lot",
        "platform": "GSA Auctions",
        "category": "government-surplus",
        "total_msrp": None,
        "current_bid": 25.0,
        "spread": None,
        "spread_pct": None,
        "number_of_items": None,
        "cost_per_unit": None,
        "condition": None,
        "hours_remaining": 0,
        "num_bids": None,
        "sale_bidders_count": 1,
        "auction_status": "Active",
        "lot_sequence": 1,
        "lot_description": lot_description,
        "agency_name": "Department of Example",
        "property_address": "Example Medical Warehouse",
        "property_city": "Denver",
        "property_state": "CO",
        "property_zip": None,
        "bureau_name": None,
        "sale_location": None,
        "location_org": None,
        "location_street": None,
        "location_city": None,
        "location_state": None,
        "location_zip": None,
        "start_time": None,
        "end_time": None,
        "reserve_amount": None,
        "bid_increment": None,
        "inactivity_time": None,
        "contract_officer": None,
        "contract_officer_email": None,
        "contract_officer_phone": None,
        "image_url": None,
        "instructions": instructions or [],
        "source_url": f"https://www.gsaauctions.gov/auctions/preview/{auction_id}",
    }


def test_thin_gsa_lot_pages_are_noindex_and_omitted_from_sitemap(tmp_path: Path) -> None:
    generator = SiteGenerator(
        output_dir=str(tmp_path),
        base_url="https://example.test/surplusindex",
    )
    generator.generate([_gsa_listing("GSA-THIN-001")], [])

    detail_path = tmp_path / "pallets" / "gsa-thin-001.html"
    soup = BeautifulSoup(detail_path.read_text(encoding="utf-8"), "lxml")
    robots = soup.find("meta", attrs={"name": "robots"})
    assert robots is not None
    assert robots.get("content") == "noindex, follow"

    sitemap = ET.parse(tmp_path / "sitemap.xml")
    locations = [node.text for node in sitemap.findall(".//sm:loc", SITEMAP_NS)]
    assert not any("gsa-thin-001.html" in location for location in locations)
    assert any(location.endswith("/index.html") for location in locations)

    stats = json.loads((tmp_path / "api" / "stats.json").read_text(encoding="utf-8"))
    assert stats["total_pages"] > stats["indexable_pages"]
    assert stats["noindex_pages"] == 1


def test_gsa_lot_with_substantial_source_description_remains_indexable(tmp_path: Path) -> None:
    description = (
        "This lot contains patient monitoring equipment removed from clinical service. "
        "The source description identifies the monitor units, included accessories, "
        "visible wear, and the inspection requirements for prospective purchasers. "
        "Interested bidders should review the published lot record before arranging pickup."
    )
    generator = SiteGenerator(
        output_dir=str(tmp_path),
        base_url="https://example.test/surplusindex",
    )
    generator.generate([_gsa_listing("GSA-RICH-001", description)], [])

    detail_path = tmp_path / "pallets" / "gsa-rich-001.html"
    soup = BeautifulSoup(detail_path.read_text(encoding="utf-8"), "lxml")
    robots = soup.find("meta", attrs={"name": "robots"})
    assert robots is not None
    assert robots.get("content") == "index, follow"

    sitemap = ET.parse(tmp_path / "sitemap.xml")
    locations = [node.text for node in sitemap.findall(".//sm:loc", SITEMAP_NS)]
    assert any("gsa-rich-001.html" in location for location in locations)


def test_similarity_checker_skips_explicit_noindex_pages(tmp_path: Path) -> None:
    repeated = "Same source title and repeated high bid text appear on both thin pages."
    for name in ("lot-a.html", "lot-b.html"):
        (tmp_path / name).write_text(
            f'<html><head><meta name="robots" content="noindex, follow"></head>'
            f'<body><main>{repeated}</main></body></html>',
            encoding="utf-8",
        )

    result = SimilarityChecker().check_pages(str(tmp_path))
    assert result["passed"] is True
    assert result["discovered_pages"] == 2
    assert result["total_pages"] == 0
    assert result["noindex_pages"] == ["lot-a.html", "lot-b.html"]
    assert result["pairs_checked"] == 0


def test_homepage_has_search_focused_title_social_metadata_and_site_schema(tmp_path: Path) -> None:
    base_url = "https://surplusindex.vercel.app"
    SiteGenerator(output_dir=str(tmp_path), base_url=base_url).generate([], [])

    homepage = (tmp_path / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(homepage, "html.parser")

    assert soup.title is not None
    assert "Government Surplus Auctions" in soup.title.get_text()
    description = soup.find("meta", attrs={"name": "description"})
    assert description is not None
    assert description["content"].startswith("Browse source-linked U.S. government surplus auctions")
    assert soup.find("link", rel="canonical")["href"] == f"{base_url}/"
    assert soup.find("meta", attrs={"property": "og:url"})["content"] == f"{base_url}/"
    assert soup.find("meta", attrs={"name": "twitter:card"})["content"] == "summary"

    schema = json.loads(soup.find("script", attrs={"type": "application/ld+json"}).string)
    schema_types = {entry["@type"] for entry in schema["@graph"]}
    assert schema_types == {"Organization", "WebSite"}


def test_local_build_without_base_url_omits_sitewide_json_ld(tmp_path: Path) -> None:
    SiteGenerator(output_dir=str(tmp_path)).generate([], [])
    homepage = (tmp_path / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(homepage, "html.parser")

    assert soup.find("link", rel="canonical")["href"] == "/"
    assert soup.find("script", attrs={"type": "application/ld+json"}) is None


def test_listing_social_metadata_inherits_its_page_title_and_description(tmp_path: Path) -> None:
    description = (
        "This lot contains patient monitoring equipment removed from clinical service. "
        "The source description identifies the monitor units, included accessories, "
        "visible wear, and the inspection requirements for prospective purchasers. "
        "Interested bidders should review the published lot record before arranging pickup."
    )
    SiteGenerator(
        output_dir=str(tmp_path),
        base_url="https://example.test",
    ).generate([_gsa_listing("GSA-SOCIAL-001", description)], [])

    detail = (tmp_path / "pallets" / "gsa-social-001.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(detail, "html.parser")

    page_title = soup.title.get_text()
    description_content = soup.find("meta", attrs={"name": "description"})["content"]
    assert "Patient monitor surplus lot" in page_title
    assert "Patient monitor surplus lot" in soup.find("meta", attrs={"property": "og:title"})["content"]
    assert soup.find("meta", attrs={"property": "og:description"})["content"] == description_content
    assert "Patient monitor surplus lot" in soup.find("meta", attrs={"name": "twitter:title"})["content"]
    assert soup.find("meta", attrs={"name": "twitter:description"})["content"] == description_content
