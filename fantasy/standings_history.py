#!/usr/bin/env python3
"""Standings after every played week, rebuilt from the league schedule.

Reads mMatchup + mTeam through `bin/espn raw`, replays each decided week, and
ranks the table the way ESPN does: win percentage, then points for. A team on
its idle week keeps its record and its points (the idle week's score never
counts). `--html PATH` also writes an interactive bump chart.

Playoff weeks do not change the standings. Seeds come from the last regular
week, and each playoff week then moves teams inside their own bracket (see
`play_round`). The chart draws the two brackets as separate panels.

INVARIANTS
- Read-only: it only calls `espn raw`, and `ff standings` for `--check`.
- The last regular week's order must match `ff standings`; `--check` exits 1 if not.
- A playoff game never changes a record or points for, and no team crosses
  between the championship bracket and the consolation ladder.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MY_TEAM_ID = 12


def load_league() -> dict:
    """`bin/espn` and not `bin/ff`: when ESPN refuses the login, it takes the new
    one from Chrome and tries again, so the chart needs no other job for that.
    The pending banner is about our own roster, which the table does not use."""
    p = subprocess.run([sys.executable, str(HERE / "bin" / "espn"), "raw", "--views", "mMatchup,mTeam,mSettings",
                        "--json", "--no-pending"], capture_output=True, text=True, check=False, timeout=300)
    if p.returncode:
        sys.exit(p.stderr.strip()[-300:] or f"espn raw: exit {p.returncode}")
    return json.loads(p.stdout)


def play_round(slots: list[int], games: list[tuple[int, int]], n_title: int, final: bool) -> list[int]:
    """Team ids by place after one playoff week. `games` holds (winner, loser).

    The winner takes the better place of the pair, which keeps the finalists in
    places 1 and 2. ESPN's consolation ladder then moves each winner up a rung
    past the loser of the game above, so rungs 1-2, 3-4, 5-6 meet next week;
    after the last week there is no next pairing, so that step does not apply.
    """
    slots = list(slots)
    for won, lost in games:
        i, j = slots.index(won), slots.index(lost)
        if i > j:
            slots[i], slots[j] = lost, won
    if not final:
        for k in range(n_title + 1, len(slots) - 1, 2):
            slots[k], slots[k + 1] = slots[k + 1], slots[k]
    return slots


def title_status(place: int, n_title: int, rounds_left: int) -> str:
    if place > n_title:
        return ""
    if rounds_left == 0:
        return {1: "champion", 2: "runner-up"}.get(place, "")
    if place > 2 ** rounds_left:
        return "out"
    return {1: "in the final", 2: "in the semifinals"}.get(rounds_left, "alive")


def history(league: dict) -> dict:
    teams = {t["id"]: t["name"].strip() for t in league["teams"]}
    rec = {tid: {"w": 0, "l": 0, "t": 0, "pf": 0.0} for tid in teams}
    sched = league["settings"]["scheduleSettings"]
    reg_weeks, n_title = sched["matchupPeriodCount"], sched["playoffTeamCount"]
    last_week = reg_weeks + math.ceil(math.log2(n_title))
    weeks = []
    order: list[int] = []
    by_week: dict[int, list] = {}
    for g in league["schedule"]:
        by_week.setdefault(g["matchupPeriodId"], []).append(g)
    for wk in sorted(by_week):
        games = [g for g in by_week[wk] if "away" in g]
        if not games or any(g["winner"] == "UNDECIDED" for g in games):
            break
        idle = [g["home"]["teamId"] for g in by_week[wk] if "away" not in g]
        playoff = wk > reg_weeks
        results = {}
        for g in games:
            h, a = g["home"], g["away"]
            for side, other, won in ((h, a, "HOME"), (a, h, "AWAY")):
                res = "T" if g["winner"] == "TIE" else ("W" if g["winner"] == won else "L")
                if not playoff:
                    r = rec[side["teamId"]]
                    r["pf"] += side["totalPoints"]
                    r[{"W": "w", "L": "l", "T": "t"}[res]] += 1
                results[side["teamId"]] = {
                    "result": res, "pts": side["totalPoints"],
                    "opp": teams[other["teamId"]], "opp_pts": other["totalPoints"],
                }

        def pct(r: dict) -> float:
            n = r["w"] + r["l"] + r["t"]
            return (r["w"] + 0.5 * r["t"]) / n if n else 0.5

        if playoff:
            sides = [(g["home"]["teamId"], g["away"]["teamId"], g["winner"]) for g in games]
            order = play_round(order, [(h, a) if w == "HOME" else (a, h) for h, a, w in sides if w != "TIE"],
                               n_title, final=wk >= last_week)
        else:
            order = sorted(teams, key=lambda t: (-pct(rec[t]), -rec[t]["pf"]))
        weeks.append({
            "week": wk,
            "playoff": playoff,
            "idle": [teams[t] for t in idle],
            "table": [
                {"rank": i + 1, "team": teams[t], "id": t,
                 "record": f'{rec[t]["w"]}-{rec[t]["l"]}' + (f'-{rec[t]["t"]}' if rec[t]["t"] else ""),
                 "pf": round(rec[t]["pf"], 1), "idle": t in idle, "game": results.get(t),
                 "status": title_status(i + 1, n_title, last_week - wk) if playoff else ""}
                for i, t in enumerate(order)
            ],
        })
    return {"league": league.get("settings", {}).get("name", ""), "me": teams[MY_TEAM_ID],
            "playoffs": {"teams": n_title, "reg_weeks": reg_weeks, "last_week": last_week}, "weeks": weeks}


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Standings by week</title>
<style>
.viz-root{color-scheme:light;--surface-1:#fcfcfb;--text-primary:#0b0b0b;--text-secondary:#52514e;
 --text-muted:#8a8984;--grid:#e6e5e1;--other:#c9c8c2;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;--s5:#e87ba4;--s6:#008300;--s7:#6250d6;--s8:#e34948;--cut:#52514e}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
 --surface-1:#1a1a19;--text-primary:#f0efec;--text-secondary:#c3c2b7;--text-muted:#8f8e86;--grid:#2e2e2c;
 --other:#4a4a46;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#008300;--s7:#9085e9;--s8:#e66767;--cut:#c3c2b7}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#1a1a19;--text-primary:#f0efec;
 --text-secondary:#c3c2b7;--text-muted:#8f8e86;--grid:#2e2e2c;--other:#4a4a46;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#008300;--s7:#9085e9;--s8:#e66767;--cut:#c3c2b7}
html,body{margin:0;background:var(--surface-1)}
.viz-root{background:var(--surface-1);color:var(--text-primary);font:14px/1.4 -apple-system,"SF Pro Text",Inter,system-ui,sans-serif;
 padding:28px 32px 24px;width:1040px;box-sizing:border-box}
h1{font-size:20px;font-weight:600;margin:0 0 4px}
.sub{color:var(--text-secondary);margin:0 0 18px}
.legend{display:flex;gap:8px 18px;color:var(--text-secondary);font-size:13px;margin-bottom:6px;flex-wrap:wrap}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:18px;height:3px;border-radius:2px}
svg text{font-family:inherit}
.line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round;transition:opacity .12s}
.dot{stroke-width:2}
.team.dim{opacity:.18}
.lbl{font-size:12.5px;fill:var(--text-secondary)}
.lbl.hi{fill:var(--text-primary);font-weight:600}
.axis{font-size:12px;fill:var(--text-muted)}
.panel{fill:var(--text-primary);fill-opacity:.045;stroke:var(--text-muted);stroke-width:1}
.panel.title{fill-opacity:.075;stroke:var(--text-primary);stroke-width:1.5}
.head{font-size:13px;font-weight:600;fill:var(--text-primary)}
.head.minor{fill:var(--text-secondary)}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);color:var(--text-primary);border:1px solid var(--grid);
 border-radius:8px;padding:8px 10px;font-size:12.5px;box-shadow:0 4px 14px rgba(0,0,0,.12);display:none;white-space:nowrap}
.tip b{font-weight:600}.tip .m{color:var(--text-secondary)}
details{margin-top:14px;color:var(--text-secondary);font-size:12.5px}
table{border-collapse:collapse;margin-top:8px}td,th{padding:2px 10px;text-align:left;border-bottom:1px solid var(--grid)}
@media (prefers-reduced-motion:reduce){.line{transition:none}}
</style></head>
<body><div class="viz-root">
<h1>__TITLE__</h1>
<p class="sub">__SUB__</p>
<div class="legend">__LEGEND__</div>
<svg id="c" width="976" height="536" role="img" aria-label="Bump chart of league standings by week"></svg>
<div class="tip" id="tip"></div>
<details><summary>Table view</summary><div id="tbl"></div></details>
</div>
<script>
const D = __DATA__;
const HI = __HI__;
// Playoff mode (PO) adds the two bracket panels, and a gap between the last title place and the ladder.
const NT=D.playoffs.teams, RW=D.playoffs.reg_weeks, PO=D.weeks.some(w=>w.playoff);
const W=PO?1096:976,H=PO?620:536,T=PO?52:26,B=PO?78:50,EX=PO?34:0,GAP=14;
if(PO){document.getElementById('c').setAttribute('width',W);document.getElementById('c').setAttribute('height',H);
 document.querySelector('.viz-root').style.width=(W+64)+'px'}
const weeks=D.weeks.map(w=>w.week), n=D.weeks[0].table.length;
const CUTS=[[2.5,'Bye line (top 2)'],[6.5,'Playoff line (top 6)']];
// Margins fit the longest label on each side, so the plot takes every pixel the labels do not need.
const textW=(s,cls)=>{const t=document.createElementNS('http://www.w3.org/2000/svg','text');t.setAttribute('class',cls);
 t.textContent=s;document.getElementById('c').appendChild(t);const w=t.getComputedTextLength();t.remove();return w};
const first=D.weeks[0].table, last=D.weeks[D.weeks.length-1].table;
const endLbl=r=>`${r.rank}  ${r.team}  ${r.record}`+(r.status?`, ${r.status}`:'');
const L=Math.ceil(Math.max(...first.map(r=>textW(`${r.rank}  ${r.team}`,'lbl hi'))))+GAP+4;
const R=Math.ceil(Math.max(...last.map(r=>textW(endLbl(r),'lbl hi')),
 ...CUTS.map(([,t])=>textW(t,'axis'))))+GAP+(PO?14:4);
const x=i=>L+(weeks.length===1?0:i*(W-L-R)/(weeks.length-1));
const y=r=>T+(r-1)*(H-T-B-EX)/(n-1)+(r>NT+.5?EX:r>NT?EX/2:0);
const svg=document.getElementById('c'), NS='http://www.w3.org/2000/svg';
const el=(t,a,p=svg)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);p.appendChild(e);return e};
// bracket panels: from between the last regular week and the first playoff week to the right edge
const px=PO?(x(RW-1)+x(RW))/2:W-R+8;
if(PO){
 const panel=(a,b,cls,head,hc)=>{el('rect',{x:px,y:y(a)-38,width:W-px-1,height:y(b)-y(a)+56,rx:6,class:'panel '+cls});
  el('text',{x:W-14,y:y(a)-19,'text-anchor':'end',class:'head '+hc}).textContent=head};
 panel(1,NT,'title','Championship bracket','');
 panel(NT+1,n,'','Consolation ladder','minor');
 el('text',{x:L-8,y:y(1)-19,class:'head minor'}).textContent='Regular season';
}
// grid + cutlines
weeks.forEach((w,i)=>{el('line',{x1:x(i),x2:x(i),y1:T-10,y2:w>RW?y(NT)+14:H-B+8,stroke:'var(--grid)'});
 if(w>RW)el('line',{x1:x(i),x2:x(i),y1:y(NT+1)-10,y2:H-B+8,stroke:'var(--grid)'});
 el('text',{x:x(i),y:H-B+(PO?35:24),'text-anchor':'middle',class:'axis'}).textContent=w;
 if(w>RW)el('text',{x:x(i),y:H-B+50,'text-anchor':'middle',class:'axis'}).textContent=['Final','SF','QF'][D.playoffs.last_week-w]||''});
el('text',{x:(L+W-R)/2,y:H-4,'text-anchor':'middle',class:'axis'}).textContent='Week';
CUTS.forEach(([r,t])=>{
 el('line',{x1:L-8,x2:PO?px-6:px,y1:y(r),y2:y(r),stroke:'var(--cut)','stroke-dasharray':'3 4','stroke-width':1,opacity:.55});
 el('text',PO?{x:L-GAP,y:y(r)+4,'text-anchor':'end',class:'axis'}:{x:W-R+GAP,y:y(r)+4,class:'axis'}).textContent=t});
// series
const teams=D.weeks[0].table.map(r=>r.team);
const pos={};D.weeks.forEach((w,i)=>w.table.forEach(r=>{(pos[r.team]??=[])[i]=r}));
const color=t=>(HI[t]&&HI[t].c)||'var(--other)';
const me=t=>!!(HI[t]&&HI[t].me);
const order=[...teams].sort((a,b)=>(me(a)?1:0)-(me(b)?1:0)); // highlighted drawn last
const groups={};
order.forEach(t=>{
 const g=el('g',{class:'team','data-team':t}); groups[t]=g;
 const pts=pos[t].map((r,i)=>[x(i),y(r.rank)]);
 let d='M'+pts[0];for(let i=1;i<pts.length;i++){const mx=(pts[i-1][0]+pts[i][0])/2;d+=`C${mx},${pts[i-1][1]} ${mx},${pts[i][1]} ${pts[i][0]},${pts[i][1]}`}
 el('path',{d,class:'line',stroke:color(t),'stroke-width':me(t)?3.5:2,'stroke-dasharray':(HI[t]&&HI[t].dash)||'none'},g);
 pos[t].forEach((r,i)=>el('circle',{cx:x(i),cy:y(r.rank),r:me(t)?6:4.5,class:'dot',
   fill:r.idle?'var(--surface-1)':color(t),stroke:r.idle?color(t):'var(--surface-1)','stroke-width':2},g));
 const f=pos[t][0], z=pos[t][pos[t].length-1];
 el('text',{x:L-GAP,y:y(f.rank)+4,'text-anchor':'end',class:'lbl'+(me(t)?' hi':'')},g).textContent=`${f.rank}  ${t}`;
 el('text',{x:x(weeks.length-1)+GAP,y:y(z.rank)+4,class:'lbl'+(me(t)?' hi':'')},g).textContent=endLbl(z);
 // fat hit target
 el('path',{d,fill:'none',stroke:'transparent','stroke-width':16,style:'cursor:pointer'},g);
});
const tip=document.getElementById('tip');
svg.addEventListener('mousemove',ev=>{
 const g=ev.target.closest('.team'); if(!g){tip.style.display='none';Object.values(groups).forEach(e=>e.classList.remove('dim'));return}
 const t=g.dataset.team; Object.entries(groups).forEach(([k,e])=>e.classList.toggle('dim',k!==t));
 const b=svg.getBoundingClientRect(); let i=Math.round((ev.clientX-b.left-L)/((W-L-R)/(weeks.length-1)));
 i=Math.max(0,Math.min(weeks.length-1,i)); const r=pos[t][i], gm=r.game;
 tip.innerHTML=`<b>${t}</b> <span class="m">after week ${weeks[i]}</span><br>#${r.rank} &middot; ${r.record} &middot; ${r.pf} PF<br>`+
  (gm?`<span class="m">${gm.result} ${gm.pts.toFixed(1)} to ${gm.opp_pts.toFixed(1)} vs ${gm.opp}</span>`:`<span class="m">${weeks[i]>RW&&r.rank<=NT?'Bye':'Idle week'}</span>`);
 tip.style.display='block';tip.style.left=(ev.clientX+14)+'px';tip.style.top=(ev.clientY+14)+'px';
});
svg.addEventListener('mouseleave',()=>{tip.style.display='none';Object.values(groups).forEach(e=>e.classList.remove('dim'))});
// table view
let h='<table><tr><th>Team</th>'+weeks.map(w=>`<th>Wk ${w}</th>`).join('')+'</tr>';
teams.forEach(t=>h+=`<tr><td>${t}</td>`+pos[t].map(r=>`<td>${r.rank} (${r.record}${r.idle?', idle':''})</td>`).join('')+'</tr>');
document.getElementById('tbl').innerHTML=h+'</table>';
</script></body></html>
"""


