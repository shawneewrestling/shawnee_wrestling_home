#!/usr/bin/env python3
"""Build archived-season content (roster, full roster, varsity, bouts, stats,
schedule bout panels) for past seasons from Trackwrestling getWrestlerMatches pulls.

Targeted: only touches the seasons passed on the command line. Never touches the
current season, data/varsity.json, home roster, or any season not listed.

Inputs:
  /workspace/shawnee/tw_hist_pull/<season>/{wrestlers_raw,matches_raw}.json  (tw_history_pull.py)
  data/seasons/<season>/{schedule,results}.json  (existing NJ.com schedule/scores)
  data/history/<season>_stats.json  (existing sheet stats)

Rules:
  - Varsity bouts only for records, win types, and points (JV never counts).
  - Points are NET dual values: wins add, losses subtract
    (Fall/FF/DQ/Inj 6, TF 5, MD 4, Dec/SV/TB 3). Byes / unscored bouts skipped.
  - Multi-weight wrestlers list weights ascending.
  - Nothing is invented: unmatched items are listed in the build report.

Usage: python archive_seasons_build.py 2021-22 2022-23 2023-24 2024-25
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tournament_results import parse_bout_row, wrestler_cards, points_for_win_type  # noqa: E402
from history_build import (  # noqa: E402
    NJSIAA_WEIGHTS, enrich_bout_for_history, short_to_label, _now, load_json, write_json,
)
from school_aliases import load_logos_map, lookup_logo  # noqa: E402


def attach_logo(name, logos):
    info = lookup_logo(name, logos, make_badge=False)
    return {k: info.get(k) for k in ("opponent_slug", "opponent_logo", "opponent_logo_local", "logo_source")}

RAW = Path("/workspace/shawnee/tw_hist_pull")
HISTORY = ROOT / "data" / "history"
SEASONS = ROOT / "data" / "seasons"
REPORT_DIR = ROOT / "data" / "build_reports"
PROTECTED = {"2025-26", "2026-27"}

PTS = {"fall": 6, "ff": 6, "dq": 6, "inj": 6, "tech": 5, "maj": 4, "dec": 3, "sv": 3, "tb": 3}
TYPES = ["fall", "tech", "maj", "dec", "sv", "tb", "ff", "inj", "dq"]
BREAKDOWN_KEYS = [f"{p}_{k}" for p in "wl" for k in TYPES]


def nk(n: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "", (n or "").lower())


def clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def last_first_key(name: str) -> str:
    s = re.sub(r"\(.*?\)|`.*?`", " ", name or "")
    parts = re.findall(r"[A-Za-z]+", s)
    if len(parts) < 2:
        return nk(name)
    return parts[-1].lower() + "|" + parts[0][0].lower()


def nickname_key(name: str) -> Optional[str]:
    m = re.search(r"[(`](.*?)[)`]", name or "")
    if not m:
        return None
    parts = re.findall(r"[A-Za-z]+", name)
    return nk(m.group(1) + parts[-1]) if parts else None


class NameIndex:
    """Match a TW name to another source's name without guessing across people."""

    def __init__(self, names: List[str]):
        self.full = {nk(n): n for n in names}
        lf = defaultdict(list)
        for n in names:
            lf[last_first_key(n)].append(n)
        self.lf = {k: v[0] for k, v in lf.items() if len(v) == 1}
        self.nick = {}
        for n in names:
            k = nickname_key(n)
            if k:
                self.nick[k] = n

    def find(self, name: str) -> Optional[str]:
        if nk(name) in self.full:
            return self.full[nk(name)]
        k = nickname_key(name)
        if k and k in self.full:
            return self.full[k]
        if nk(name) in self.nick:
            return self.nick[nk(name)]
        if k and k in self.nick:
            return self.nick[k]
        return self.lf.get(last_first_key(name))


def win_kind(win_type: Any) -> Optional[str]:
    w = str(win_type or "").lower()
    if not w:
        return None
    if "bye" in w:
        return "bye"
    if "med" in w and "forf" in w:
        return "inj"
    if "inj" in w:
        return "inj"
    if "disq" in w or w == "dq":
        return "dq"
    if "tech" in w:
        return "tech"
    if "maj" in w:
        return "maj"
    if "forfeit" in w or "forf" in w:
        return "ff"
    if "sud" in w or w.startswith("sv"):
        return "sv"
    if "tie break" in w or w.startswith("tb") or "utb" in w:
        return "tb"
    if "fall" in w:
        return "fall"
    if "dec" in w:
        return "dec"
    return None


def sort_weights(ws) -> List[str]:
    out = sorted({str(w) for w in ws if str(w).isdigit()}, key=int)
    return out


