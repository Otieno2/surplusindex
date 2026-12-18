"""Compact change history for public GSA Auctions listing observations.

The archive records the first live observation and later changes to published
auction fields. Identical daily checks are not duplicated.
"""

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_TRACKED_FIELDS = (
    "auction_status",
    "current_bid",
    "end_time",
    "reserve_amount",
    "bid_increment",
)


def _empty_archive() -> dict[str, Any]:
    return {
        "version": 1,
        "source": "live",
        "source_name": "GSA Auctions",
        "generated_at": None,
        "observation_policy": (
            "Records the first live observation and subsequent changes to the "
            "published high bid, auction status, end date, reserve, or bid increment. "
            "Unchanged collection runs are not duplicated."
        ),
        "max_observations_per_auction": 365,
        "auctions": [],
    }


def _timestamp(value: Any, fallback: str) -> str:
    """Normalize an observation timestamp to timezone-aware UTC ISO format."""
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        parsed = datetime.fromisoformat(fallback.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _number_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, 2)


def _normalise_status(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    return {
        "active": "Active",
        "preview": "Preview",
        "scheduled": "Scheduled",
    }.get(text.casefold(), text)


def read_gsa_history(path: Path) -> dict[str, Any]:
    """Read a live-provenance archive, or return an empty archive if absent."""
    if not path.exists():
        return _empty_archive()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read GSA auction history archive {path}: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"GSA auction history archive {path} must contain an object.")
    if payload.get("source") != "live":
        return _empty_archive()
    auctions = payload.get("auctions")
    if not isinstance(auctions, list):
        raise ValueError(f"GSA auction history archive {path} has no valid auctions list.")
    payload.setdefault("version", 1)
    payload.setdefault("source_name", "GSA Auctions")
    payload.setdefault("generated_at", None)
    payload.setdefault("observation_policy", _empty_archive()["observation_policy"])
    payload.setdefault("max_observations_per_auction", 365)
    return payload


def record_gsa_observations(
    records: list[dict[str, Any]],
    path: Path,
    *,
    collected_at: str | None = None,
    max_observations_per_auction: int = 365,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Append initial or changed observations from fresh GSA auction records."""
    fallback = _timestamp(collected_at or datetime.now(timezone.utc).isoformat(),
                          datetime.now(timezone.utc).isoformat())
    archive = read_gsa_history(path)
    by_id: dict[str, dict[str, Any]] = {
        str(item.get("auction_id")): item
        for item in archive["auctions"]
        if isinstance(item, dict) and str(item.get("auction_id") or "").strip()
    }

    new_observations = 0
    initial_observations = 0
    updated_ids: set[str] = set()
    processed_ids: set[str] = set()

    # De-duplicate a run defensively so one listing cannot create multiple
    # history events merely because a source response repeated its lot.
    latest_records: dict[str, dict[str, Any]] = {}
    for record in records:
        if str(record.get("platform") or "").strip().casefold() != "gsa auctions":
            continue
        auction_id = str(record.get("auction_id") or "").strip()
        if auction_id:
            latest_records[auction_id] = record

    for auction_id, record in latest_records.items():
        observed_at = _timestamp(record.get("scraped_at"), fallback)
        snapshot = {
            "observed_at": observed_at,
            "auction_status": _normalise_status(record.get("auction_status")),
            "current_bid": _number_or_none(record.get("current_bid")),
            "end_time": str(record.get("end_time") or "").strip() or None,
            "reserve_amount": _number_or_none(record.get("reserve_amount")),
            "bid_increment": _number_or_none(record.get("bid_increment")),
            "currency": "USD",
        }

        entry = by_id.get(auction_id)
        if entry is None:
            entry = {
                "auction_id": auction_id,
                "title": str(record.get("title") or "").strip(),
                "source_url": str(record.get("source_url") or "").strip(),
                "first_seen_at": observed_at,
                "last_seen_at": observed_at,
                "observations": [],
            }
            by_id[auction_id] = entry

        observations = entry.get("observations")
        if not isinstance(observations, list):
            observations = []
            entry["observations"] = observations

        previous = observations[-1] if observations else None
        if previous is None:
            changed_fields = list(_TRACKED_FIELDS)
            event_type = "initial"
        else:
            changed_fields = [
                field for field in _TRACKED_FIELDS
                if previous.get(field) != snapshot.get(field)
            ]
            event_type = "update"

        if previous is None or changed_fields:
            event = {
                **snapshot,
                "event_type": event_type,
                "changed_fields": changed_fields,
            }
            observations.append(event)
            observations[:] = observations[-max(1, int(max_observations_per_auction)):]
            new_observations += 1
            if event_type == "initial":
                initial_observations += 1
            else:
                updated_ids.add(auction_id)

        entry["title"] = str(record.get("title") or entry.get("title") or "").strip()
        entry["source_url"] = str(record.get("source_url") or entry.get("source_url") or "").strip()
        entry["last_seen_at"] = observed_at
        processed_ids.add(auction_id)

    archive["generated_at"] = fallback
    archive["max_observations_per_auction"] = max(1, int(max_observations_per_auction))
    archive["auctions"] = sorted(
        by_id.values(),
        key=lambda item: str(item.get("auction_id") or ""),
    )

    if processed_ids:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(archive, indent=2), encoding="utf-8")

    observation_count = sum(
        len(item.get("observations", []))
        for item in archive["auctions"]
        if isinstance(item.get("observations"), list)
    )
    summary = {
        "status": "tracking" if archive["auctions"] else "awaiting_live_gsa_data",
        "tracked_auctions": len(archive["auctions"]),
        "observation_count": observation_count,
        "new_observations": new_observations,
        "initial_observations": initial_observations,
        "updated_auctions": len(updated_ids),
        "last_checked_at": fallback if processed_ids else archive.get("generated_at"),
    }
    return archive, summary
