"""Static site generator — transforms scraped data into 500+ HTML pages.

Architecture:
- 80% data (tables, charts, structured numbers)
- 15% template chrome (nav, footer, styling)
- 5% LLM-generated text (brief summaries only)

Each page is unique enough to pass cosine similarity < 40%.
"""

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader

from generators.llm_summarizer import LLMSummarizer

logger = logging.getLogger(__name__)


def classify_surplus_asset(record: dict[str, Any]) -> str:
    """Classify a government-surplus lot by title and published description."""
    text = " ".join(
        str(record.get(key) or "")
        for key in ("title", "lot_description", "category")
    ).casefold()
    rules = (
        ("aircraft", ("aircraft", "helicopter", "blackhawk", "airplane", "aviation")),
        ("vehicles", ("vehicle", "automobile", "car ", "truck", "suv", "sedan", "chevrolet", "nissan", "ford ", "gmc ", "jeep ", "pickup")),
        ("medical-equipment", ("medical", "patient monitor", "intellivue", "philips", "hospital", "clinical", "surgical", "diagnostic")),
        ("machinery", ("skid steer", "bobcat", "forklift", "tractor", "loader", "excavator", "industrial machine", "mower")),
        ("electronics", ("computer", "laptop", "desktop", "server", "network", "printer", "tablet", "electronics", "monitor")),
        ("furniture", ("desk", "chair", "table", "cabinet", "sofa", "furniture")),
    )
    for asset_type, keywords in rules:
        if any(keyword in text for keyword in keywords):
            return asset_type
    return "other-surplus"


