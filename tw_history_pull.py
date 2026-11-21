#!/usr/bin/env python3
"""Pull archived-season Trackwrestling data server-side (non-browser UA).

For each season (needs data/seasons/<id>/config.json or season_config fallback):
  getWrestlers, getTeamSchedule, and getWrestlerMatches (per wrestler, wrestlerIds=...).
Raw JSON goes to /workspace/shawnee/tw_hist_pull/<season>/ (outside the repo:
the raw feeds include private contact fields that must never be published).
Resumable; backs off on HTTP 406 rate limiting.

Usage: python tw_history_pull.py 2021-22 2022-23 2023-24 2024-25
Then:  python archive_seasons_build.py 2021-22 2022-23 2023-24 2024-25
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tw.client import TwClient
from season_config import load_season
from pathlib import Path
OUT = Path('/workspace/shawnee/tw_hist_pull')
def mint(c):
    for i in range(8):
        try: c.mint_session(page_name='WrestlerMatches.jsp'); return
        except Exception as e: print('mint wait', e, flush=True); time.sleep(60)
    raise SystemExit('blocked')
for season in sys.argv[1:]:
    cfg = load_season(season)
    c = TwClient(cfg['season_id'], cfg['team_id'], cfg['gb_id'])
    d = OUT / season; d.mkdir(parents=True, exist_ok=True)
    mp = d/'matches_raw.json'
    matches = json.loads(mp.read_text()) if mp.exists() else {}
    if (d/'done').exists(): continue
    mint(c)
    if not (d/'wrestlers_raw.json').exists():
        wr = c.get_wrestlers(); sched = c.get_team_schedule()
        (d/'wrestlers_raw.json').write_text(json.dumps(wr))
        (d/'schedule_raw.json').write_text(json.dumps(sched))
    wr = json.loads((d/'wrestlers_raw.json').read_text())
    for w in wr:
        wid = str(w[0])
        if wid in matches: continue
        for attempt in range(6):
            try:
                r = c.ajax('getWrestlerMatches', wrestlerIds=wid); break
            except Exception as e:
                print('retry', wid, e, flush=True); time.sleep(60); mint(c)
        else:
            raise SystemExit('blocked')
        matches[wid] = r or []
        mp.write_text(json.dumps(matches))
        time.sleep(1.5)
    (d/'done').write_text('1')
    print(season, 'wrestlers', len(wr), 'matches', sum(len(v) for v in matches.values()), flush=True)
