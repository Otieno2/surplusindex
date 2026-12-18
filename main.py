"""SurplusIndex CLI — automated liquidation data collection and static site generation.

Usage:
    python main.py scrape              # Collect live data
    python main.py scrape --demo       # Write clearly labelled synthetic data
    python main.py generate            # Generate the static site from saved data
    python main.py build               # Live scrape + generate + similarity check
    python main.py build --demo        # Explicitly build with synthetic data
    python main.py check               # Run similarity check on generated pages
    python main.py demo                # Convenience alias for an explicit demo build
"""

import json
import logging
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import click
import pandas as pd

from generators.similarity_checker import SimilarityChecker
from generators.site_generator import SiteGenerator
from scrapers.demo_data import generate_demo_itad, generate_demo_pallets
from scrapers.gsa_history import read_gsa_history, record_gsa_observations
from scrapers.itad_scraper import ITADScraper
from scrapers.pallet_scraper import PalletScraper
from scrapers.partner_feed import load_authorized_partner_feeds, merge_hardware_records

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("surplusindex")

DATA_DIR = Path("data")
OUTPUT_DIR = Path("output")
DATA_STATUS_FILE = "status.json"


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _read_records(name: str) -> list[dict[str, Any]]:
    """Read a saved dataset, returning an empty list when it does not exist."""
    path = DATA_DIR / f"{name}.json"
    if not path.exists():
        return []
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise click.ClickException(f"Cannot read {path}: {exc}") from exc
    if not isinstance(records, list):
        raise click.ClickException(f"Expected {path} to contain a JSON list.")
    return records


def _write_dataset(name: str, records: list[dict[str, Any]]) -> None:
    """Persist one dataset in the CSV and JSON formats used by the project."""
    pd.DataFrame(records).to_csv(DATA_DIR / f"{name}.csv", index=False)
    (DATA_DIR / f"{name}.json").write_text(
        json.dumps(records, indent=2, default=str),
        encoding="utf-8",
    )


def _read_itad_price_history_archive() -> list[dict[str, Any]]:
    """Read the independent archive of historical records from live collections.

    The archive is deliberately separate from the current-listings dataset:
    a model can disappear from today's scrape without deleting its history.
    Only archives explicitly marked as live are eligible for reuse.
    """
    path = DATA_DIR / "itad_price_history.json"
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read ITAD price-history archive: %s", exc)
        return []

    if not isinstance(payload, dict) or payload.get("source") != "live":
        logger.warning("Ignoring an ITAD price-history archive without live provenance.")
        return []

    models = payload.get("models")
    if not isinstance(models, list):
        logger.warning("Ignoring malformed ITAD price-history archive: models must be a list.")
        return []

    return [
        item for item in models
        if isinstance(item, dict)
        and str(item.get("model") or "").strip()
        and isinstance(item.get("price_history"), list)
    ]


def _write_itad_price_history_archive(
    records: list[dict[str, Any]],
    *,
    generated_at: str,
    max_points: int = 365,
) -> None:
    """Persist daily histories for all models, including models absent today."""
    by_model: dict[tuple[str, str], dict[str, Any]] = {}

    for record in records:
        model = str(record.get("model") or "").strip()
        component = str(record.get("component_type") or "").strip()
        if not model:
            continue
        key = (component.casefold(), model.casefold())
        entry = by_model.setdefault(
            key,
            {
                "component_type": component,
                "model": model,
                "price_history": {},
            },
        )

        points = record.get("price_history")
        if not isinstance(points, list):
            continue
        for point in points:
            if not isinstance(point, dict):
                continue
            date_value = str(point.get("date") or "")[:10]
            try:
                datetime.strptime(date_value, "%Y-%m-%d")
            except ValueError:
                continue
            raw_price = point.get(
                "median_asking_price",
                point.get("avg_price"),
            )
            try:
                price = float(raw_price)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(price) or price <= 0:
                continue

            normalized = dict(point)
            normalized["date"] = date_value
            normalized["median_asking_price"] = round(price, 2)
            normalized.setdefault("avg_price", round(price, 2))
            entry["price_history"][date_value] = normalized

    archived_models: list[dict[str, Any]] = []
    for entry in by_model.values():
        dated_points = entry.pop("price_history")
        points = [dated_points[date] for date in sorted(dated_points)]
        entry["price_history"] = points[-max(1, int(max_points)):]
        archived_models.append(entry)

    archived_models.sort(
        key=lambda item: (
            str(item["component_type"]).casefold(),
            str(item["model"]).casefold(),
        )
    )

    payload = {
        "version": 1,
        "source": "live",
        "generated_at": generated_at,
        "max_points_per_model": max(1, int(max_points)),
        "models": archived_models,
    }
    path = DATA_DIR / "itad_price_history.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _read_previous_status() -> dict[str, Any]:
    path = DATA_DIR / DATA_STATUS_FILE
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Could not read previous data status; old data will not be assumed to be live.")
        return {}
    return payload if isinstance(payload, dict) else {}


