#!/usr/bin/env python3
"""List Shawnee's duals under their parent multi-team event (tri / quad).

Trackwrestling's event pages carry (a) the teams entered in the event and
(b) once the host builds them, the scheduled duals (getTeamSchedule with
parentEventId). This script turns each multi-team dual-meet event row into one
row per Shawnee dual, using the same shape the 2025-26 archive uses
(parent_event_id / multi_meet / split / split_note, opponent logo fields) so
the schedule + home pages and the results ledger can record per-dual results.

Rules
  * Only TW "D" (dual-meet) events with no opponent on the row are considered.
  * Duals TW has scheduled for Shawnee inside the event are used as-is
    (dual_id, start time).  Source "tw_duals".
  * Otherwise, a tri/quad (2-3 other teams listed) is a round robin: Shawnee
    faces each listed team, at the event time.  Source "event_teams".
  * Bigger fields (e.g. dual tournaments with 5+ other teams) are left as one
    row - Shawnee's bracket/pool is not known until TW builds the duals.
  * Never matches rows on an empty event id.  Idempotent: re-running rebuilds
    the children of an event and keeps any result already recorded on them.

Usage:
  python event_duals.py --season 2026-27              # dry run, prints plan
  python event_duals.py --season 2026-27 --write
Raw TW pages are never written; only names / ids / times are kept.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from school_aliases import load_logos_map, lookup_logo
from season_config import load_season
from tw.client import TwClient
from tw.parsers import format_date, format_time

ROOT = Path(__file__).resolve().parent
MAX_ROUND_ROBIN_OPPONENTS = 3
SHAWNEE_RE = re.compile(r"shawnee", re.I)
RESULT_KEYS = ("result", "score_shawnee", "score_opp", "score_display", "status", "completed",
               "expandable", "tournament_key")


def _clean(name: str) -> str:
    s = re.sub(r",\s*NJ$", "", str(name or "").strip(), flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def plan_event(client: TwClient, cfg: Dict[str, Any], eid: str) -> Dict[str, Any]:
    team_id = str(cfg["team_id"])
    teams = client.get_event_teams(eid)
    others = [t for t in teams if t["tw_team_id"] != team_id and not SHAWNEE_RE.search(t["name"])]
    duals = []
    for row in client.get_event_duals(eid, team_id):
        opp = _clean(row[19]) if len(row) > 19 else ""
        if not opp or SHAWNEE_RE.search(opp):
            opp = _clean(row[16]) if len(row) > 16 else ""
        if not opp or SHAWNEE_RE.search(opp) or not row[0]:
            continue
        duals.append({"dual_id": str(row[0]), "opponent": opp,
                      "time_raw": str(row[4] or ""), "date_raw": str(row[3] or "")})
    if duals:
        return {"source": "tw_duals", "teams": [t["name"] for t in teams], "duals": duals}
    if 1 <= len(others) <= MAX_ROUND_ROBIN_OPPONENTS:
        return {"source": "event_teams", "teams": [t["name"] for t in teams],
                "duals": [{"dual_id": None, "opponent": _clean(t["name"]), "time_raw": None, "date_raw": None}
                          for t in others]}
    return {"source": None, "teams": [t["name"] for t in teams], "duals": [],
            "skipped": "no scheduled duals and %d other teams listed" % len(others)}


def apply_to_schedule(schedule: List[Dict[str, Any]], plans: Dict[str, Dict[str, Any]],
                      logos_map: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    done: set = set()
    for ev in schedule:
        eid = str(ev.get("parent_event_id") or ev.get("event_id") or "").strip()
        plan = plans.get(eid) if eid else None   # guard: never match an empty id
        if not plan or not plan.get("duals"):
            out.append(ev)
            continue
        if eid in done:
            continue            # extra stale child of an event already rebuilt
        done.add(eid)
        # Parent template + previously recorded results (keyed by opponent slug)
        old = {}
        for r in schedule:
            if str(r.get("parent_event_id") or "").strip() == eid and r.get("opponent_slug"):
                old[r["opponent_slug"]] = r
        parent = copy.deepcopy(ev)
        for k in ("opponent", "opponent_slug", "opponent_logo", "opponent_logo_local", "logo_source",
                  "score_shawnee", "score_opp", "score_display", "result", "split", "split_note",
                  "parent_event_id", "multi_meet", "dual_id"):
            parent.pop(k, None)
        name = parent.get("event_name") or "Multi-team dual"
        kids = []
        for d in plan["duals"]:
            child = copy.deepcopy(parent)
            child["opponent"] = d["opponent"]
            child["parent_event_id"] = eid
            child["multi_meet"] = True
            child["split"] = True
            child["split_note"] = f"Part of {name}"
            child["home_away"] = parent.get("home_away") or "event"
            child["result"] = child["score_shawnee"] = child["score_opp"] = child["score_display"] = None
            child["status"] = "scheduled"
            child["completed"] = False
            if d.get("dual_id"):
                child["dual_id"] = d["dual_id"]
            if d.get("time_raw"):
                child["time_raw"] = d["time_raw"]
                child["time"] = format_time(d["time_raw"])
            info = lookup_logo(d["opponent"], logos_map, make_badge=True)
            if info.get("opponent"):
                child["opponent"] = info["opponent"]
            child["opponent_slug"] = info.get("opponent_slug")
            child["opponent_logo"] = info.get("opponent_logo")
            child["opponent_logo_local"] = info.get("opponent_logo_local")
            if info.get("logo_source"):
                child["logo_source"] = info["logo_source"]
            child["filter_opponent"] = child["opponent"]
            prev = old.get(child["opponent_slug"])
            if prev:
                for k in RESULT_KEYS:
                    if k in prev:
                        child[k] = prev[k]
            kids.append(child)
        kids.sort(key=lambda c: (str(c.get("time_raw") or ""), str(c.get("opponent") or "")))
        out.extend(kids)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", default="2026-27")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    cfg = load_season(a.season)
    c = TwClient(cfg["season_id"], cfg["team_id"], cfg["gb_id"])
    c.mint_session("TeamSchedule.jsp")
    kinds = {str(r[0]): str(r[11] or "").upper() for r in c.get_team_schedule()}
    sched_path = ROOT / "data" / "seasons" / a.season / "schedule.json"
    data_path = ROOT / "data" / "wrestling_data.json"
    sdoc = json.loads(sched_path.read_text())
    plans: Dict[str, Dict[str, Any]] = {}
    for ev in sdoc["schedule"]:
        eid = str(ev.get("parent_event_id") or ev.get("event_id") or "").strip()
        if not eid or eid in plans or kinds.get(eid) != "D":
            continue
        if ev.get("opponent") and not ev.get("split"):
            continue
        plans[eid] = plan_event(c, cfg, eid)
        p = plans[eid]
        print(eid, ev.get("event_name"), "->", p["source"], [d["opponent"] for d in p["duals"]],
              p.get("skipped", ""))
    logos_map = load_logos_map(ROOT / "data" / "logos.json")
    events = {str(e.get("parent_event_id") or e.get("event_id")) for e in sdoc["schedule"]}
    for path in (sched_path, data_path):
        doc = json.loads(path.read_text())
        doc["schedule"] = apply_to_schedule(doc["schedule"], plans, logos_map)
        from venue_overrides import apply_venue_overrides
        apply_venue_overrides(doc["schedule"], a.season)
        print(path.name, "rows", len(doc["schedule"]))
        if a.write:
            path.write_text(json.dumps(doc, indent=2, ensure_ascii=False))
    meta_path = ROOT / "data" / "seasons" / a.season / "meta.json"
    if a.write and meta_path.exists():
        meta = json.loads(meta_path.read_text())
        meta["event_count"] = len(events)
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
