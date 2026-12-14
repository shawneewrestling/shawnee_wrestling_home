#!/usr/bin/env python3
"""Generate static player pages under players/ + data/players_index.json.

Current wrestlers: roster cards / pages use the current season's weights only.
Graduated wrestlers (no current-season record): player pages list every weight
class wrestled across seasons on record (sheet Weight Class + TW/current season
feeds folded into data/weights_history.json).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from prestige import build_prestige_index

EST = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
PLAYERS_DIR = ROOT / "players"
PLACEHOLDER = "../assets/img/wrestler-silhouette.svg"


def now_est() -> str:
    t = datetime.now(EST)
    s = t.strftime("%Y-%m-%dT%H:%M:%S%z")
    return s[:-2] + ":" + s[-2:]


def slug(name: str, wid: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "wrestler").lower()).strip("-")
    return f"{base}-{wid[-6:]}" if wid else base


def name_key(name: str) -> str:
    s = re.sub(r"[`'\"]", "", (name or "").lower())
    s = re.sub(r"\(.*?\)", " ", s)
    parts = re.findall(r"[a-z]+", s)
    if len(parts) >= 2:
        return parts[0] + parts[-1]
    return "".join(parts)


def sort_weights_asc(weights) -> List[str]:
    """Ascending numeric order for multi-weight seasons (e.g. 120, 126, 132)."""
    if not weights:
        return []
    if isinstance(weights, str):
        parts = [p.strip() for p in re.split(r"[\/,|;\s]+", weights) if p.strip()]
    else:
        parts = [str(x).strip() for x in weights if x is not None and str(x).strip()]
    cleaned = []
    seen = set()
    for p in parts:
        digits = re.sub(r"\D", "", p) or p
        if digits in seen:
            continue
        seen.add(digits)
        cleaned.append(digits)
    return sorted(cleaned, key=lambda w: int(w) if str(w).isdigit() else 999)



def esc(s: Any) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def _weights_line(weights: List[str], label: str) -> str:
    if not weights:
        return ""
    weights = sort_weights_asc(weights)
    joined = " / ".join(esc(w) for w in weights)
    return f'<p class="page-sub weights-line" style="margin-top:.35rem">{esc(label)}: {joined}</p>'


def _season_weights_block(by_season: Dict[str, List[str]]) -> str:
    if not by_season:
        return ""
    rows = []
    for sid in sorted(by_season.keys()):
        wts = sort_weights_asc(by_season[sid] or [])
        if not wts:
            continue
        # sid like 2023-24 → 2023-2024 Season
        m = re.match(r"^(\d{4})-(\d{2})$", sid)
        if m:
            y1 = int(m.group(1))
            title = f"{y1}-{y1 + 1} Season"
        else:
            title = sid
        rows.append(
            f"<li><strong>{esc(title)}</strong> · {' / '.join(esc(w) for w in wts)}</li>"
        )
    if not rows:
        return ""
    return (
        '<h2 class="section-title">Weights wrestled</h2>\n'
        '    <ul class="recog-list">' + "".join(rows) + "</ul>"
    )


def _dash(v: Any) -> str:
    return "—" if v is None else esc(v)


def _season_title(sid: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})$", str(sid or ""))
    if m:
        y1 = int(m.group(1))
        return f"{y1}-{y1 + 1} Season"
    return str(sid or "")


def _season_stats_block(season_rows: List[Dict[str, Any]]) -> str:
    """Season-by-season W-L table for the player page (career breakdown lives here)."""
    rows = [r for r in (season_rows or []) if r]
    if not rows:
        return ""

    def sk(r: Dict[str, Any]) -> int:
        m = re.match(r"^(\d{4})", str(r.get("season") or ""))
        return int(m.group(1)) if m else 0

    rows = sorted(rows, key=sk, reverse=True)
    body: List[str] = []
    for r in rows:
        has_bd = bool(r.get("has_breakdown"))

        def cell(key: str) -> str:
            if key in ("win", "loss"):
                return _dash(r.get(key))
            if r.get(key) is not None:
                return esc(r.get(key))
            if not has_bd:
                return "—"
            return "—"

        tp = r.get("team_points")
        tp_cell = "—" if tp is None else esc(tp)
        # Compact columns: Dec includes SV/TB; FF includes Inj/DQ (matches dual-scoring families)
        def num_or_dash(*keys: str) -> str:
            if not has_bd and all(r.get(k) is None for k in keys):
                return "—"
            if all(r.get(k) is None for k in keys):
                return "—"
            return esc(sum(int(r.get(k) or 0) for k in keys))

        body.append(
            "<tr>"
            f"<td>{esc(_season_title(r.get('season')))}</td>"
            f'<td class="num">{cell("win")}</td>'
            f'<td class="num">{cell("loss")}</td>'
            f'<td class="num">{cell("w_fall")}</td>'
            f'<td class="num">{cell("w_tech")}</td>'
            f'<td class="num">{cell("w_maj")}</td>'
            f'<td class="num">{num_or_dash("w_dec", "w_sv", "w_tb")}</td>'
            f'<td class="num">{num_or_dash("w_ff", "w_inj", "w_dq")}</td>'
            f'<td class="num">{tp_cell}</td>'
            "</tr>"
        )
    return (
        '<h2 class="section-title">Season-by-season</h2>\n'
        '    <div class="table-wrap player-season-wrap">\n'
        '      <table class="player-season-table">\n'
        '        <thead><tr>'
        '<th>Season</th><th class="num">W</th><th class="num">L</th>'
        '<th class="num">Fall</th><th class="num">TF</th><th class="num">Maj</th>'
        '<th class="num">Dec</th><th class="num">FF</th><th class="num">Team Pts</th>'
        '</tr></thead>\n'
        '        <tbody>' + "".join(body) + '</tbody>\n'
        '      </table>\n'
        '    </div>'
    )


def player_html(w: Dict[str, Any], ctx: Dict[str, Any]) -> str:
    wid = str(w.get("wrestler_id") or "")
    name = w.get("name") or "Wrestler"
    is_alumni = bool(w.get("alumni") or w.get("status") == "alumni")
    photo = w.get("photo") or PLACEHOLDER
    if photo.startswith("assets"):
        photo = "../" + photo
    elif photo and not photo.startswith(("../", "http", "/")):
        photo = "../" + photo.lstrip("/")
    grade = w.get("grade") or ("Alumni" if is_alumni else "—")
    roster_wt = w.get("weight") or "—"
    assigned = ctx["assigned"].get(wid) if wid else None
    wins = w.get("wins") or 0
    losses = w.get("losses") or 0
    prest = (ctx["prestige"].get(wid) if wid else None) or {}
    if not prest and name:
        prest = ctx["prestige_by_name"].get(name_key(name)) or {}
    recognitions = prest.get("recognitions") or []
    career = {}
    if wid:
        career = ctx["career"].get(wid) or {}
    if not career:
        career = ctx["career"].get((name or "").strip().lower()) or {}
    if not career:
        career = ctx["career"].get(name_key(name)) or {}

    season_rows = []
    cs = ctx.get("career_stats_by") or {}
    cs_row = cs.get(name_key(name)) or cs.get((name or "").strip().lower()) or {}
    season_rows = cs_row.get("season_rows") or []

    weights_current = sort_weights_asc(w.get("weights_wrestled") or [])
    weights_all = sort_weights_asc(w.get("career_weights") or [])
    by_season = w.get("weights_by_season") or {}

    if recognitions:
        items = []
        for r in recognitions:
            has_award = bool(r.get("award_name") or r.get("award_category") or r.get("placement") or r.get("weight"))
            has_prest = bool(r.get("counts_for_prestige") and r.get("prestige_points"))
            if not has_award and not has_prest:
                continue
            bits = [esc(r.get("season"))]
            if r.get("award_name") or r.get("award_category"):
                bits.append(esc(r.get("award_name") or r.get("award_category")))
            elif r.get("advancement"):
                bits.append(esc(r.get("advancement")))
            if r.get("placement"):
                bits.append(esc(r.get("placement")))
            if r.get("weight"):
                bits.append(esc(r.get("weight")) + " lb")
            label = " · ".join(b for b in bits if b)
            if has_prest:
                label = f'{label} <span class="prest-badge">{esc(r.get("prestige_points"))} pts</span>'
            items.append(f"<li>{label}</li>")
        recog_section = (
            '<h2 class="section-title">Recognitions</h2>\n'
            '    <ul class="recog-list">' + "".join(items) + "</ul>"
        ) if items else ""
    else:
        recog_section = ""

    if prest.get("has_prestige"):
        adv = esc(prest.get("advancement") or "")
        seas = esc(prest.get("season") or "")
        prest_block = (
            '<div class="stat-card prestige">'
            '<div class="label">NJSIAA prestige</div>'
            f'<div class="value">{esc(prest.get("prestige_points"))}</div>'
            f'<div class="sub">{adv} · {seas}</div>'
            "</div>"
        )
    else:
        prest_block = ""

    ps = (ctx.get("preseed") or {}).get(wid) if wid else None
    if ps and not is_alumni:
        def _n(x):
            x = float(x)
            return str(int(x)) if x == int(x) else f"{x:g}"
        prest_block += (
            '<div class="stat-card prestige">'
            f'<div class="label">Pre-seed points {esc(ps.get("form_season"))}</div>'
            f'<div class="value">{_n(ps["total"])}</div>'
            f'<div class="sub">Prestige {_n(ps["prestige"])} + bouts {_n(ps["caliber_top20"])}</div>'
            "</div>"
        )

    career_block = ""
    if career.get("show_career") or (
        is_alumni and career.get("career_wins") is not None and (career.get("seasons_on_record") or 0) > 1
    ):
        cw = career.get("career_wins")
        cl = career.get("career_losses")
        seasons = career.get("seasons_on_record")
        sub = f"{esc(seasons)} seasons" if seasons else "Career"
        career_block = (
            '<div class="stat-card">'
            '<div class="label">Career</div>'
            f'<div class="value">{esc(cw)}-{esc(cl)}</div>'
            f'<div class="sub">{sub}</div>'
            "</div>"
        )

    if is_alumni:
        # No current-season record — career weights across all seasons
        sub_line = f'<p class="page-sub" style="margin-bottom:.75rem">{esc(grade)}</p>'
        season_card = ""
        weights_line = _weights_line(weights_all, "Weights wrestled (all seasons)")
        weights_section = _season_weights_block(by_season)
        back_link = (
            '<p class="page-sub"><a href="../full-roster.html">← Full Roster</a> · '
            '<a href="../awards.html">Awards</a></p>'
        )
    else:
        assigned_disp = assigned or "—"
        sub_line = (
            f'<p class="page-sub" style="margin-bottom:.75rem">'
            f"Grade {esc(grade)} · Assigned {esc(assigned_disp)} · Roster wt {esc(roster_wt)}</p>"
        )
        season_label = ctx.get("season_long") or "Season"
        season_card = (
            '<div class="stat-card">'
            f'<div class="label">{esc(season_label)} Season</div>'
            f'<div class="value">{esc(wins)}-{esc(losses)}</div>'
            '<div class="sub">Current season record</div>'
            "</div>"
        )
        # Current wrestlers: current-season weights only
        weights_line = _weights_line(weights_current, f"{season_label} weights")
        weights_section = ""
        back_link = (
            '<p class="page-sub"><a href="../roster.html">← Varsity Roster</a> · '
            '<a href="../full-roster.html">Full Roster</a></p>'
        )

    season_section = _season_stats_block(season_rows)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(name)} · Shawnee Renegades Wrestling</title>
  <link rel="stylesheet" href="../styles.css?v=e2f7a91" />
  <link rel="stylesheet" href="../roster.css?v=e2f7a91" />
</head>
<body>
  <header class="site-header">
    <div class="inner">
      <div class="brand">
        <div class="brand-mark"><img src="../assets/img/shawnee-s.png?v=e2f7a91" alt="Shawnee" width="56" height="56" /></div>
        <div>
          <h1>Shawnee Renegades</h1>
          <div class="tag">Wrestling · {esc(ctx.get("season_long") or "Season")} Season</div>
        </div>
      </div>
      <nav class="nav">
        <a href="../index.html">Home</a>
        <a href="../roster.html">Roster</a>
        <a href="../full-roster.html">Full Roster</a>
        <a href="../schedule.html">Schedule &amp; Results</a>
        <a href="../standings.html">Standings</a>
        <a href="../stats.html">Stats</a>
        <a href="../career-stats.html">Career Stats</a>
        <a href="../coach-stats.html">Coach Stats</a>
        <a href="../awards.html">Awards</a>
      </nav>
    </div>
  </header>
  <main class="player-page">
    {back_link}
    <div class="player-hero">
      <img class="player-photo" src="{esc(photo)}" alt="{esc(name)}" width="200" height="240"
           onerror="this.src='{PLACEHOLDER}'" />
      <div class="player-hero-text">
        <h1 class="page-title" style="margin-bottom:.25rem">{esc(name)}</h1>
        {sub_line}
        {weights_line}
        <div class="cards player-stats">
          {season_card}
          {career_block}
          {prest_block}
        </div>
      </div>
    </div>

    {weights_section}
    {season_section}
    {recog_section}
  </main>
    <footer class="site-footer">
    Shawnee High School <a class="footer-stealth" href="/seeding-af11147f5304/" rel="nofollow">Wrestling</a> · {esc(ctx.get("season_long") or "Season")} Season
  </footer>
</body>
</html>
"""