def _append_itad_price_history(
    current_records: list[dict[str, Any]],
    previous_records: list[dict[str, Any]],
    *,
    collected_at: str | None = None,
    max_points: int = 365,
) -> list[dict[str, Any]]:
    """Attach one trustworthy daily asking-price snapshot to each fresh model.

    Historical points are inherited only from a previously verified live feed
    (the caller enforces provenance). Existing legacy points using avg_price
    remain readable, while new points record the median and evidence counts.
    Multiple successful runs on the same UTC date replace that date's point.
    """
    fallback_time = collected_at or datetime.now(timezone.utc).isoformat()
    prior_by_model: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for previous in previous_records:
        model = str(previous.get("model") or "").strip().casefold()
        component = str(previous.get("component_type") or "").strip().casefold()
        if not model:
            continue
        points = previous.get("price_history")
        if isinstance(points, list):
            prior_by_model.setdefault((component, model), []).extend(
                dict(point) for point in points if isinstance(point, dict)
            )

    def parse_observation_time(value: Any) -> datetime:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            parsed = datetime.fromisoformat(fallback_time.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    enriched: list[dict[str, Any]] = []
    for source_record in current_records:
        record = dict(source_record)
        model_key = (
            str(record.get("component_type") or "").strip().casefold(),
            str(record.get("model") or "").strip().casefold(),
        )
        points_by_date: dict[str, dict[str, Any]] = {}

        for old_point in prior_by_model.get(model_key, []):
            raw_price = old_point.get(
                "median_asking_price",
                old_point.get("avg_price"),
            )
            try:
                price = float(raw_price)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(price) or price <= 0:
                continue
            date_value = str(old_point.get("date") or "")[:10]
            try:
                datetime.strptime(date_value, "%Y-%m-%d")
            except ValueError:
                continue
            normalized = dict(old_point)
            normalized["median_asking_price"] = round(price, 2)
            normalized.setdefault("avg_price", round(price, 2))
            points_by_date[date_value] = normalized

        raw_current_price = record.get(
            "median_asking_price",
            record.get("avg_market_price"),
        )
        try:
            current_price = float(raw_current_price)
        except (TypeError, ValueError):
            current_price = 0.0

        if (
            record.get("currency") == "USD"
            and math.isfinite(current_price)
            and current_price > 0
        ):
            observed_at = parse_observation_time(record.get("last_updated") or fallback_time)
            date_value = observed_at.date().isoformat()
            snapshot = {
                "date": date_value,
                "observed_at": observed_at.isoformat(),
                "median_asking_price": round(current_price, 2),
                # Compatibility for already-shipped chart data and consumers.
                "avg_price": round(current_price, 2),
                "min_price": record.get("min_price"),
                "max_price": record.get("max_price"),
                "active_listings": int(record.get("active_listings") or 0),
                "price_sources": int(record.get("price_sources") or 0),
                "currency": "USD",
                "data_basis": "active_listing_asking_prices",
            }
            points_by_date[date_value] = snapshot

        history = [points_by_date[key] for key in sorted(points_by_date)]
        record["price_history"] = history[-max(1, int(max_points)):]
        enriched.append(record)

    return enriched


def collect_data(
    *,
    demo: bool,
    pallet_count: int = 200,
    itad_count: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Collect data and record provenance without substituting demo data for live results.

    A failed individual feed may reuse its last successful *live* dataset. Synthetic
    data is never silently reused by a live run. A run with no fresh live records
    fails so CI cannot deploy a build that merely looks fresh.
    """
    ensure_data_dir()
    now = datetime.now(timezone.utc).isoformat()
    previous_status = _read_previous_status()
    previous_datasets = previous_status.get("datasets", {})
    if not isinstance(previous_datasets, dict):
        previous_datasets = {}
    previous_itad_entry = previous_datasets.get("itad", {})
    previous_itad_was_live = (
        isinstance(previous_itad_entry, dict)
        and previous_itad_entry.get("source") == "live"
    )
    # Read the prior file before a fresh scrape overwrites it. Synthetic/demo
    # history is deliberately not eligible for carry-forward into live data.
    previous_live_itad = _read_records("itad") if previous_itad_was_live else []
    archived_live_itad = _read_itad_price_history_archive()

    if demo:
        logger.warning("DEMO MODE: writing synthetic records. Do not present these as live market data.")
        pallets = generate_demo_pallets(pallet_count)
        itad = generate_demo_itad(itad_count)
        _write_dataset("pallets", pallets)
        _write_dataset("itad", itad)
        status = {
            "run_at": now,
            "mode": "demo",
            "datasets": {
                "pallets": {
                    "status": "demo",
                    "source": "synthetic_demo",
                    "record_count": len(pallets),
                    "last_successful_fetch": None,
                },
                "itad": {
                    "status": "demo",
                    "source": "synthetic_demo",
                    "record_count": len(itad),
                    "last_successful_fetch": None,
                },
            },
        }
    else:
        logger.info("Running live scrapers...")
        pallet_scraper = PalletScraper()
        itad_scraper = ITADScraper()
        try:
            fresh_pallets = pallet_scraper.scrape()
            fresh_itad = itad_scraper.scrape()
        finally:
            # Scrapers also close their own browser after a normal scrape; these
            # calls cover exceptions raised midway through collection.
            pallet_scraper.close()
            itad_scraper.close()

        partner_pallets, partner_itad, partner_feed_status = load_authorized_partner_feeds()
        fresh_pallets.extend(partner_pallets)
        fresh_itad = merge_hardware_records(fresh_itad, partner_itad)

        # Track GSA bid/status changes only from this successful live collection.
        # The separate archive is never populated from demo or synthetic records.
        gsa_history, gsa_history_status = record_gsa_observations(
            fresh_pallets,
            DATA_DIR / "gsa_auction_history.json",
            collected_at=now,
        )

        has_fresh_data = bool(fresh_pallets or fresh_itad)
        pallets: list[dict[str, Any]] = []
        itad: list[dict[str, Any]] = []
        dataset_status: dict[str, dict[str, Any]] = {}

        for name, fresh_records in (
            ("pallets", fresh_pallets),
            ("itad", fresh_itad),
        ):
            previous_entry = previous_datasets.get(name, {})
            if not isinstance(previous_entry, dict):
                previous_entry = {}

            if fresh_records:
                records = fresh_records
                if name == "itad":
                    history_context = archived_live_itad + previous_live_itad
                    records = _append_itad_price_history(
                        records,
                        history_context,
                        collected_at=now,
                    )
                    _write_itad_price_history_archive(
                        history_context + records,
                        generated_at=now,
                    )
                _write_dataset(name, records)
                dataset_status[name] = {
                    "status": "fresh",
                    "source": "live",
                    "record_count": len(records),
                    "last_successful_fetch": now,
                }
            else:
                # Only reuse a previous dataset when its provenance says it came
                # from a successful live run. Never carry demo records into prod.
                previous_records = _read_records(name)
                previous_was_live = previous_entry.get("source") == "live"
                if previous_records and previous_was_live:
                    records = previous_records
                    dataset_status[name] = {
                        "status": "stale",
                        "source": "live",
                        "record_count": len(records),
                        "last_successful_fetch": previous_entry.get("last_successful_fetch"),
                    }
                    logger.warning(
                        "No new %s records; preserving %d records from the last successful live run.",
                        name,
                        len(records),
                    )
                else:
                    records = []
                    dataset_status[name] = {
                        "status": "unavailable",
                        "source": "none",
                        "record_count": 0,
                        "last_successful_fetch": None,
                    }
                    # Replace any unverified or synthetic file with an empty
                    # dataset. Otherwise a separate "generate" process could
                    # accidentally read demo records left by an earlier run.
                    _write_dataset(name, [])

            if name == "pallets":
                government_surplus_count = sum(
                    1 for item in records
                    if str(item.get("platform") or "").casefold() == "gsa auctions"
                )
                dataset_status[name]["record_breakdown"] = {
                    "government_surplus": government_surplus_count,
                    "liquidation_pallets": len(records) - government_surplus_count,
                }
                pallets = records
            else:
                itad = records

        status = {
            "run_at": now,
            "mode": "live",
            "datasets": dataset_status,
            "partner_feeds": partner_feed_status,
            "gsa_auction_history": gsa_history_status,
        }

    status_path = DATA_DIR / DATA_STATUS_FILE
    status_path.write_text(json.dumps(status, indent=2), encoding="utf-8")

    if not demo and not has_fresh_data:
        raise click.ClickException(
            "No fresh live records were collected from either feed. "
            "Existing verified live data was preserved, but this run must not be deployed."
        )

    return pallets, itad, status


def _copy_gsa_history_to_output(history: dict[str, Any]) -> None:
    """Publish the public GSA auction change-history archive with the site."""
    api_dir = OUTPUT_DIR / "api"
    api_dir.mkdir(parents=True, exist_ok=True)
    (api_dir / "gsa-auction-history.json").write_text(
        json.dumps(history, indent=2),
        encoding="utf-8",
    )


def _copy_data_status_to_output(status: dict[str, Any] | None = None) -> None:
    """Publish machine-readable source freshness alongside the generated site."""
    source = DATA_DIR / DATA_STATUS_FILE
    if status is None and source.exists():
        try:
            status = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise click.ClickException(f"Cannot read data status file: {exc}") from exc
    if status is None:
        status = {"mode": "unknown", "datasets": {}}

    api_dir = OUTPUT_DIR / "api"
    api_dir.mkdir(parents=True, exist_ok=True)
    (api_dir / "data-status.json").write_text(
        json.dumps(status, indent=2),
        encoding="utf-8",
    )


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def cli(verbose: bool) -> None:
    """SurplusIndex — automated liquidation and IT hardware market intelligence."""
    if verbose:
        logging.getLogger().setLevel(logging.DEBUG)


@cli.command()
@click.option("--demo", is_flag=True, help="Use synthetic demo data instead of live scraping")
@click.option("--pallet-count", default=200, show_default=True, help="Number of demo pallet listings")
@click.option("--itad-count", default=None, type=int, help="Number of demo ITAD records (all if not set)")
def scrape(demo: bool, pallet_count: int, itad_count: int | None) -> None:
    """Collect live data, or synthetic data when --demo is explicitly selected."""
    pallets, itad, status = collect_data(
        demo=demo,
        pallet_count=pallet_count,
        itad_count=itad_count,
    )
    logger.info(
        "Saved %d pallet listings and %d ITAD records (%s mode).",
        len(pallets),
        len(itad),
        status["mode"],
    )


@cli.command()
@click.option("--base-url", default="", help="Base URL for the generated site")
def generate(base_url: str) -> None:
    """Generate the static site from saved data."""
    pallet_file = DATA_DIR / "pallets.json"
    itad_file = DATA_DIR / "itad.json"

    # A first deployment must be able to publish the site shell before
    # the first successful scraper run. Missing feeds are represented as
    # empty datasets, never as synthetic products.
    ensure_data_dir()
    if not pallet_file.exists():
        _write_dataset("pallets", [])
    if not itad_file.exists():
        _write_dataset("itad", [])

    pallets = _read_records("pallets")
    itad = _read_records("itad")
    logger.info("Generating site from %d pallets and %d hardware records...", len(pallets), len(itad))

    generator = SiteGenerator(
        template_dir="templates",
        output_dir=str(OUTPUT_DIR),
        base_url=base_url,
    )
    status = _read_previous_status()
    gsa_history = read_gsa_history(DATA_DIR / "gsa_auction_history.json")
    stats = generator.generate(pallets, itad, data_status=status, gsa_history=gsa_history)
    _copy_data_status_to_output(status)
    _copy_gsa_history_to_output(gsa_history)

    logger.info("Generation complete!")
    logger.info("  Pages generated: %d", stats["pages_generated"])
    logger.info("  Pallet pages: %d", stats["pallet_pages"])
    logger.info("  ITAD pages: %d", stats["itad_pages"])
    logger.info("  Index pages: %d", stats["index_pages"])


@cli.command()
@click.option("--sample-size", default=100, show_default=True, help="Number of pages to sample for comparison")
@click.option(
    "--report-json",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Optional path for a machine-readable report, including all violating page pairs",
)
def check(sample_size: int, report_json: Path | None) -> None:
    """Run cosine similarity check on generated pages."""
    if not OUTPUT_DIR.exists():
        raise click.ClickException("No output directory found. Run 'generate' first.")

    checker = SimilarityChecker()
    result = checker.check_pages(str(OUTPUT_DIR), sample_size=sample_size)

    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(
            json.dumps(result, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        logger.info("Wrote full similarity report to %s", report_json)

    logger.info("Similarity Check Results:")
    logger.info("  Pages checked: %d", result["sample_size"])
    logger.info("  Pairs compared: %d", result["pairs_checked"])
    logger.info("  Avg similarity: %.2f%%", result["avg_similarity"] * 100)
    logger.info("  Max similarity: %.2f%%", result["max_similarity"] * 100)
    logger.info("  Threshold: %.0f%%", result["threshold"] * 100)
    logger.info("  Violations: %d", result["total_violations"])
    logger.info("  PASSED: %s", result["passed"])

    if not result["passed"]:
        logger.error("FAIL: %d page pairs exceed the similarity threshold", result["total_violations"])
        for violation in result["violations"][:5]:
            logger.error(
                "  %s <-> %s: %.2f%%",
                violation["page_a"],
                violation["page_b"],
                violation["similarity"] * 100,
            )
        raise click.ClickException("similarity check failed")


@cli.command()
@click.option("--base-url", default="", help="Base URL for the generated site")
@click.option("--demo", is_flag=True, help="Use synthetic demo data (never enabled by default)")
@click.option("--pallet-count", default=200, show_default=True, help="Number of demo pallet listings")
@click.option("--itad-count", default=None, type=int, help="Number of demo ITAD records (all if not set)")
def build(base_url: str, demo: bool, pallet_count: int, itad_count: int | None) -> None:
    """Run live collection, site generation, and similarity validation."""
    pallets, itad, status = collect_data(
        demo=demo,
        pallet_count=pallet_count,
        itad_count=itad_count,
    )

    logger.info("Generating static site...")
    generator = SiteGenerator(
        template_dir="templates",
        output_dir=str(OUTPUT_DIR),
        base_url=base_url,
    )
    gsa_history = read_gsa_history(DATA_DIR / "gsa_auction_history.json")
    stats = generator.generate(pallets, itad, data_status=status, gsa_history=gsa_history)
    _copy_data_status_to_output(status)
    _copy_gsa_history_to_output(gsa_history)
    logger.info("Generated %d pages.", stats["pages_generated"])

    logger.info("Running similarity check...")
    checker = SimilarityChecker()
    result = checker.check_pages(str(OUTPUT_DIR), sample_size=80)
    logger.info(
        "Avg similarity: %.2f%% | Max: %.2f%% | Threshold: %.0f%%",
        result["avg_similarity"] * 100,
        result["max_similarity"] * 100,
        result["threshold"] * 100,
    )

    report = {
        "build_time": datetime.now(timezone.utc).isoformat(),
        "data_status": status,
        "stats": stats,
        "similarity": result,
    }
    (OUTPUT_DIR / "api" / "build-report.json").write_text(
        json.dumps(report, indent=2, default=str),
        encoding="utf-8",
    )

    if not result["passed"]:
        logger.error("BUILD FAILED — %d page pairs exceed similarity threshold", result["total_violations"])
        raise click.ClickException("similarity check failed")

    logger.info("BUILD SUCCESSFUL — All pages pass similarity check")


@cli.command()
@click.option("--pallet-count", default=200, show_default=True, help="Number of demo pallet listings")
def demo(pallet_count: int) -> None:
    """Build a local demonstration using explicitly synthetic data."""
    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(
        build,
        ["--demo", "--pallet-count", str(pallet_count)],
    )
    if result.output:
        click.echo(result.output)
    if result.exception:
        raise click.ClickException(f"Demo build failed: {result.exception}")


if __name__ == "__main__":
    cli()
