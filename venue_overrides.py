#!/usr/bin/env python3
"""Confirmed venue corrections for multi-team events / tournaments.

Trackwrestling's team-schedule feed has no venue for events (tri/quad meets,
invitationals): column [16] on those rows is the team whose schedule is being
viewed (always "Shawnee"), so every event row came out with location "Shawnee".
When a venue has been confirmed from the schools' published athletics
schedules, record it in data/venue_overrides.json keyed by season and by the
Trackwrestling event id (the parent event id for split tri/quad rows).

apply_venue_overrides() is called at the end of every schedule-writing step
(tw.parsers / scraper_hybrid parsers, schedule_enrich, event_duals) so the
correction survives refreshes.  Only the "location" field is changed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
OVERRIDES_PATH = ROOT / "data" / "venue_overrides.json"


def load_venue_overrides(season: Optional[str] = None,
                         path: Path = OVERRIDES_PATH) -> Dict[str, Dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if season is None:
        try:
            from season_config import CURRENT_SEASON  # noqa: WPS433
            season = CURRENT_SEASON
        except Exception:
            season = None
    out: Dict[str, Dict[str, Any]] = {}
    for seas, events in (doc or {}).items():
        if season is not None and seas != season:
            continue
        for eid, ov in (events or {}).items():
            if isinstance(ov, dict) and ov.get("location"):
                out[str(eid)] = ov
    return out


def apply_venue_overrides(schedule: List[Dict[str, Any]],
                          season: Optional[str] = None) -> int:
    """Set location on every row of an overridden event. Returns rows changed."""
    overrides = load_venue_overrides(season)
    if not overrides or not schedule:
        return 0
    changed = 0
    for row in schedule:
        if not isinstance(row, dict):
            continue
        eid = str(row.get("parent_event_id") or row.get("event_id") or "").strip()
        if not eid:
            continue  # never match on an empty id
        ov = overrides.get(eid)
        if ov and row.get("location") != ov["location"]:
            row["location"] = ov["location"]
            changed += 1
    return changed


def apply_to_doc(doc: Dict[str, Any], season: Optional[str] = None) -> int:
    if not isinstance(doc, dict):
        return 0
    return apply_venue_overrides(doc.get("schedule") or [], season)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Apply confirmed venue overrides to season schedule files")
    ap.add_argument("--season", default="2026-27")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    for p in (ROOT / "data" / "seasons" / a.season / "schedule.json", ROOT / "data" / "wrestling_data.json"):
        doc = json.loads(p.read_text(encoding="utf-8"))
        n = apply_to_doc(doc, a.season)
        print(p.relative_to(ROOT), "rows changed:", n)
        if a.write and n:
            p.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
