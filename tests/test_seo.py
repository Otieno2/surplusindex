from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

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
        '<link rel="canonical" href="https://otieno2.github.io/surplusindex/index.html">'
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
