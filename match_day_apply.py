#!/usr/bin/env python3
"""Apply posted Trackwrestling dual results for one parent event (tri/quad) to the
current-season site data.

Pulls each dual's bout grid (TwClient.get_dual_matches, forfeits included), then updates
  - schedule child rows (score/result/final/expandable) in data/wrestling_data.json and
    data/seasons/<season>/schedule.json
  - tournament_results[<event>] bout cards
  - dual_scores / season records / results.json / meta.json
  - roster W-L + win-type breakdown, stats.json, history/<season>_stats.json
Net points are varsity-only: Fall/FF/DQ/Inj 6, TF 5, MD 4, Dec 3 (wins add, losses subtract).

Usage:
  python match_day_apply.py --season 2026-27 --event 10979561132 [--dry-run]
Then: python event_duals.py --season 2026-27 --write ; python players_build.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

from season_config import load_season
from tournament_results import build_event_results, is_shawnee, parse_bout_row, points_for_win_type
from tw.client import TwClient

ROOT = Path(__file__).resolve().parent
KEY_BY_TYPE = {
    "fall": "fall", "pin": "fall", "tech. fall": "tech", "technical fall": "tech",
    "maj. dec.": "maj", "major decision": "maj", "decision": "dec", "forfeit": "ff",
    "injury default": "inj", "default": "inj", "disqualified": "dq",
    "sudden victory": "sv", "tie breaker": "tb",
}
BREAK_KEYS = ["fall", "tech", "maj", "dec", "sv", "tb", "ff", "inj", "dq"]
POINTS = {"fall": 6, "ff": 6, "inj": 6, "dq": 6, "tech": 5, "maj": 4, "dec": 3, "sv": 3, "tb": 3}


def nkey(n: str) -> str:
    s = re.sub(r"[\x60'\"]", "", (n or "").lower())
    s = re.sub(r"\(.*?\)", " ", s)
    parts = re.findall(r"[a-z]+", s)
    return (parts[0] + parts[-1]) if len(parts) >= 2 else "".join(parts)


def _n(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def row_to_bout(r: List[Any], opp_name: str) -> Dict[str, Any]:
    """DualMatches grid row -> parse_bout_row-style bout dict (team names cleaned)."""
    x: List[Any] = [None] * 32
    t1 = "Shawnee" if re.search("shawnee", str(r[23] or ""), re.I) else opp_name
    t2 = "Shawnee" if re.search("shawnee", str(r[27] or ""), re.I) else opp_name
    x[0] = r[0]
    x[1] = r[2]
    x[2] = r[3]
    x[3] = r[4]
    x[6] = str(r[9])
    x[7] = str(_n(r[10]) + _n(r[11]) + _n(r[12]))
    x[10] = str(_n(r[13]) + _n(r[14]) + _n(r[15]))
    x[13] = r[16] if _n(r[16]) else None
    x[16], x[17], x[18], x[19] = r[21], r[22], t1, r[24]
    x[20], x[21], x[22], x[23] = r[25], r[26], t2, r[28]
    x[24] = r[29] or r[4]
    x[25] = r[5]
    b = parse_bout_row(x)
    assert b, r
    return b


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", default="2026-27")
    ap.add_argument("--event", required=True, help="parent event id")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cfg = load_season(a.season)
    eid = str(a.event)
    wd_path = ROOT / "data" / "wrestling_data.json"
    sd_path = ROOT / "data" / "seasons" / a.season / "schedule.json"
    wd = json.loads(wd_path.read_text())
    sd = json.loads(sd_path.read_text())
    kids = [r for r in sd["schedule"] if str(r.get("parent_event_id")) == eid and r.get("dual_id")]
    if not kids:
        print("no child duals for", eid)
        return 2
    client = TwClient(cfg["season_id"], cfg["team_id"], cfg["gb_id"])
    client.mint_session("TeamSchedule.jsp")
    sched = {str(r[0]): r for r in client.get_event_duals(eid, str(cfg["team_id"]))}

    bouts: List[Dict[str, Any]] = []
    for k in kids:
        did = str(k["dual_id"])
        grid = client.get_dual_matches(did)
        if not grid:
            print("no bouts posted yet for dual", did, k["opponent"])
            return 3
        for r in grid:
            bouts.append(row_to_bout(r, k["opponent"]))
    res = build_event_results(eid, bouts)
    ds = res["dual_scores"]
    for k in kids:
        s = ds.get(k["opponent"])
        t = sched.get(str(k["dual_id"]))
        if not s:
            print("no score for", k["opponent"])
            return 4
        if t and (str(int(float(t[18]))), str(int(float(t[21])))) != (str(s["shawnee"]), str(s["opp"])):
            print("MISMATCH vs TW schedule score", k["opponent"], s, t[18], t[21])
            return 5
    print("dual scores:", {k: v["score_display"] + " " + v["result"] for k, v in ds.items()})

    # --- per-wrestler tallies (varsity) ---
    roster = wd["roster"]
    by_key = {nkey(w["name"]): w for w in roster}
    tally: Dict[str, Dict[str, Any]] = {}
    for b in res["bouts"]:
        w = by_key.get(nkey(b["shawnee_wrestler"]))
        if not w:
            print("UNMATCHED wrestler", b["shawnee_wrestler"])
            return 6
        t = tally.setdefault(w["wrestler_id"], {"name": w["name"], "W": 0, "L": 0, "weights": set(),
                                                  **{"w_" + k: 0 for k in BREAK_KEYS}, **{"l_" + k: 0 for k in BREAK_KEYS},
                                                  "pts": 0})
        key = KEY_BY_TYPE.get(str(b["win_type"]).lower().strip(), "dec")
        t["weights"].add(str(b["weight"]))
        if b["result"] == "W":
            t["W"] += 1
            t["w_" + key] += 1
            t["pts"] += POINTS[key]
        else:
            t["L"] += 1
            t["l_" + key] += 1
            t["pts"] -= POINTS[key]
    # sanity vs TW roster W-L
    tw = {str(x[0]): (_n(x[17]), _n(x[18])) for x in client.get_wrestlers()}
    bad = [(t["name"], (t["W"], t["L"]), tw.get(i)) for i, t in tally.items() if tw.get(i) != (t["W"], t["L"])]
    extra = [(i, v) for i, v in tw.items() if v != (0, 0) and i not in tally]
    print("tallied wrestlers:", len(tally), "W-L mismatches vs TW roster:", bad, "TW W-L not in bouts:", extra)
    if bad or extra:
        return 7
    wins = sum(1 for k in kids if ds[k["opponent"]]["result"] == "W")
    print("bouts:", len(res["bouts"]), "team W:", wins)
    first_date = kids[0].get("date_iso")
    if a.dry_run:
        for t in tally.values():
            print(" ", t["name"], t["W"], t["L"], sorted(t["weights"]), "pts", t["pts"])
        return 0

    # --- varsity appearances (feeds varsity.py / varsity_assignments.py) ---
    ap_path = ROOT / "data" / "dual_appearances.json"
    ap_doc = json.loads(ap_path.read_text()) if ap_path.exists() else {}
    if ap_doc.get("season") != a.season:
        ap_doc = {"schema_version": 1, "season": a.season, "season_id": str(cfg["season_id"]), "source": "dual bout grids", "bouts": []}
    ap_doc["bouts"] = [b for b in ap_doc.get("bouts", []) if str(b.get("event_id")) != eid]
    for b in res["bouts"]:
        w = by_key[nkey(b["shawnee_wrestler"])]
        ap_doc["bouts"].append({"wrestler_id": w["wrestler_id"], "name": w["name"], "weight": str(b["weight"]),
                                "event_id": eid, "date_iso": first_date, "opponent": b["opponent_team"], "level": "Varsity"})
    ap_doc.pop("note", None)
    ap_path.write_text(json.dumps(ap_doc, indent=2) + "\n")

    # --- schedule rows (both docs) ---
    for doc in (wd, sd):
        for r in doc["schedule"]:
            if str(r.get("parent_event_id")) == eid and str(r.get("dual_id") or "") in {str(k["dual_id"]) for k in kids}:
                s = ds[r["opponent"]]
                r.update({"score_shawnee": s["shawnee"], "score_opp": s["opp"], "score_display": s["score_display"],
                          "result": s["result"], "status": "final", "completed": True,
                          "expandable": True, "tournament_key": eid, "filter_opponent": r["opponent"]})
    first = kids[0]
    tr_entry = {"event_id": eid, "event_name": first.get("event_name"), "date_iso": first.get("date_iso"),
                "source_file": "dual bout grids", "opponents": res["opponents"], "dual_scores": ds,
                "wrestlers": res["wrestlers"], "shawnee_bout_count": res["shawnee_bout_count"],
                "status": "final", "completed": True}
    for doc in (wd, sd):
        doc.setdefault("tournament_results", {})[eid] = tr_entry

    # --- season record / duals list ---
    done = [r for r in wd["schedule"] if r.get("result") in ("W", "L", "T") and (r.get("event_kind") == "D" or r.get("split") or r.get("opponent"))]
    done.sort(key=lambda r: (r.get("date_iso") or "", r.get("time_raw") or "", r.get("opponent") or ""))
    W = sum(r["result"] == "W" for r in done); L = sum(r["result"] == "L" for r in done); T = sum(r["result"] == "T" for r in done)
    rec = f"{W}-{L}" + (f"-{T}" if T else "")
    duals, cum_w, cum_l = [], 0, 0
    for r in done:
        cum_w += r["result"] == "W"; cum_l += r["result"] == "L"
        loc = r.get("location") or ""
        home = bool(re.search("shawnee", loc, re.I))
        duals.append({"opponent": r["opponent"], "shawnee": r["score_shawnee"], "opp": r["score_opp"], "result": r["result"],
                      "date_iso": r.get("date_iso"), "event_id": r.get("parent_event_id") or r.get("event_id"),
                      "split": bool(r.get("split")), "conference": False,
                      "home_away": "home" if home else "away",
                      "opponent_logo_local": r.get("opponent_logo_local"), "opponent_logo": r.get("opponent_logo"),
                      "opponent_slug": r.get("opponent_slug"), "score_display": r["score_display"],
                      "source": "bout_derived", "validation": None, "location": loc,
                      "location_display": ("Home" if home else "Away") + " \u00b7 " + loc,
                      "cumulative_record": f"{cum_w}-{cum_l}"})
    away_w = sum(1 for d in duals if d["home_away"] == "away" and d["result"] == "W")
    away_l = sum(1 for d in duals if d["home_away"] == "away" and d["result"] == "L")
    home_w = sum(1 for d in duals if d["home_away"] == "home" and d["result"] == "W")
    home_l = sum(1 for d in duals if d["home_away"] == "home" and d["result"] == "L")
    wd["dual_scores"] = {"record": rec, "wins": W, "losses": L, "ties": T, "conference_record": "0-0",
                         "home_record": f"{home_w}-{home_l}", "away_record": f"{away_w}-{away_l}", "duals": duals}
    for m in (wd["metadata"],):
        m.update({"dual_record": rec, "conference_record": "0-0", "home_record": f"{home_w}-{home_l}",
                  "away_record": f"{away_w}-{away_l}", "mode": "in_season", "status": "in_season", "season_status": "in_season"})
    sd.update({"status": "in_season", "season_status": "in_season", "dual_record": rec, "conference_record": "0-0",
               "home_record": f"{home_w}-{home_l}", "away_record": f"{away_w}-{away_l}"})
    wd["standings"] = {"season": wd["standings"].get("season"), "note": "Olympic Conference standings not yet available.",
                       "teams": [], "shawnee_dual_record": rec, "conference_record": "0-0"}

    # --- roster rows ---
    def apply_roster(lst):
        for w in lst:
            t = tally.get(w["wrestler_id"])
            if not t:
                continue
            w["wins"], w["losses"] = t["W"], t["L"]
            w["pins"] = t["w_fall"]; w["tech_falls"] = t["w_tech"]
            w["major_decisions"] = t["w_maj"]; w["decisions"] = t["w_dec"]
            if lst is wd["roster"]:
                w["weights_wrestled"] = sorted(t["weights"], key=lambda z: int(z) if z.isdigit() else 999)
    apply_roster(wd["roster"])
    rpath = ROOT / "data" / "seasons" / a.season / "roster.json"
    rdoc = json.loads(rpath.read_text()); apply_roster(rdoc); rpath.write_text(json.dumps(rdoc, indent=2) + "\n")

    # --- stats files ---
    for sp in (ROOT / "data" / "seasons" / a.season / "stats.json", ROOT / "data" / "history" / f"{a.season}_stats.json"):
        doc = json.loads(sp.read_text())
        for row in doc["wrestlers"]:
            t = tally.get(str(row.get("wrestler_id")))
            ws = sorted(t["weights"], key=lambda z: int(z) if z.isdigit() else 999) if t else []
            if t:
                row["weight"] = ws[0] if len(ws) == 1 else row.get("weight")
                row["weights"] = ", ".join(ws)
            row.update({"win": t["W"] if t else 0, "loss": t["L"] if t else 0, "wins": t["W"] if t else 0, "losses": t["L"] if t else 0,
                        "pins": t["w_fall"] if t else 0, "record_scope": "varsity_only"})
            for k in BREAK_KEYS:
                row["w_" + k] = t["w_" + k] if t else 0
                row["l_" + k] = t["l_" + k] if t else 0
            row["team_points"] = row["points"] = t["pts"] if t else 0
            row["has_capture_breakdown"] = True
        doc["has_breakdown"] = True
        doc["source"] = "wrestling_data.json (in season)"
        doc["breakdown_source"] = "dual bout grids"
        doc["breakdown_points_convention"] = ("standard_dual_scoring_varsity_net (Fall/FF/DQ/Inj-Def=6, TF=5, MD=4, Dec/SV/TB=3); "
                                              "records + W/L types + NET points from varsity only")
        sp.write_text(json.dumps(doc, indent=2) + "\n")

    # --- results.json / meta.json / index ---
    base = ROOT / "data" / "seasons" / a.season
    rj = json.loads((base / "results.json").read_text())
    rj.update({"status": "in_season", "season_status": "in_season", "shawnee_dual_record": rec, "conference_record": "0-0",
               "note": "Dual meets only \u2014 tournaments listed on Schedule.", "rows": duals, "duals": duals})
    rj.pop("note_preseason", None)
    (base / "results.json").write_text(json.dumps(rj, indent=2) + "\n")
    mj = json.loads((base / "meta.json").read_text())
    mj.update({"status": "in_season", "season_status": "in_season", "dual_record": rec, "conference_record": "0-0"})
    (base / "meta.json").write_text(json.dumps(mj, indent=2) + "\n")
    stj = json.loads((base / "standings.json").read_text())
    stj.update({"status": "in_season", "note": "Olympic Conference standings not yet available."})
    (base / "standings.json").write_text(json.dumps(stj, indent=2) + "\n")
    ip = ROOT / "data" / "seasons" / "index.json"
    ij = json.loads(ip.read_text())
    for s in ij["seasons"]:
        if s["id"] == a.season:
            s["status"] = "in_season"
    ip.write_text(json.dumps(ij, indent=2) + "\n")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    wd["metadata"]["generated_at"] = datetime.now(ZoneInfo("America/New_York")).replace(microsecond=0).isoformat()
    wd_path.write_text(json.dumps(wd, indent=2, ensure_ascii=False) + "\n")
    sd_path.write_text(json.dumps(sd, indent=2, ensure_ascii=False) + "\n")
    print("applied; record", rec)
    return 0


if __name__ == "__main__":
    sys.exit(main())