def write_html(hist: dict, path: Path, highlight: list[str]) -> None:
    """Color every team: ours first, eight palette hues solid, then again dashed.

    Hues follow the team (ESPN team id order), never the rank, so a team keeps
    its color from week to week and chart to chart; ours always gets slot 1. `highlight` empty means all.
    """
    teams = sorted({r["id"]: r["team"] for r in hist["weeks"][0]["table"]}.items(),
                   key=lambda kv: (kv[1] != hist["me"], kv[0]))  # ours takes slot 1, solid
    styles = [(f"var(--s{k})", "") for k in range(1, 9)] + [(f"var(--s{k})", "7 4") for k in range(1, 9)]
    hi = {}
    for (_, name), (c, dash) in zip(teams, styles, strict=False):
        if highlight and name not in highlight:
            continue
        hi[name] = {"c": c, "dash": dash, "me": name == hist["me"]}
    legend = "".join(
        f'<span><svg width="22" height="6"><line x1="1" y1="3" x2="21" y2="3" stroke="{v["c"]}" stroke-width="3"'
        f' stroke-linecap="round" stroke-dasharray="{v["dash"] or "none"}"/></svg>{t}</span>'
        for t, v in hi.items())
    if highlight:
        legend += '<span><i style="background:var(--other)"></i>Other teams (hover to trace)</span>'
    title = f'{hist["league"]}: standings by week' if hist["league"] else "Standings by week"
    sub = ("Standings position after each week. Order is win percentage, then points for, the same as ESPN. "
           "Open circles mark a team's idle week.")
    if hist["weeks"][-1]["playoff"]:
        reg = hist["playoffs"]["reg_weeks"]
        sub = (f"Weeks 1 to {reg}: win percentage, then points for. From week {reg + 1}, teams move only inside their bracket. "
               "Records are regular season. Open circles: idle or bye.")
    html = (HTML.replace("__DATA__", json.dumps(hist)).replace("__HI__", json.dumps(hi))
            .replace("__LEGEND__", legend).replace("__TITLE__", title).replace("__SUB__", sub))
    path.write_text(html)


