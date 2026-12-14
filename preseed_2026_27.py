#!/usr/bin/env python3
"""2026-27 NJSIAA District Pre-Seed points for every Shawnee wrestler.

Total = own prestige (career-best NJSIAA individual finish, chart col 1)
        + sum of best 20 bout points (caliber.score_bout_list).
Opponent finishes come only from the prior 3 seasons (2023-24..2025-26).
Writes data/preseed_2026_27.json and extends data/opponent_advancement.json
(`preseed_lookups`) with every opponent resolved.  Re-run after each match day.
"""
from __future__ import annotations
import json
from collections import OrderedDict
from pathlib import Path
from caliber import (score_bout_list, prior_seasons_for, lookup_opponent_code,
                     name_key, school_key)

ROOT = Path(__file__).resolve().parent
FORM = "2026-27"
SEASONS = prior_seasons_for(FORM, 3)
ADV = ROOT / "data" / "opponent_advancement.json"
OUT = ROOT / "data" / "preseed_2026_27.json"


def load(p):
    return json.loads((ROOT / p).read_text())


def collect_bouts():
    sched = load("data/seasons/2026-27/schedule.json")
    ids = {}
    for b in load("data/dual_appearances.json")["bouts"]:
        ids[name_key(b["name"])] = b["wrestler_id"]
    ev_bouts = {}
    for b in load("data/dual_appearances.json")["bouts"]:
        ev_bouts[(b["wrestler_id"], b["event_id"])] = b["level"]
    per = OrderedDict()
    for eid, t in sched.get("tournament_results", {}).items():
        for w in t.get("wrestlers", []):
            wid = ids.get(name_key(w["wrestler"]))
            if (wid, eid) in ev_bouts and ev_bouts[(wid, eid)] != "Varsity":
                continue
            for b in w["bouts"]:
                if b.get("win_type") == "Bye":
                    continue
                per.setdefault((wid, w["wrestler"]), []).append({
                    "date": t["date_iso"], "event": t["event_name"], "event_id": eid,
                    "weight": b["weight"], "round": b.get("round"),
                    "result": b["result"], "win_type": b["win_type"],
                    "score": b["score"], "fall_seconds": b.get("fall_seconds"),
                    "opp": b.get("opponent_wrestler") or "",
                    "opp_team": b["opponent_team"],
                })
    return per


def main():
    adv = json.loads(ADV.read_text())
    prest = load("data/prestige.json")["wrestlers"]
    per = collect_bouts()
    out, missing, lookups = [], {}, {}
    for (wid, name), bouts in per.items():
        rows, top20, allsum = score_bout_list(bouts, adv, for_season=FORM,
                                              seasons_for_opp=SEASONS)
        for r in rows:
            if r.get("opp"):
                code, key, note = lookup_opponent_code(adv, r["opp"], r["opp_team"], seasons=SEASONS)
                k = f'{name_key(r["opp"])}|{school_key(r["opp_team"])}'
                lookups[k] = {"opponent": r["opp"], "school": r["opp_team"],
                              "athlete_id": key, "code": code or "No post-season",
                              "found": bool(key), "note": note}
                if not key:
                    missing[k] = f'{r["opp"]} ({r["opp_team"]})'
        p = prest.get(wid) or {}
        pp = float(p.get("prestige_points") or 0)
        out.append({
            "wrestler_id": wid, "name": name, "prestige": pp,
            "prestige_finish": p.get("advancement"), "prestige_season": p.get("season"),
            "caliber_top20": top20, "caliber_all": allsum,
            "total": pp + top20, "bouts_scored": sum(1 for r in rows if r.get("match_points") is not None),
            "bouts": rows,
        })
    out.sort(key=lambda x: -x["total"])
    OUT.write_text(json.dumps({
        "schema_version": 1, "form_season": FORM, "opponent_seasons": SEASONS,
        "wrestlers": out, "unresolved_opponents": sorted(missing.values()),
    }, indent=2) + "\n")
    adv["preseed_lookups"] = {"form_season": FORM, "opponent_seasons": SEASONS,
                              "entries": lookups}
    ADV.write_text(json.dumps(adv, indent=2) + "\n")
    for o in out:
        print(f'{o["name"]:32} {o["prestige"]:5} + {o["caliber_top20"]:6} = {o["total"]:6}  ({o["bouts_scored"]} bouts)')
    print("unresolved:", sorted(missing.values()))


if __name__ == "__main__":
    main()