def _load_weights_history() -> Dict[str, Any]:
    path = ROOT / "data" / "weights_history.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def _prestige_by_name(awards_doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Fallback prestige lookup for alumni without wrestler_id (flat awards list)."""
    from prestige import best_career_prestige

    out: Dict[str, Dict[str, Any]] = {}
    awards = awards_doc.get("awards") or []
    # Group by name_key then reuse prestige helper per unique name
    names: Dict[str, str] = {}
    for a in awards:
        nm = (a.get("wrestler") or a.get("name") or "").strip()
        if not nm:
            continue
        key = name_key(nm)
        names.setdefault(key, nm)
    for key, nm in names.items():
        best = best_career_prestige(nm, awards, current_season=None)
        out[key] = best
    return out


def build_players(
    wrestling_data: Dict[str, Any],
    awards_doc: Dict[str, Any],
    assignments: Dict[str, Any],
    career: Optional[Dict[str, Any]] = None,
    weights_history: Optional[Dict[str, Any]] = None,
    career_baseline: Optional[Dict[str, Any]] = None,
    career_stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    roster = wrestling_data.get("roster") or []
    meta = wrestling_data.get("metadata") or {}
    season = meta.get("season") or "2026-2027"
    season_long = season if len(str(season)) > 7 else (
        f"{str(season)[:4]}-20{str(season)[5:]}" if len(str(season)) == 7 else str(season)
    )
    season_short = meta.get("season_short") or (
        f"{str(season_long)[:4]}-{str(season_long)[-2:]}" if len(str(season_long)) >= 7 else str(season)
    )
    prestige_doc = build_prestige_index(roster, awards_doc, season)
    prest = prestige_doc.get("wrestlers") or {}
    prest_by_name = _prestige_by_name(awards_doc)

    assigned = {}
    for slot in assignments.get("slots") or []:
        if slot.get("wrestler_id") and not slot.get("vacant"):
            assigned[str(slot["wrestler_id"])] = str(slot["assigned_weight"])

    career_doc = career or {}
    career_by: Dict[str, Any] = {}
    for row in career_doc.get("wrestlers") or []:
        entry = {
            "show_career": bool(row.get("show_career")),
            "career_wins": row.get("career_wins"),
            "career_losses": row.get("career_losses"),
            "seasons_on_record": row.get("seasons_on_record") or 0,
        }
        wid = str(row.get("wrestler_id") or "")
        if wid:
            career_by[wid] = entry
        if row.get("name"):
            career_by[str(row["name"]).strip().lower()] = entry
            career_by[name_key(row["name"])] = entry

    # Baseline career for alumni (prior through 2024-25)
    # Shape: {name, seasons, win, loss, w_fall}
    baseline = career_baseline or {}
    for row in baseline.get("wrestlers") or []:
        key = name_key(row.get("name") or "")
        if not key:
            continue
        if key in career_by:
            continue
        seasons = int(row.get("seasons") or row.get("seasons_on_record") or 0)
        wins = row.get("win")
        if wins is None:
            wins = row.get("wins")
        if wins is None:
            wins = row.get("career_wins")
        losses = row.get("loss")
        if losses is None:
            losses = row.get("losses")
        if losses is None:
            losses = row.get("career_losses")
        entry = {
            "show_career": seasons > 1,
            "career_wins": wins,
            "career_losses": losses,
            "seasons_on_record": seasons,
        }
        career_by[key] = entry
        if row.get("name"):
            career_by[str(row["name"]).strip().lower()] = entry

    wh = weights_history or {}
    career_wh = wh.get("career_by_key") or {}
    # also index by name_key of nested name
    wh_by_key: Dict[str, Any] = {}
    for k, v in career_wh.items():
        wh_by_key[k] = v
        if v.get("name"):
            wh_by_key[name_key(v["name"])] = v

    if PLAYERS_DIR.exists():
        for p in PLAYERS_DIR.glob("*.html"):
            p.unlink()
    else:
        PLAYERS_DIR.mkdir(parents=True, exist_ok=True)

    index: List[Dict[str, Any]] = []
    career_stats_by: Dict[str, Any] = {}
    for row in (career_stats or {}).get("wrestlers") or []:
        if not row.get("name"):
            continue
        career_stats_by[name_key(row["name"])] = row
        career_stats_by[str(row["name"]).strip().lower()] = row
        if row.get("name_key"):
            career_stats_by[row["name_key"]] = row

    preseed = {}
    _pp = ROOT / "data" / "preseed_2026_27.json"
    if _pp.exists():
        _pd = json.loads(_pp.read_text())
        for _w in _pd.get("wrestlers", []):
            if _w.get("wrestler_id"):
                preseed[str(_w["wrestler_id"])] = {**_w, "form_season": _pd.get("form_season")}
    ctx = {
        "preseed": preseed,
        "assigned": assigned,
        "prestige": prest,
        "prestige_by_name": prest_by_name,
        "career": career_by,
        "season_long": season_long,
        "season_short": season_short,
        "career_stats_by": career_stats_by,
    }

    current_keys = set()
    for w in roster:
        wid = str(w.get("wrestler_id") or "")
        if not wid:
            continue
        key = name_key(w.get("name") or "")
        current_keys.add(key)
        # Current-season weights only (from wrestling_data.weights_wrestled)
        weights = sort_weights_asc(w.get("weights_wrestled") or ([w["weight"]] if w.get("weight") else []))
        w_page = dict(w)
        w_page["weights_wrestled"] = weights
        w_page["alumni"] = False
        s = slug(w.get("name") or "", wid)
        (PLAYERS_DIR / f"{s}.html").write_text(player_html(w_page, ctx))
        p = prest.get(wid) or {}
        c = career_by.get(wid) or career_by.get(str(w.get("name") or "").strip().lower()) or career_by.get(key) or {}
        index.append(
            {
                "wrestler_id": wid,
                "name": w.get("name"),
                "grade": w.get("grade"),
                "roster_weight": w.get("weight"),
                "assigned_weight": assigned.get(wid),
                "weights_wrestled": weights,
                "wins": w.get("wins") or 0,
                "losses": w.get("losses") or 0,
                "photo": w.get("photo"),
                "player_page": f"players/{s}.html",
                "prestige_points": p.get("prestige_points") or 0,
                "has_prestige": bool(p.get("has_prestige")),
                "show_career": bool(c.get("show_career")),
                "career_wins": c.get("career_wins"),
                "career_losses": c.get("career_losses"),
                "seasons_on_record": c.get("seasons_on_record") or 0,
                "status": "current",
                "search_text": " ".join(
                    filter(
                        None,
                        [
                            w.get("name"),
                            w.get("first_name"),
                            w.get("last_name"),
                            str(w.get("grade") or ""),
                            str(w.get("weight") or ""),
                            assigned.get(wid) or "",
                            " ".join(weights),
                        ],
                    )
                ).lower(),
            }
        )

    alumni_count = 0

    # Recent graduates from the concluded season (kickoff hygiene)
    recent_path = ROOT / "data" / "recent_graduates.json"
    if recent_path.exists():
        recent_doc = json.loads(recent_path.read_text())
        for row in recent_doc.get("wrestlers") or []:
            name = (row.get("name") or "").strip()
            key = name_key(name)
            if not key or key in current_keys:
                continue
            # Skip if already added via baseline
            if any(name_key(x.get("name") or "") == key for x in index if x.get("status") == "alumni"):
                continue
            wh_row = wh_by_key.get(key) or {}
            all_wts = sort_weights_asc(row.get("career_weights") or wh_row.get("all_weights") or [])
            by_season = {
                sid: sort_weights_asc(wts)
                for sid, wts in dict(row.get("weights_by_season") or wh_row.get("by_season") or {}).items()
            }
            wid = str(row.get("wrestler_id") or "")
            if not wid:
                alum_id = "alum" + hashlib.sha1(key.encode()).hexdigest()[:8]
            else:
                alum_id = wid
            s = slug(name, alum_id)
            c = career_by.get(key) or career_by.get(name.lower()) or {
                "show_career": row.get("show_career"),
                "career_wins": row.get("career_wins"),
                "career_losses": row.get("career_losses"),
                "seasons_on_record": row.get("seasons_on_record") or 0,
            }
            seasons = int(c.get("seasons_on_record") or row.get("seasons_on_record") or 0)
            if seasons > 1:
                c = dict(c)
                c["show_career"] = True
            photo = row.get("photo")
            w_page = {
                "wrestler_id": alum_id,
                "name": name,
                "grade": "Alumni",
                "weight": row.get("weight"),
                "wins": 0,
                "losses": 0,
                "photo": photo,
                "alumni": True,
                "status": "alumni",
                "career_weights": all_wts,
                "weights_by_season": by_season,
            }
            (PLAYERS_DIR / f"{s}.html").write_text(player_html(w_page, ctx))
            p = prest_by_name.get(key) or {}
            index.append(
                {
                    "wrestler_id": alum_id,
                    "name": name,
                    "grade": "Alumni",
                    "roster_weight": None,
                    "assigned_weight": None,
                    "weights_wrestled": [],
                    "career_weights": all_wts,
                    "weights_by_season": by_season,
                    "wins": 0,
                    "losses": 0,
                    "photo": photo,
                    "player_page": f"players/{s}.html",
                    "prestige_points": p.get("prestige_points") or 0,
                    "has_prestige": bool(p.get("has_prestige")),
                    "show_career": bool(c.get("show_career")) or seasons > 1,
                    "career_wins": c.get("career_wins"),
                    "career_losses": c.get("career_losses"),
                    "seasons_on_record": seasons,
                    "status": "alumni",
                    "graduated_after": row.get("graduated_after"),
                    "search_text": " ".join(
                        filter(None, [name, "alumni", " ".join(all_wts)])
                    ).lower(),
                }
            )
            alumni_count += 1
            current_keys.add(key)

    # Graduated wrestlers: baseline names with no current-season roster record
    for row in baseline.get("wrestlers") or []:
        name = (row.get("name") or "").strip()
        key = name_key(name)
        if not key or key in current_keys:
            continue
        wh_row = wh_by_key.get(key) or {}
        all_wts = sort_weights_asc(wh_row.get("all_weights") or [])
        by_season = {
            sid: sort_weights_asc(wts)
            for sid, wts in dict(wh_row.get("by_season") or {}).items()
        }
        # Synthetic id for slug stability (deterministic; do not use hash())
        alum_id = "alum" + hashlib.sha1(key.encode()).hexdigest()[:8]
        s = slug(name, alum_id)
        c = career_by.get(key) or career_by.get(name.lower()) or {}
        seasons = int(c.get("seasons_on_record") or row.get("seasons") or row.get("seasons_on_record") or 0)
        # Prefer showing career when multi-season; always show W-L if we have it
        if seasons > 1:
            c = dict(c)
            c["show_career"] = True
        w_page = {
            "wrestler_id": alum_id,
            "name": name,
            "grade": "Alumni",
            "weight": None,
            "wins": 0,
            "losses": 0,
            "photo": None,
            "alumni": True,
            "status": "alumni",
            "career_weights": all_wts,
            "weights_by_season": by_season,
        }
        (PLAYERS_DIR / f"{s}.html").write_text(player_html(w_page, ctx))
        p = prest_by_name.get(key) or {}
        index.append(
            {
                "wrestler_id": alum_id,
                "name": name,
                "grade": "Alumni",
                "roster_weight": None,
                "assigned_weight": None,
                "weights_wrestled": [],
                "career_weights": all_wts,
                "weights_by_season": by_season,
                "wins": 0,
                "losses": 0,
                "photo": None,
                "player_page": f"players/{s}.html",
                "prestige_points": p.get("prestige_points") or 0,
                "has_prestige": bool(p.get("has_prestige")),
                "show_career": bool(c.get("show_career")) or seasons > 1,
                "career_wins": c.get("career_wins"),
                "career_losses": c.get("career_losses"),
                "seasons_on_record": seasons,
                "status": "alumni",
                "search_text": " ".join(
                    filter(None, [name, "alumni", " ".join(all_wts)])
                ).lower(),
            }
        )
        alumni_count += 1

    # Also emit alumni pages for career_stats / weights_history names not yet covered
    # (1-season alumni often absent from career_baseline.json)
    existing_keys = set(current_keys)
    for w in index:
        existing_keys.add(name_key(w.get("name") or ""))

    extra_names: Dict[str, str] = {}
    for key, row in career_stats_by.items():
        # career_stats_by has both name_key and lower-name entries; prefer rows with season_rows
        if not isinstance(row, dict) or not row.get("name"):
            continue
        nk = name_key(row["name"])
        if not nk or nk in existing_keys:
            continue
        if re.fullmatch(r"f+", nk or ""):
            continue
        if row.get("season_rows") or (row.get("win") or 0) or (row.get("loss") or 0):
            extra_names[nk] = row["name"]
    for key, v in wh_by_key.items():
        nm = (v.get("name") if isinstance(v, dict) else None) or ""
        nk = name_key(nm)
        if nk and nk not in existing_keys:
            extra_names.setdefault(nk, nm)

    for nk, name in sorted(extra_names.items(), key=lambda x: x[1].lower()):
        if nk in existing_keys:
            continue
        wh_row = wh_by_key.get(nk) or {}
        all_wts = sort_weights_asc(wh_row.get("all_weights") or [])
        by_season = {
            sid: sort_weights_asc(wts)
            for sid, wts in dict(wh_row.get("by_season") or {}).items()
        }
        cs_row = career_stats_by.get(nk) or {}
        c = career_by.get(nk) or career_by.get(name.lower()) or {}
        seasons = int(
            c.get("seasons_on_record")
            or cs_row.get("seasons_count")
            or len(cs_row.get("seasons") or [])
            or len(by_season)
            or 0
        )
        if seasons > 1:
            c = dict(c)
            c["show_career"] = True
        if c.get("career_wins") is None and cs_row.get("win") is not None:
            c = dict(c)
            c["career_wins"] = cs_row.get("win")
            c["career_losses"] = cs_row.get("loss")
            c["seasons_on_record"] = seasons
            if seasons > 1:
                c["show_career"] = True
        alum_id = "alum" + hashlib.sha1(nk.encode()).hexdigest()[:8]
        s = slug(name, alum_id)
        w_page = {
            "wrestler_id": alum_id,
            "name": name,
            "grade": "Alumni",
            "weight": None,
            "wins": 0,
            "losses": 0,
            "photo": None,
            "alumni": True,
            "status": "alumni",
            "career_weights": all_wts,
            "weights_by_season": by_season,
        }
        (PLAYERS_DIR / f"{s}.html").write_text(player_html(w_page, ctx))
        p = prest_by_name.get(nk) or {}
        index.append(
            {
                "wrestler_id": alum_id,
                "name": name,
                "grade": "Alumni",
                "roster_weight": None,
                "assigned_weight": None,
                "weights_wrestled": [],
                "career_weights": all_wts,
                "weights_by_season": by_season,
                "wins": 0,
                "losses": 0,
                "photo": None,
                "player_page": f"players/{s}.html",
                "prestige_points": p.get("prestige_points") or 0,
                "has_prestige": bool(p.get("has_prestige")),
                "show_career": bool(c.get("show_career")) or seasons > 1,
                "career_wins": c.get("career_wins"),
                "career_losses": c.get("career_losses"),
                "seasons_on_record": seasons,
                "status": "alumni",
                "search_text": " ".join(
                    filter(None, [name, "alumni", " ".join(all_wts)])
                ).lower(),
            }
        )
        alumni_count += 1
        existing_keys.add(nk)

    index_doc = {
        "schema_version": 2,
        "season": season,
        "updated_at": now_est(),
        "count": len(index),
        "current_count": len(index) - alumni_count,
        "alumni_count": alumni_count,
        "wrestlers": index,
    }
    (ROOT / "data" / "players_index.json").write_text(json.dumps(index_doc, indent=2) + "\n")
    (ROOT / "data" / "prestige.json").write_text(json.dumps(prestige_doc, indent=2) + "\n")
    return index_doc


def main():
    wd = json.loads((ROOT / "data" / "wrestling_data.json").read_text())
    awards = json.loads((ROOT / "data" / "awards.json").read_text())
    assignments_path = ROOT / "data" / "varsity_assignments.json"
    if not assignments_path.exists():
        from varsity_assignments import build_varsity_assignments, load_json

        appearances = load_json(ROOT / "data" / "dual_appearances.json", {"bouts": []})
        overrides = load_json(ROOT / "data" / "varsity_overrides.json", {})
        jot = load_json(ROOT / "data" / "varsity_jotform_overrides.json", {})
        assignments = build_varsity_assignments(wd, appearances, overrides, awards, jot or None)
        assignments_path.write_text(json.dumps(assignments, indent=2) + "\n")
    else:
        assignments = json.loads(assignments_path.read_text())
    career = {}
    for cp in (ROOT / "data" / "career_records.json", ROOT / "data" / "career.json"):
        if cp.exists():
            career = json.loads(cp.read_text())
            break
    baseline = {}
    bp = ROOT / "data" / "career_baseline.json"
    if bp.exists():
        baseline = json.loads(bp.read_text())
    weights_history = _load_weights_history()
    career_stats = {}
    csp = ROOT / "data" / "career_stats.json"
    if csp.exists():
        career_stats = json.loads(csp.read_text())
    doc = build_players(wd, awards, assignments, career, weights_history, baseline, career_stats)
    print(
        f"Wrote {doc['count']} player pages "
        f"({doc.get('current_count')} current, {doc.get('alumni_count')} alumni) → {PLAYERS_DIR}"
    )


if __name__ == "__main__":
    main()