def main() -> int:
    ap = argparse.ArgumentParser(description="Standings after every played week.")
    ap.add_argument("--json", action="store_true", help="print the full history as JSON")
    ap.add_argument("--html", type=Path, help="write an interactive bump chart here")
    ap.add_argument("--highlight", default="", help="comma-separated teams to color, the rest gray; default: every team")
    ap.add_argument("--check", action="store_true", help="exit 1 if the last regular week's order disagrees with ff standings")
    args = ap.parse_args()

    hist = history(load_league())
    if not hist["weeks"]:
        print("no decided weeks yet", file=sys.stderr)
        return 1
    last = [w for w in hist["weeks"] if not w["playoff"]][-1]["table"]
    if args.json:
        print(json.dumps(hist, indent=2))
    else:
        for w in hist["weeks"]:
            print(f'Week {w["week"]}: ' + ", ".join(f'{r["rank"]} {r["team"]} {r["record"]}' for r in w["table"]))
    if args.html:
        hl = [t.strip() for t in args.highlight.split(",") if t.strip()]
        write_html(hist, args.html, hl)
        print(f"wrote {args.html}", file=sys.stderr)
    if args.check:
        out = subprocess.run([str(HERE / "bin" / "ff"), "standings"], capture_output=True, text=True).stdout
        espn = [ln for ln in out.splitlines() if ln[:3].strip().isdigit()]
        ours = [r["team"] for r in last]
        bad = [(i + 1, ours[i]) for i, ln in enumerate(espn) if ours[i] not in ln]
        print("check: matches ff standings" if not bad else f"check: MISMATCH at {bad}", file=sys.stderr)
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