class SiteGenerator:
    """Generate the full static site from scraped data."""

    def __init__(
        self,
        template_dir: str = "templates",
        output_dir: str = "output",
        base_url: str = "",
    ):
        self.template_dir = Path(template_dir)
        self.output_dir = Path(output_dir)
        # The site URL is the canonical origin plus (for project Pages sites)
        # the repository path. Keep it normalized so templates and XML use the
        # same value without accidental double slashes.
        self.base_url = base_url.strip().rstrip("/")
        if self.base_url:
            parsed_url = urlsplit(self.base_url)
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                raise ValueError(
                    "base_url must be an absolute HTTP(S) site URL, for example "
                    "'https://owner.github.io/repository'."
                )
            if parsed_url.query or parsed_url.fragment:
                raise ValueError("base_url must not contain a query string or fragment.")
        self.summarizer = LLMSummarizer()

        self.env = Environment(
            loader=FileSystemLoader(str(self.template_dir)),
            autoescape=True,
        )
        self.env.filters["currency"] = lambda v: f"${v:,.2f}" if v else "$0.00"
        self.env.filters["number"] = lambda v: f"{v:,}" if v else "0"
        self.env.filters["pct"] = lambda v: f"{v:.1f}%" if v else "0.0%"
        self.env.filters["slugify"] = self._slugify

    def generate(
        self,
        pallet_data: list[dict[str, Any]],
        itad_data: list[dict[str, Any]],
        data_status: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate the full static site.

        Returns stats about the generation process.
        """
        # Jinja environment globals are inherited by every page template, so
        # visitors see whether figures are live, stale, unavailable, or demo.
        self.env.globals["data_status"] = data_status or {}

        # Derived browse labels do not modify the archived source records.
        pallet_data = [dict(item) for item in pallet_data]
        for item in pallet_data:
            if str(item.get("platform") or "").casefold() == "gsa auctions":
                item["asset_type"] = classify_surplus_asset(item)

        self._prepare_output_dir()

        stats = {
            "pages_generated": 0,
            "pallet_pages": 0,
            "itad_pages": 0,
            "index_pages": 0,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

        # Generate homepage
        self._generate_homepage(pallet_data, itad_data)
        stats["pages_generated"] += 1
        stats["index_pages"] += 1

        # Generate pallet tracker pages
        pallet_stats = self._generate_pallet_pages(pallet_data)
        stats["pallet_pages"] = pallet_stats
        stats["pages_generated"] += pallet_stats

        # Generate ITAD Blue Book pages
        itad_stats = self._generate_itad_pages(itad_data)
        stats["itad_pages"] = itad_stats
        stats["pages_generated"] += itad_stats

        # Generate category index pages
        cat_stats = self._generate_category_indexes(pallet_data, itad_data)
        stats["index_pages"] += cat_stats
        stats["pages_generated"] += cat_stats

        # Generate sitemap
        self._generate_sitemap()
        stats["pages_generated"] += 1

        # Copy static assets
        self._copy_static_assets()

        logger.info("Site generation complete: %d total pages", stats["pages_generated"])
        return stats

    def _prepare_output_dir(self) -> None:
        if self.output_dir.exists():
            shutil.rmtree(self.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "pallets").mkdir(exist_ok=True)
        (self.output_dir / "hardware").mkdir(exist_ok=True)
        (self.output_dir / "category").mkdir(exist_ok=True)
        (self.output_dir / "api").mkdir(exist_ok=True)

    def _generate_homepage(
        self,
        pallet_data: list[dict[str, Any]],
        itad_data: list[dict[str, Any]],
    ) -> None:
        template = self.env.get_template("index.html")
        surplus_listings = [
            item for item in pallet_data
            if str(item.get("platform") or "").casefold() == "gsa auctions"
        ]
        liquidation_listings = [
            item for item in pallet_data
            if str(item.get("platform") or "").casefold() != "gsa auctions"
        ]
        priced_pallets = [
            item for item in liquidation_listings
            if item.get("total_msrp") is not None
            and float(item.get("total_msrp") or 0) > 0
            and item.get("spread_pct") is not None
        ]
        price_metrics_available = bool(priced_pallets)
        sort_key = (
            (lambda item: item.get("spread") or 0)
            if price_metrics_available
            else (lambda item: item.get("current_bid") or 0)
        )
        top_surplus = sorted(
            surplus_listings,
            key=lambda item: item.get('current_bid') or 0,
            reverse=True,
        )[:10]
        top_pallets = sorted(liquidation_listings, key=sort_key, reverse=True)[:10]
        featured_auctions = top_surplus if surplus_listings else top_pallets
        featured_auction_label = (
            "Government Surplus Auctions" if surplus_listings else "Liquidation Pallet Listings"
        )
        top_hardware = sorted(
            itad_data,
            key=lambda item: item.get("median_asking_price", item.get("avg_market_price")) or 0,
            reverse=True,
        )[:10]

        pallet_categories: dict[str, int] = {}
        for item in liquidation_listings:
            cat = item.get("category", "general")
            pallet_categories[cat] = pallet_categories.get(cat, 0) + 1
        surplus_categories: dict[str, int] = {}
        for item in surplus_listings:
            cat = item.get("asset_type", "other-surplus")
            surplus_categories[cat] = surplus_categories.get(cat, 0) + 1
        hardware_categories: dict[str, int] = {}
        for item in itad_data:
            cat = item.get("component_type", "other")
            hardware_categories[cat] = hardware_categories.get(cat, 0) + 1

        category_chart_data = surplus_categories or pallet_categories
        category_chart_title = (
            "Government Surplus by Asset Type" if surplus_categories
            else "Liquidation Pallets by Category"
        )
        total_msrp = sum(float(item.get("total_msrp") or 0) for item in priced_pallets)
        total_bid_value = sum(float(item.get("current_bid") or 0) for item in liquidation_listings)
        avg_spread_pct = (
            sum(float(item.get("spread_pct") or 0) for item in priced_pallets) / len(priced_pallets)
            if priced_pallets else None
        )

        html = template.render(
            top_pallets=top_pallets,
            top_surplus=top_surplus,
            featured_auctions=featured_auctions,
            featured_auction_label=featured_auction_label,
            top_hardware=top_hardware,
            pallet_categories=pallet_categories,
            surplus_categories=surplus_categories,
            category_chart_data=category_chart_data,
            category_chart_title=category_chart_title,
            hardware_categories=hardware_categories,
            total_auctions=len(pallet_data),
            total_surplus=len(surplus_listings),
            total_hardware=len(itad_data),
            total_msrp=total_msrp,
            total_bid_value=total_bid_value,
            avg_spread_pct=avg_spread_pct,
            price_metrics_available=price_metrics_available,
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            base_url=self.base_url,
        )
        (self.output_dir / "index.html").write_text(html, encoding="utf-8")

    def _generate_pallet_pages(self, pallet_data: list[dict[str, Any]]) -> int:
        template = self.env.get_template("pallet_listing.html")
        count = 0

        # Category comparisons must only use listings with observed retail values.
        cat_stats: dict[str, dict[str, list[float]]] = {}
        for item in pallet_data:
            msrp = item.get("total_msrp")
            spread = item.get("spread")
            if msrp is None or float(msrp or 0) <= 0 or spread is None:
                continue
            cat = item.get("category", "general")
            stats = cat_stats.setdefault(cat, {"spreads": [], "msrps": [], "cpus": []})
            stats["spreads"].append(float(spread))
            stats["msrps"].append(float(msrp))
            if item.get("cost_per_unit") is not None:
                stats["cpus"].append(float(item["cost_per_unit"]))

        for listing in pallet_data:
            summary = self.summarizer.summarize_pallet(listing)
            slug = self._slugify(listing.get("auction_id", f"pallet-{count}"))
            cat = listing.get("category", "general")
            if str(listing.get("platform") or "").casefold() == "gsa auctions":
                listing["category_url"] = f"{self.base_url}/category/surplus-{self._slugify(listing.get('asset_type', 'other-surplus'))}.html"
            else:
                listing["category_url"] = f"{self.base_url}/category/pallets-{self._slugify(cat)}.html"
            has_price_metrics = (
                listing.get("total_msrp") is not None
                and float(listing.get("total_msrp") or 0) > 0
                and listing.get("spread") is not None
            )

            page_analytics = None
            if has_price_metrics and cat in cat_stats and cat_stats[cat]["spreads"]:
                cs = cat_stats[cat]
                spread_values = cs["spreads"]
                listing_spread = float(listing["spread"])
                spread_rank = sum(value > listing_spread for value in spread_values) + 1
                avg_cat_spread = sum(spread_values) / len(spread_values)
                median_cpu = median(cs["cpus"]) if cs["cpus"] else None
                cpu = listing.get("cost_per_unit")
                page_analytics = {
                    "spread_rank": spread_rank,
                    "total_in_category": len(spread_values),
                    "spread_percentile": round(
                        (1 - spread_rank / max(len(spread_values), 1)) * 100, 1
                    ),
                    "avg_category_spread": round(avg_cat_spread, 2),
                    "median_category_cpu": round(median_cpu, 2) if median_cpu is not None else None,
                    "total_category_msrp": round(sum(cs["msrps"]), 2),
                    "spread_vs_avg": round(listing_spread - avg_cat_spread, 2),
                    "cpu_vs_median": (
                        round(float(cpu) - median_cpu, 2)
                        if cpu is not None and median_cpu is not None else None
                    ),
                }

            # Similar auctions are price-comparable only when both have observed MSRP.
            similar: list[dict[str, Any]] = []
            if has_price_metrics:
                same_cat = [
                    item for item in pallet_data
                    if item.get("category") == cat
                    and item.get("auction_id") != listing.get("auction_id")
                    and item.get("total_msrp") is not None
                    and float(item.get("total_msrp") or 0) > 0
                    and item.get("spread") is not None
                ]
                same_cat.sort(
                    key=lambda item: abs(float(item["spread"]) - float(listing["spread"]))
                )
                similar = same_cat[:5]

            html = template.render(
                listing=listing,
                summary=summary,
                similar_listings=similar,
                analytics=page_analytics,
                base_url=self.base_url,
                generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            )

            filepath = self.output_dir / "pallets" / f"{slug}.html"
            filepath.write_text(html, encoding="utf-8")
            count += 1

        return count

    def _generate_itad_pages(self, itad_data: list[dict[str, Any]]) -> int:
        template = self.env.get_template("itad_listing.html")
        count = 0

        for record in itad_data:
            summary = self.summarizer.summarize_hardware(record)
            slug = record.get("slug", self._slugify(record["model"]))

            # Find related hardware for comparison
            same_type = [
                h for h in itad_data
                if h.get("component_type") == record.get("component_type")
                and h.get("model") != record.get("model")
            ][:8]

            html = template.render(
                record=record,
                summary=summary,
                related_hardware=same_type,
                base_url=self.base_url,
                generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            )

            filepath = self.output_dir / "hardware" / f"{slug}.html"
            filepath.write_text(html, encoding="utf-8")
            count += 1

        return count

    def _generate_category_indexes(
        self,
        pallet_data: list[dict[str, Any]],
        itad_data: list[dict[str, Any]],
    ) -> int:
        index_template = self.env.get_template("pallet_index.html")
        itad_index_template = self.env.get_template("itad_index.html")
        count = 0
        pallet_cats: dict[str, list] = {}
        surplus_cats: dict[str, list] = {}
        for item in pallet_data:
            if str(item.get("platform") or "").casefold() == "gsa auctions":
                asset_type = item.get("asset_type") or classify_surplus_asset(item)
                surplus_cats.setdefault(asset_type, []).append(item)
            else:
                cat = item.get("category", "general")
                pallet_cats.setdefault(cat, []).append(item)

        def render_auction_category(category, items, collection_label, filename, category_heading=None):
            nonlocal count
            priced_items = [
                item for item in items
                if item.get("total_msrp") is not None
                and float(item.get("total_msrp") or 0) > 0
                and item.get("spread") is not None
            ]
            has_prices = bool(priced_items)
            items_sorted = sorted(
                items,
                key=lambda item: (
                    float(item.get("spread") or 0)
                    if has_prices else float(item.get("current_bid") or 0)
                ),
                reverse=True,
            )
            avg_spread = (
                sum(float(item["spread"]) for item in priced_items) / len(priced_items)
                if priced_items else None
            )
            total_value = (
                sum(float(item["total_msrp"]) for item in priced_items)
                if priced_items else None
            )
            html = index_template.render(
                category=category,
                category_heading=category_heading or category.replace("-", " ").title(),
                collection_label=collection_label,
                listings=items_sorted,
                total_listings=len(items),
                avg_spread=avg_spread,
                total_value=total_value,
                price_metrics_available=has_prices,
                priced_listing_count=len(priced_items),
                base_url=self.base_url,
                generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            )
            (self.output_dir / "category" / filename).write_text(html, encoding="utf-8")
            count += 1

        for cat, items in pallet_cats.items():
            render_auction_category(
                cat, items, "Liquidation Pallets", f"pallets-{self._slugify(cat)}.html"
            )
        for asset_type, items in surplus_cats.items():
            render_auction_category(
                asset_type, items, "Government Surplus", f"surplus-{self._slugify(asset_type)}.html"
            )
        all_surplus = [item for items in surplus_cats.values() for item in items]
        if all_surplus:
            render_auction_category(
                "government-surplus", all_surplus, "Government Surplus",
                "surplus-government-surplus.html", "All Government Surplus"
            )

        itad_cats: dict[str, list] = {}
        for item in itad_data:
            cat = item.get("component_type", "other")
            itad_cats.setdefault(cat, []).append(item)
        for cat, items in itad_cats.items():
            items_sorted = sorted(
                items,
                key=lambda item: item.get("median_asking_price", item.get("avg_market_price")) or 0,
                reverse=True,
            )
            model_medians = [
                float(item.get("median_asking_price", item.get("avg_market_price")))
                for item in items
                if item.get("median_asking_price", item.get("avg_market_price")) is not None
            ]
            html = itad_index_template.render(
                category=cat,
                hardware_items=items_sorted,
                total_items=len(items),
                avg_price=median(model_medians) if model_medians else 0,
                base_url=self.base_url,
                generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            )
            (self.output_dir / "category" / f"hardware-{self._slugify(cat)}.html").write_text(html, encoding="utf-8")
            count += 1

        # Keep the legacy pallet-category routes available for real pallet feeds.
        for cat in ("consumer-electronics", "computers-networking", "home-garden", "general-merchandise"):
            filepath = self.output_dir / "category" / f"pallets-{cat}.html"
            if not filepath.exists():
                render_auction_category(
                    cat, [], "Liquidation Pallets", f"pallets-{cat}.html"
                )
        for cat in ("servers", "networking", "gpus", "memory"):
            filepath = self.output_dir / "category" / f"hardware-{cat}.html"
            if filepath.exists():
                continue
            html = itad_index_template.render(
                category=cat, hardware_items=[], total_items=0, avg_price=0,
                base_url=self.base_url,
                generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            )
            filepath.write_text(html, encoding="utf-8")
            count += 1
        return count

    @staticmethod
    def _is_noindex_page(html_file: Path) -> bool:
        """Return whether a generated page explicitly asks search engines not to index it."""
        try:
            soup = BeautifulSoup(html_file.read_text(encoding="utf-8"), "lxml")
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not inspect robots metadata for %s: %s", html_file, exc)
            return False

        robots = soup.find("meta", attrs={"name": "robots"})
        directives = str(robots.get("content") or "").casefold().split(",") if robots else []
        return any(directive.strip() == "noindex" for directive in directives)

    def _generate_sitemap(self) -> None:
        """Generate a sitemap containing only pages eligible for search indexing."""
        html_files = sorted(self.output_dir.rglob("*.html"))
        pages: list[str] = []
        noindex_pages: list[str] = []
        for html_file in html_files:
            relative_path = str(html_file.relative_to(self.output_dir)).replace("\\", "/")
            if self._is_noindex_page(html_file):
                noindex_pages.append(relative_path)
            else:
                pages.append(relative_path)

        now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sitemap_entries: list[str] = []

        if self.base_url:
            for page in pages:
                priority = "1.0" if page == "index.html" else "0.8"
                location = f"{self.base_url}/{quote(page, safe='/')}"
                sitemap_entries.append(
                    "  <url>\n"
                    f"    <loc>{escape(location)}</loc>\n"
                    f"    <lastmod>{now}</lastmod>\n"
                    "    <changefreq>daily</changefreq>\n"
                    f"    <priority>{priority}</priority>\n"
                    "  </url>"
                )
        else:
            logger.warning(
                "No absolute base_url supplied; writing an empty sitemap. "
                "Pass --base-url when building a deployable site."
            )

        sitemap = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(sitemap_entries)
            + "\n</urlset>"
        )
        (self.output_dir / "sitemap.xml").write_text(sitemap, encoding="utf-8")

        robots_lines = ["User-agent: *", "Allow: /"]
        if self.base_url:
            robots_lines.append(f"Sitemap: {self.base_url}/sitemap.xml")
        (self.output_dir / "robots.txt").write_text(
            "\n".join(robots_lines) + "\n",
            encoding="utf-8",
        )

        # Also generate a JSON API endpoint with summary data.
        api_data = {
            "total_pages": len(html_files),
            "indexable_pages": len(pages),
            "noindex_pages": len(noindex_pages),
            "sitemap_urls": len(sitemap_entries),
            "site_url": self.base_url or None,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "categories": sorted({
                str(Path(page).parent)
                for page in pages
                if str(Path(page).parent) != "."
            }),
        }
        (self.output_dir / "api" / "stats.json").write_text(
            json.dumps(api_data, indent=2),
            encoding="utf-8",
        )

    def _copy_static_assets(self) -> None:
        """Copy any static assets (CSS, images) to the output directory."""
        static_dir = self.template_dir / "static"
        if static_dir.exists():
            shutil.copytree(static_dir, self.output_dir / "static", dirs_exist_ok=True)

    @staticmethod
    def _slugify(text: str) -> str:
        import re
        slug = text.lower()
        slug = re.sub(r"[^a-z0-9]+", "-", slug)
        return slug.strip("-")[:80]