# ---------------------------------------------------------------- TW load
def load_tw(season: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    wr_raw = json.loads((RAW / season / "wrestlers_raw.json").read_text())
    m_raw = json.loads((RAW / season / "matches_raw.json").read_text())
    roster = []
    for w in wr_raw:
        roster.append({
            "wrestler_id": str(w[0]),
            "tw_name": clean(f"{w[2]} {w[3]}"),
            "first": clean(w[2]), "last": clean(w[3]),
            "roster_weight": str(w[9]) if w[9] not in (None, "") else None,
            "grade": clean(w[11]) or None,
        })
    names = {r["wrestler_id"]: r["tw_name"] for r in roster}
    bouts: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for wid, rows in m_raw.items():
        for r in rows or []:
            b = parse_bout_row(r)
            if not b:
                continue
            s1 = str(r[39] or "") == wid
            s2 = str(r[40] or "") == wid
            if not (s1 or s2):
                s1 = clean(r[18]).lower().startswith("shawnee")
            me, opp = (b["w1"], b["w2"]) if s1 else (b["w2"], b["w1"])
            ws = str(r[6] or "")
            res = ("W" if ((ws == "1") == s1) else "L") if ws in ("1", "2") else None
            for k in ("w1", "w2"):
                b[k] = {kk: (clean(vv) if isinstance(vv, str) else vv) for kk, vv in b[k].items()}
            dt = str(r[36] or "")
            kind = win_kind(b.get("win_type"))
            b.update({
                "shawnee_side": "w1" if s1 else "w2",
                "result": res,
                "shawnee_wrestler_id": wid,
                "shawnee_wrestler": names.get(wid) or clean(f"{me.get('first')} {me.get('last')}"),
                "opponent_team": clean(opp.get("team")) or None,
                "opponent_wrestler": clean(opp.get("name")) or None,
                "winner_name": clean(b.get("winner_name")) or None,
                "winner_team": clean(b.get("winner_team")) or None,
                "loser_name": clean(b.get("loser_name")) or None,
                "loser_team": clean(b.get("loser_team")) or None,
                "level": clean(r[35]) or None,
                "varsity": clean(r[35]).lower() == "varsity",
                "date_iso": f"{dt[:4]}-{dt[4:6]}-{dt[6:8]}" if len(dt) >= 8 else None,
                "event_id": str(r[42] or ""),
                "event_type": r[44],
                "event_name": clean(r[51]) or clean(r[38]),
                "kind": kind,
                "counted": kind not in (None, "bye") and res in ("W", "L"),
            })
            b["dual_points"] = PTS.get(kind, 0) if b["counted"] else 0
            bouts[(str(r[0]), wid)] = b
    return roster, list(bouts.values())


def varsity_summary(bouts: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for b in bouts:
        wid = b["shawnee_wrestler_id"]
        o = out.setdefault(wid, {"wins": 0, "losses": 0, "team_points": 0, "weights": Counter(),
                                 "dual_weights": Counter(), "dual_wins_at": Counter(),
                                 **{k: 0 for k in BREAKDOWN_KEYS}})
        if not b["varsity"] or not b["counted"]:
            continue
        wt = str(b.get("weight") or "")
        o["weights"][wt] += 1
        if b["event_type"] == "D":
            o["dual_weights"][wt] += 1
            if b["result"] == "W":
                o["dual_wins_at"][wt] += 1
        if b["result"] == "W":
            o["wins"] += 1
            o["w_" + b["kind"]] += 1
            o["team_points"] += PTS[b["kind"]]
        else:
            o["losses"] += 1
            o["l_" + b["kind"]] += 1
            o["team_points"] -= PTS[b["kind"]]
    return out


def net_from_breakdown(row: Dict[str, Any]) -> Optional[int]:
    w = sum(int(row.get("w_" + k) or 0) for k in TYPES)
    l_ = sum(int(row.get("l_" + k) or 0) for k in TYPES)
    if (w, l_) != (int(row.get("win") or row.get("wins") or 0), int(row.get("loss") or row.get("losses") or 0)):
        return None
    return sum(int(row.get("w_" + k) or 0) * PTS[k] for k in TYPES) - sum(
        int(row.get("l_" + k) or 0) * PTS[k] for k in TYPES)


def weights_str(ws: List[str], sep: str) -> Optional[str]:
    return sep.join(ws) if ws else None


# ---------------------------------------------------------------- stats
def update_stats(season: str, roster, summ, report) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Returns (stats_doc, wid->display name)."""
    path = HISTORY / f"{season}_stats.json"
    doc = load_json(path)
    rows = doc["wrestlers"]
    idx = NameIndex([r["name"] for r in rows])
    pi = load_json(ROOT / "data" / "players_index.json", {"wrestlers": []})
    pidx = NameIndex([w["name"] for w in pi["wrestlers"]])
    pages = {w["name"]: w.get("player_page") for w in pi["wrestlers"]}
    by_name = {r["name"]: r for r in rows}
    display: Dict[str, str] = {}
    seen_rows = set()
    recalc = season != "2024-25"  # 2024-25 already NET from bout file (6093a2a)
    sep = " / "
    changes = []
    for tw in roster:
        wid = tw["wrestler_id"]
        s = summ.get(wid) or {"wins": 0, "losses": 0}
        hit = idx.find(tw["tw_name"])
        if hit and hit not in seen_rows:
            seen_rows.add(hit)
            display[wid] = hit
            row = by_name[hit]
            before = (row.get("team_points"), row.get("grade"), row.get("weights"))
            if tw.get("grade"):
                row["grade"] = tw["grade"]
            # weights ascending
            ws_src = row.get("weights") or row.get("weight")
            ws = sort_weights(re.findall(r"\d+", str(ws_src or "")))
            if ws:
                if "/" in str(row.get("weights") or ""):
                    row_sep = " / " if " / " in str(row.get("weights")) else "/"
                    row["weights"] = row_sep.join(ws)
                if recalc and row.get("weight") and "/" in str(row.get("weight")):
                    row["weight"] = sep.join(ws)
            if recalc:
                sheet_wl = (int(row.get("win") or 0), int(row.get("loss") or 0))
                if (s["wins"], s["losses"]) == sheet_wl and sum(sheet_wl):
                    for k in BREAKDOWN_KEYS:
                        row[k] = s[k]
                    row["team_points"] = s["team_points"]
                    row["pins"] = s["w_fall"]
                    row["points_basis"] = "tw_varsity_bouts"
                else:
                    net = net_from_breakdown(row)
                    row["team_points"] = net
                    row["points_basis"] = "sheet_breakdown" if net is not None else None
                    if sum(sheet_wl) or s["wins"] + s["losses"]:
                        report["record_mismatch"].append({
                            "season": season, "name": hit, "sheet": f"{sheet_wl[0]}-{sheet_wl[1]}",
                            "tw_varsity": f"{s['wins']}-{s['losses']}", "kept": "sheet record",
                            "team_points": net,
                        })
                row["record_scope"] = "varsity_only"
            if not row.get("player_page"):
                ph = pidx.find(hit)
                if ph and pages.get(ph):
                    row["player_page"] = pages[ph]
            after = (row.get("team_points"), row.get("grade"), row.get("weights"))
            if before != after:
                changes.append({"name": hit, "before": before, "after": after})
        else:
            pname = pidx.find(tw["tw_name"])
            display[wid] = pname or tw["tw_name"]
            if s["wins"] + s["losses"] > 0:
                ws = sort_weights(s["weights"].keys())
                row = {
                    "name": display[wid], "win": s["wins"], "loss": s["losses"],
                    "wins": s["wins"], "losses": s["losses"],
                    "weight": weights_str(ws, sep) if recalc else (ws[0] if ws else None),
                    "weights": weights_str(ws, sep if recalc else "/"),
                    "grade": tw.get("grade"), "team_points": s["team_points"], "advancement": None,
                    **{k: s[k] for k in BREAKDOWN_KEYS},
                    "pins": s["w_fall"], "player_page": pages.get(pname) if pname else None,
                    "record_scope": "varsity_only", "points_basis": "tw_varsity_bouts",
                    "added_from_tw": True,
                }
                rows.append(row)
                report["stats_added"].append({"season": season, "name": row["name"],
                                              "record": f"{s['wins']}-{s['losses']}",
                                              "team_points": s["team_points"]})
    for r in rows:
        if r["name"] not in seen_rows and not r.get("added_from_tw"):
            report["stats_unmatched_to_tw"].append({"season": season, "name": r["name"]})
    doc["count"] = len(rows)
    doc["generated_at"] = _now()
    if recalc:
        doc["has_breakdown"] = True
        doc["breakdown_points_convention"] = (
            "standard_dual_scoring_varsity_net (Fall/FF/DQ/Inj-Def/Med-Forf=6, TF=5, MD=4, Dec/SV/TB=3); "
            "wins add, losses subtract; varsity bouts only; byes skipped. Breakdown + points from TW "
            "varsity bouts when TW varsity W-L equals the sheet record; otherwise sheet record and "
            "breakdown kept and points computed NET from the sheet breakdown."
        )
    report["stats_changes"][season] = len(changes)
    return doc, display


# ---------------------------------------------------------------- schedule
OPP_SPLIT = [
    re.compile(r"^(?P<opp>.+?) (?P<ev>\d{4} NJSIAA .+)$"),
    re.compile(r"^(?P<opp>Raritan) (?P<ev>Pine Barrens .+)$"),
]
STOP = {"the", "regional", "reg", "township", "twp", "high", "school", "schol", "h", "s", "hs",
        "prep", "preparatory", "boro", "edgewood", "florence", "of"}


def team_tokens(name: str) -> List[str]:
    s = (name or "").lower().replace("mount ", "mt ").replace("st.", "st").replace("'", "")
    toks = [t for t in re.findall(r"[a-z0-9]+", s) if t not in STOP]
    return toks


def same_team(a: str, b: str) -> bool:
    ta, tb = team_tokens(a), team_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    n = min(len(ta), len(tb))
    return ta[:n] == tb[:n]


def day_diff(a: str, b: str) -> int:
    from datetime import date
    try:
        da = date.fromisoformat(a[:10]); db = date.fromisoformat(b[:10])
        return abs((da - db).days)
    except Exception:
        return 99


TOURN_KEYS = ["district", "region", "state", "hunterdon", "leff", "adams", "tcnj", "escape", "beast"]


def tourn_key(name: str) -> Optional[str]:
    n = (name or "").lower()
    for k in TOURN_KEYS:
        if k in n:
            return k
    return None


def build_events(bouts: List[Dict[str, Any]]) -> "OrderedDict[str, Dict[str, Any]]":
    events: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for b in sorted(bouts, key=lambda x: (x["date_iso"] or "", x["event_id"])):
        if not b["varsity"]:
            continue
        e = events.setdefault(b["event_id"], {
            "event_id": b["event_id"], "date_iso": b["date_iso"], "event_type": b["event_type"],
            "event_name": b["event_name"], "bouts": [], "opp": Counter(),
        })
        e["bouts"].append(b)
        if b.get("opponent_team"):
            e["opp"][b["opponent_team"]] += 1
    for e in events.values():
        e["opponent"] = e["opp"].most_common(1)[0][0] if (e["event_type"] == "D" and e["opp"]) else None
    return events


def card_bouts(bouts: List[Dict[str, Any]], display: Dict[str, str]) -> List[Dict[str, Any]]:
    out = []
    for b in bouts:
        if not b["counted"]:
            continue
        bb = dict(b)
        name = display.get(b["shawnee_wrestler_id"]) or b["shawnee_wrestler"]
        bb["shawnee_wrestler"] = name
        if b["result"] == "W":
            bb["winner_name"], bb["winner_team"] = name, "Shawnee"
        else:
            bb["loser_name"], bb["loser_team"] = name, "Shawnee"
        out.append(bb)
    return out


def shawnee_cards(bouts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """wrestler_cards with tech-fall scores Shawnee-first (site flips losses to winner-first)."""
    cards = wrestler_cards(bouts)
    for c in cards:
        for b in c.get("bouts") or []:
            m = re.match(r"^TF (\d+)-(\d+)", str(b.get("score") or ""))
            if m:
                hi, lo = sorted((int(m.group(1)), int(m.group(2))), reverse=True)
                b["score"] = f"TF {hi}-{lo}" if b.get("result") == "W" else f"TF {lo}-{hi}"
    return cards


def winner_first_score(b: Dict[str, Any]) -> Optional[str]:
    if b.get("kind") in ("dec", "maj", "tech", "sv", "tb"):
        try:
            a, c = int(b.get("score_w1") or 0), int(b.get("score_w2") or 0)
        except (TypeError, ValueError):
            return None
        if a or c:
            return f"{max(a, c)}-{min(a, c)}"
    return None


def dual_scores(bouts):
    sc = defaultdict(lambda: [0, 0])
    for b in bouts:
        if b.get("opponent_team") and b["result"] in ("W", "L"):
            sc[b["opponent_team"]][0 if b["result"] == "W" else 1] += b["dual_points"]
    return {o: {"opponent": o, "shawnee": a, "opp": c,
                "result": "W" if a > c else ("L" if a < c else "T"), "score_display": f"{a}-{c}"}
            for o, (a, c) in sc.items()}


def fix_score_row(r: Dict[str, Any], logos) -> None:
    """Shawnee-first scores for losses; split event text out of opponent names."""
    a, c = r.get("score_shawnee"), r.get("score_opp")
    if r.get("result") == "L" and a is not None and c is not None and a > c:
        r["score_shawnee"], r["score_opp"] = c, a
    if r.get("result") == "W" and a is not None and c is not None and a < c:
        r["score_shawnee"], r["score_opp"] = c, a
    if r.get("score_shawnee") is not None and r.get("score_opp") is not None:
        disp = f"{r['score_shawnee']}-{r['score_opp']}"
        if "score_display" in r:
            r["score_display"] = disp
        if "score" in r:
            r["score"] = disp
    opp = r.get("opponent") or ""
    if r.get("result") in ("W", "L", "T"):
        for rx in OPP_SPLIT:
            m = rx.match(opp)
            if m:
                r["opponent"] = m.group("opp").strip()
                if not r.get("event_name"):
                    r["event_name"] = m.group("ev").strip()
                info = attach_logo(r["opponent"], logos)
                for k in ("opponent_slug", "opponent_logo", "opponent_logo_local", "logo_source"):
                    if info.get(k) or k == "opponent_slug":
                        r[k] = info.get(k) or re.sub(r"[^a-z0-9]+", "-", r["opponent"].lower()).strip("-")
                break


def recompute_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    out = {"pf": 0, "pa": 0}
    for r in rows:
        if r.get("result") in ("W", "L", "T") and r.get("score_shawnee") is not None:
            out["pf"] += int(r["score_shawnee"])
            out["pa"] += int(r["score_opp"])
    return out


def update_schedule(season: str, events, display, report, logos) -> Dict[str, Any]:
    sched_path = SEASONS / season / "schedule.json"
    res_path = SEASONS / season / "results.json"
    sched = load_json(sched_path)
    results = load_json(res_path)
    rows = sched["schedule"]
    used: set = set()

    def match_dual(r):
        best = None
        for eid, e in events.items():
            if eid in used or e["event_type"] != "D" or not e["opponent"]:
                continue
            dd = day_diff(r["date_iso"], e["date_iso"])
            if dd > 1 or not same_team(r.get("opponent") or "", e["opponent"]):
                continue
            if best is None or dd < best[0]:
                best = (dd, eid)
        return best[1] if best else None

    def match_tourn(r):
        key = tourn_key(r.get("event_name") or r.get("opponent") or "")
        best = None
        for eid, e in events.items():
            if eid in used or e["event_type"] == "D":
                continue
            dd = day_diff(r["date_iso"], e["date_iso"])
            if dd > 7 or not key or tourn_key(e["event_name"]) != key:
                continue
            if best is None or dd < best[0]:
                best = (dd, eid)
        return best[1] if best else None

    for r in rows:
        fix_score_row(r, logos)
    for r in results.get("rows") or []:
        fix_score_row(r, logos)
    for r in results.get("duals") or []:
        if r is not None and not any(r is x for x in results.get("rows") or []):
            fix_score_row(r, logos)

    tr: Dict[str, Any] = {}

    def panel(eid):
        e = events[eid]
        cb = card_bouts(e["bouts"], display)
        cards = shawnee_cards(cb)
        tr[eid] = {
            "event_id": eid, "event_name": e["event_name"] if e["event_name"] != "Dual" else f"vs. {e['opponent']}",
            "date_iso": e["date_iso"], "opponents": sorted(e["opp"].keys()),
            "dual_scores": dual_scores(cb) if e["event_type"] == "D" else {},
            "wrestlers": cards, "shawnee_bout_count": len(cb),
            "status": "final", "completed": True,
        }

    for r in rows:
        if r.get("result") in ("W", "L", "T"):
            eid = match_dual(r)
            if not eid:
                report["unmatched_nj_duals"].append({"season": season, "date": r["date_iso"], "opponent": r.get("opponent")})
                continue
            used.add(eid)
            e = events[eid]
            r["event_id"] = eid
            r["tournament_key"] = eid
            r["filter_opponent"] = e["opponent"]
            r["expandable"] = True
            if e["event_name"] and e["event_name"] != "Dual" and not r.get("event_name"):
                r["event_name"] = e["event_name"]
            panel(eid)
            ds = dual_scores(card_bouts(e["bouts"], display)).get(e["opponent"])
            if ds and r.get("score_shawnee") is not None:
                if ds["shawnee"] != r["score_shawnee"] or ds["result"] != r.get("result"):
                    report["dual_score_checks"].append({
                        "season": season, "date": r["date_iso"], "opponent": r.get("opponent"),
                        "site_score": f"{r['score_shawnee']}-{r['score_opp']} {r.get('result')}",
                        "tw_bout_sum": f"{ds['shawnee']}-{ds['opp']} {ds['result']}",
                    })
        elif r.get("event_kind") in ("T", "I") or r.get("home_away") == "event":
            eid = match_tourn(r)
            if not eid:
                report["unmatched_nj_events"].append({"season": season, "date": r["date_iso"], "event": r.get("event_name") or r.get("opponent")})
                continue
            used.add(eid)
            r["event_id"] = eid
            r["tournament_key"] = eid
            r["expandable"] = True
            r.pop("results_unavailable", None)
            r.pop("result_note", None)
            r["status"] = "final"
            r["completed"] = True
            panel(eid)

    # Varsity TW events with no schedule row: add as event listings (real TW events)
    added = []
    for eid, e in events.items():
        if eid in used:
            continue
        if e["event_type"] == "D":
            report["unmatched_tw_duals"].append({"season": season, "event_id": eid, "date": e["date_iso"], "opponent": e["opponent"]})
            continue
        from datetime import date
        d = date.fromisoformat(e["date_iso"])
        row = {
            "event_id": eid, "date": d.strftime("%B %-d, %Y"), "date_iso": e["date_iso"],
            "home_away": "event", "opponent": e["event_name"], "event_name": e["event_name"],
            "event_kind": "T", "result": None, "score_shawnee": None, "score_opp": None,
            "score_display": None, "status": "final", "completed": True,
            "opponent_slug": re.sub(r"[^a-z0-9]+", "-", e["event_name"].lower()).strip("-"),
            "logo_source": None, "tournament_key": eid, "expandable": True,
        }
        rows.append(row)
        used.add(eid)
        panel(eid)
        added.append(e["event_name"])
    report["events_added"][season] = added
    rows.sort(key=lambda r: r.get("date_iso") or "")  # stable: keeps same-day order
    sched["tournament_results"] = tr
    s = recompute_summary(rows)
    if "pf" in sched:
        sched["pf"], sched["pa"] = s["pf"], s["pa"]
    if isinstance(results.get("summary"), dict):
        s2 = recompute_summary(results.get("rows") or [])
        results["summary"]["pf"], results["summary"]["pa"] = s2["pf"], s2["pa"]
    # attach event ids to results rows by date+opponent
    for rr in (results.get("rows") or []) + (results.get("duals") or []):
        for r in rows:
            if r.get("result") in ("W", "L", "T") and r.get("date_iso") == rr.get("date_iso") and nk(r.get("opponent")) == nk(rr.get("opponent")):
                if r.get("event_id"):
                    rr["event_id"] = r["event_id"]
                    rr["tournament_key"] = r["event_id"]
                if r.get("event_name") and not rr.get("event_name"):
                    rr["event_name"] = r["event_name"]
                break
    sched["generated_at"] = _now()
    results["generated_at"] = _now()
    write_json(sched_path, sched)
    write_json(res_path, results)
    return {"events": len(rows), "duals": sum(1 for r in rows if r.get("result") in ("W", "L", "T")),
            "duals_with_scores": sum(1 for r in rows if r.get("result") in ("W", "L", "T") and r.get("score_shawnee") is not None),
            "panels": len(tr)}


# ---------------------------------------------------------------- bouts doc
def build_bouts_doc(season: str, events, display, cfg) -> Dict[str, Any]:
    out = OrderedDict()
    total = 0
    for eid, e in events.items():
        cb = [enrich_bout_for_history({**b, "score": winner_first_score(b)}) for b in card_bouts(e["bouts"], display)]
        keep = []
        for b in cb:
            keep.append({k: b.get(k) for k in (
                "match_id", "weight", "bout", "round", "win_type", "win_type_abbr", "winner_side",
                "score_w1", "score_w2", "fall_seconds", "w1", "w2", "winner_name", "winner_team",
                "loser_name", "loser_team", "shawnee_side", "result", "shawnee_wrestler",
                "opponent_team", "opponent_wrestler", "dual_points", "score_or_time", "blurb")})
        total += len(keep)
        out[eid] = {
            "event_id": eid,
            "event_name": e["event_name"] if e["event_name"] != "Dual" else f"vs. {e['opponent']}",
            "event_type": "dual" if e["event_type"] == "D" else "tournament",
            "date_iso": e["date_iso"],
            "available": bool(keep), "bout_count": len(keep), "shawnee_bout_count": len(keep),
            "opponents": sorted(e["opp"].keys()),
            "dual_scores": dual_scores(card_bouts(e["bouts"], display)) if e["event_type"] == "D" else {},
            "wrestlers": shawnee_cards(card_bouts(e["bouts"], display)),
            "bouts": keep,
            "blurbs": [{"weight": b["weight"], "blurb": b["blurb"], "result": b["result"],
                        "shawnee_wrestler": b["shawnee_wrestler"], "opponent_team": b["opponent_team"]} for b in keep],
        }
    return {
        "schema_version": 1, "season": season, "title": short_to_label(season), "generated_at": _now(),
        "available": total > 0, "scope": "varsity", "event_count": len(out),
        "events_with_bouts": sum(1 for e in out.values() if e["available"]),
        "blurb_count": total, "events": out,
    }


# ---------------------------------------------------------------- rosters
def player_lookup():
    pi = load_json(ROOT / "data" / "players_index.json", {"wrestlers": []})
    site_wp = load_json(ROOT / "data" / "site_roster_wp.json", {"wrestlers": []})
    home = load_json(ROOT / "data" / "home_roster.json", {"wrestlers": []})
    idx = NameIndex([w["name"] for w in pi["wrestlers"]])
    by = {w["name"]: w for w in pi["wrestlers"]}
    photo_by = {}
    for w in site_wp.get("wrestlers") or []:
        if w.get("photo_url") and w.get("name"):
            photo_by[nk(w["name"])] = w["photo_url"]
    for w in home.get("wrestlers") or []:
        if w.get("photo") and w.get("name"):
            photo_by[nk(w["name"])] = w["photo"]
    for w in pi["wrestlers"]:
        if w.get("photo"):
            photo_by.setdefault(nk(w["name"]), w["photo"])
    def get(name):
        hit = idx.find(name)
        rec = by.get(hit) if hit else None
        photo = photo_by.get(nk(name)) or (photo_by.get(nk(hit)) if hit else None)
        return rec or {}, photo
    return get


def build_rosters(season, roster, summ, stats_doc, display, cfg):
    get = player_lookup()
    stats_by = {r["name"]: r for r in stats_doc["wrestlers"]}
    full, varsity = [], []
    for tw in roster:
        wid = tw["wrestler_id"]
        name = display.get(wid) or tw["tw_name"]
        s = summ.get(wid) or {"wins": 0, "losses": 0, "weights": Counter(), "dual_weights": Counter(), "dual_wins_at": Counter()}
        st = stats_by.get(name)
        rec, photo = get(name)
        page = (st or {}).get("player_page") or rec.get("player_page")
        if st:
            wins, losses = int(st.get("win") or st.get("wins") or 0), int(st.get("loss") or st.get("losses") or 0)
            ws = sort_weights(re.findall(r"\d+", str(st.get("weights") or st.get("weight") or "")))
        else:
            wins, losses = s["wins"], s["losses"]
            ws = sort_weights(s["weights"].keys())
        if not ws and tw.get("roster_weight"):
            ws_display = []
        else:
            ws_display = ws
        grade = tw.get("grade")
        full.append({
            "wrestler_id": wid, "name": name, "grade": grade,
            "roster_weight": tw.get("roster_weight"), "weights_wrestled": ws_display,
            "wins": wins, "losses": losses, "photo": photo, "player_page": page,
            "graduated": grade == "Sr.",
            "search_text": " ".join(x for x in [name.lower(), (grade or "").lower(), " ".join(ws_display or [tw.get("roster_weight") or ""])] if x).strip(),
        })
        vb = sum(s["weights"].values()) if s.get("weights") else 0
        if wins + losses > 0 or vb:
            wc = dict(sorted(s["dual_weights"].items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 999)) if s.get("dual_weights") else {}
            main_wt = (s["dual_weights"].most_common(1)[0][0] if s.get("dual_weights") else None) or (ws[0] if ws else tw.get("roster_weight"))
            varsity.append({
                "wrestler_id": wid, "name": name, "weight": main_wt, "grade": grade,
                "wins": wins, "losses": losses, "varsity_bouts": vb, "weight_counts": wc,
                "source": "dual_bouts", "starter": False,
            })
    # Starters: most varsity dual appearances per NJSIAA weight
    slots, used = [], set()
    vby = {v["wrestler_id"]: v for v in varsity}
    for wt in NJSIAA_WEIGHTS:
        best, best_score = None, (0, 0, 0)
        for wid, s in summ.items():
            if wid in used or wid not in vby:
                continue
            apps = s["dual_weights"].get(wt, 0)
            score = (apps, s["dual_wins_at"].get(wt, 0), vby[wid]["wins"])
            if apps > 0 and score > best_score:
                best, best_score = wid, score
        if not best:
            slots.append({"assigned_weight": wt, "vacant": True})
            continue
        used.add(best)
        v = vby[best]
        v["starter"] = True
        rec, photo = get(v["name"])
        fr = next(f for f in full if f["wrestler_id"] == best)
        slots.append({
            "assigned_weight": wt, "vacant": False, "wrestler_id": best, "name": v["name"],
            "grade": v["grade"], "wins": v["wins"], "losses": v["losses"], "photo": photo,
            "player_page": fr["player_page"], "prestige_points": rec.get("prestige_points") or 0,
            "source": "dual_bouts", "show_career": bool(rec.get("show_career")),
            "career_wins": rec.get("career_wins"), "career_losses": rec.get("career_losses"),
            "seasons_on_record": rec.get("seasons_on_record") or 0,
            "weights_wrestled": fr["weights_wrestled"] or [wt],
        })
    full.sort(key=lambda r: (int((r["weights_wrestled"] or [r["roster_weight"] or "999"])[0]) if str((r["weights_wrestled"] or [r["roster_weight"] or "999"])[0]).isdigit() else 999, r["name"]))
    filled = sum(1 for s in slots if not s.get("vacant"))
    label = short_to_label(season)
    full_doc = {"schema_version": 1, "season": season, "title": label, "count": len(full),
                "graduated_count": sum(1 for r in full if r["graduated"]), "wrestlers": full}
    var_doc = {"schema_version": 1, "season": season, "season_id": cfg.get("season_id"),
               "updated_at": _now(), "derivation": "dual_bouts",
               "derivation_note": "Varsity wrestlers = any varsity bout; weight = most varsity dual appearances.",
               "counts": {"auto": len(varsity), "total": len(varsity), "excluded": 0, "full_roster": len(full)},
               "wrestlers": varsity}
    roster_doc = {"schema_version": 1, "season": season, "title": label, "updated_at": _now(),
                  "weight_classes": list(NJSIAA_WEIGHTS), "derivation": "dual_bouts",
                  "derivation_note": "Most varsity dual appearances per NJSIAA weight.",
                  "counts": {"filled": filled, "vacant": len(NJSIAA_WEIGHTS) - filled,
                             "weight_classes": len(NJSIAA_WEIGHTS), "full_roster": len(full)},
                  "slots": slots}
    return full_doc, var_doc, roster_doc


def main(argv: List[str]) -> int:
    seasons = argv[1:]
    for s in seasons:
        if s in PROTECTED:
            raise SystemExit(f"refusing protected season {s}")
    logos = load_logos_map()
    report: Dict[str, Any] = {"generated_at": _now(), "seasons": {}, "record_mismatch": [], "stats_added": [],
                              "stats_unmatched_to_tw": [], "stats_changes": {}, "unmatched_nj_duals": [],
                              "unmatched_nj_events": [], "unmatched_tw_duals": [], "events_added": {},
                              "dual_score_checks": []}
    index_path = HISTORY / "index.json"
    index = load_json(index_path)
    for season in seasons:
        cfg = load_json(SEASONS / season / "config.json", {}) or {}
        roster, bouts = load_tw(season)
        summ = varsity_summary(bouts)
        stats_doc, display = update_stats(season, roster, summ, report)
        write_json(HISTORY / f"{season}_stats.json", stats_doc)
        sp = SEASONS / season / "stats.json"
        if sp.exists():
            sd = load_json(sp)
            sd.update({k: stats_doc[k] for k in ("wrestlers", "count", "has_breakdown", "generated_at") if k in stats_doc})
            if "breakdown_points_convention" in stats_doc:
                sd["breakdown_points_convention"] = stats_doc["breakdown_points_convention"]
            write_json(sp, sd)
        events = build_events(bouts)
        sch = update_schedule(season, events, display, report, logos)
        bdoc = build_bouts_doc(season, events, display, cfg)
        write_json(HISTORY / f"{season}_bouts.json", bdoc)
        full_doc, var_doc, roster_doc = build_rosters(season, roster, summ, stats_doc, display, cfg)
        write_json(HISTORY / f"{season}_full_roster.json", full_doc)
        write_json(HISTORY / f"{season}_varsity.json", var_doc)
        write_json(HISTORY / f"{season}_roster.json", roster_doc)
        for ent in index["seasons"]:
            if ent["id"] == season:
                ent.update({"roster": True, "stats": True, "bouts": True,
                            "full_roster": True,
                            "full_roster_path": f"data/history/{season}_full_roster.json",
                            "varsity_path": f"data/history/{season}_varsity.json"})
        report["seasons"][season] = {
            "full_roster": full_doc["count"], "graduated_seniors": full_doc["graduated_count"],
            "varsity_wrestlers": len(var_doc["wrestlers"]), "starter_slots_filled": roster_doc["counts"]["filled"],
            "stats_rows": stats_doc["count"], "varsity_bouts": bdoc["blurb_count"],
            "bout_events": bdoc["events_with_bouts"],
            "jv_bouts_excluded": sum(1 for b in bouts if not b["varsity"] and b["counted"]),
            **sch,
        }
    bs = index.get("bouts_summary") or {}
    with_b = [e["id"] for e in index["seasons"] if e.get("bouts")]
    index["bouts_summary"] = {"with_bouts": with_b, "without_bouts": [e["id"] for e in index["seasons"] if not e.get("bouts")]}
    write_json(index_path, index)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    write_json(REPORT_DIR / "archive_seasons_build_report.json", report)
    print(json.dumps(report["seasons"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
