"""Simple paper watch UI — local browser on Mac.

Open http://127.0.0.1:8787 — PAPER only, LIVE LOCKED.
"""

from __future__ import annotations

import json
import os
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from crypto_perp_bot.dashboard.chart import build_chart_payload, parse_chart_query

# Bump this string on each dashboard ship so screenshots prove the build.
DASHBOARD_VERSION = "paper-dashboard v5"
FILL_HISTORY_LIMIT = 2000


def _bot():
    os.environ.setdefault("EXECUTION_MODE", "paper")
    from crypto_perp_bot.bot import PerpBot

    return PerpBot()


def _equity_curve_points(bot: Any, live_equity: float) -> list[dict[str, Any]]:
    """Account value after each close, oldest→newest, with timestamps for the X axis."""
    fills = list(reversed(bot.store.list_closed_trades(n=FILL_HISTORY_LIMIT)))
    eq = float(bot.settings.paper_equity)
    points: list[dict[str, Any]] = []
    if fills:
        first_meta = fills[0].get("meta") or {}
        t0 = first_meta.get("opened_at") or fills[0].get("closed_at")
        points.append({"t": t0, "equity": round(eq, 2)})
        for row in fills:
            eq += float(row.get("pnl") or 0.0)
            points.append({"t": row.get("closed_at"), "equity": round(eq, 2)})
    else:
        points.append(
            {"t": datetime.now(timezone.utc).isoformat(), "equity": round(eq, 2)}
        )
    if abs(eq - float(live_equity)) > 1e-6:
        points.append(
            {
                "t": datetime.now(timezone.utc).isoformat(),
                "equity": round(float(live_equity), 2),
            }
        )
    return points


def _snapshot() -> dict[str, Any]:
    bot = _bot()
    st = bot.status()
    fills = bot.store.list_closed_trades(n=FILL_HISTORY_LIMIT)
    day_pnl = float(st["equity"]) - float(st["day_start_equity"])
    return {
        "paper": True,
        "live_locked": True,
        "equity": round(float(st["equity"]), 2),
        "day_start": round(float(st["day_start_equity"]), 2),
        "profit_today": round(day_pnl, 2),
        "open_trades": st.get("open_positions") or [],
        "recent_fills": fills,
        "fills_total": int(bot.store.closed_trade_count()),
        "fills_limit": FILL_HISTORY_LIMIT,
        "equity_curve": _equity_curve_points(bot, float(st["equity"])),
        "halted": bool(st.get("halted")),
        "paused": bool(st.get("halted")),
        "pause_reason": st.get("halt_reason") or "",
        "mode": st.get("execution_mode") or "paper",
        "db_path": str(bot.store.db_path),
        "dashboard_version": DASHBOARD_VERSION,
    }


def seed_demo() -> dict[str, Any]:
    """Write a clear demo paper history so first open isn't empty."""
    bot = _bot()
    store = bot.store
    # Reset to a clean demo book
    store.clear_open_positions()
    with store._connect() as conn:
        conn.execute("DELETE FROM closed_trades")
        conn.execute(
            "INSERT INTO bot_meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("closed_trade_count", "0"),
        )

    now = datetime.now(timezone.utc)
    demo = [
        ("BTCUSDT", "long", 64000.0, 64640.0, 0.02, 12.5, 1.2),
        ("ETHUSDT", "short", 3400.0, 3360.0, 0.4, 15.2, 0.9),
        ("BTCUSDT", "long", 65000.0, 64500.0, 0.015, -8.1, 1.0),
        ("ETHUSDT", "long", 3300.0, 3370.0, 0.5, 34.0, 1.1),
        ("BTCUSDT", "short", 66000.0, 65200.0, 0.01, 7.6, 0.8),
        ("ETHUSDT", "long", 3450.0, 3510.0, 0.3, 17.4, 0.7),
    ]
    eq = 1000.0
    for i, (sym, side, entry, exit_, size, pnl, fees) in enumerate(demo):
        eq += pnl - fees
        closed = now - timedelta(days=11 - i, hours=4)
        opened = closed - timedelta(hours=6)
        store.record_closed_trade(
            {
                "symbol": sym,
                "side": side,
                "entry": entry,
                "exit": exit_,
                "size": size,
                "pnl": pnl - fees,  # net after fees already mixed; keep simple
                "fees": fees,
                "leverage": 3.0,
                "closed_at": closed.isoformat(),
                "meta": {
                    "demo": True,
                    "opened_at": opened.isoformat(),
                    "exited_at": closed.isoformat(),
                },
            }
        )
    store.set_meta("equity", f"{eq:.4f}")
    store.set_meta("day_start_equity", "1000.0")
    # One open demo position
    store.replace_open_positions(
        [
            {
                "symbol": "BTCUSDT",
                "side": "long",
                "leverage": 3.0,
                "trail_stop": 65500.0,
                "profit_locked": False,
                "add_count": 0,
                "position_id": "demo-1",
                "opened_at": now.isoformat(),
                "legs": [
                    {
                        "entry_price": 66000.0,
                        "size": 0.01,
                        "stop_price": 65500.0,
                        "opened_at": now.isoformat(),
                    }
                ],
                "entry_fee": 0.5,
                "live": {
                    "demo": True,
                    "entry": 66000.0,
                    "effective_stop": 65500.0,
                    "side": "long",
                },
                "updated_at": now.isoformat(),
            }
        ]
    )
    return {"ok": True, "equity": round(eq, 2), "fills": len(demo), "note": "Demo paper data loaded."}



def pause_trading() -> dict[str, Any]:
    """Stop new paper entries. Does not close open trades."""
    bot = _bot()
    bot.kill.trigger("paused from dashboard")
    bot.persist_runtime()
    return {"ok": True, "paused": True, "note": "New trades paused. Open trades stay open."}


def resume_trading() -> dict[str, Any]:
    bot = _bot()
    bot.kill.reset(allow=True)
    bot.persist_runtime()
    return {"ok": True, "paused": False, "note": "Trading resumed (paper)."}


def exit_position(symbol: str | None = None) -> dict[str, Any]:
    """Close one paper position, or all if symbol is None/empty."""
    bot = _bot()
    symbols = [symbol] if symbol else list(bot.matcher.positions.keys())
    closed = []
    for sym in symbols:
        pos = bot.matcher.positions.get(sym)
        if pos is None:
            continue
        book = bot.feed.snapshot(sym)
        meta = {"reason": "dashboard_exit"}
        if pos.opened_at:
            meta["opened_at"] = pos.opened_at.isoformat()
        trade = bot._realize_close(sym, book, meta=meta)
        if trade:
            closed.append({"symbol": sym, "pnl": trade.get("pnl")})
    bot.persist_runtime()
    return {
        "ok": True,
        "closed": closed,
        "note": "Closed paper trade(s). No real money moved.",
    }


_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Paper Trading · {{DASHBOARD_VERSION}}</title>
<style>
  :root {
    --bg:#0b1220; --card:#152035; --line:#243352; --fg:#f2f6fc; --muted:#9aa8c0;
    --good:#2fdd9a; --bad:#ff6b7a; --paper:#5ec8ff; --lock:#ffc857;
  }
  * { box-sizing:border-box; }
  body {
    margin:0; min-height:100vh;
    font:17px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    background:radial-gradient(1100px 520px at 8% -8%, #1a2b4a 0%, var(--bg) 55%);
    color:var(--fg);
  }
  .wrap { max-width:720px; margin:0 auto; padding:28px 18px 48px; }
  .badges { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:20px; }
  .badge {
    display:inline-flex; align-items:center;
    padding:8px 14px; border-radius:999px; font-size:14px; font-weight:800;
    letter-spacing:.03em; border:1px solid transparent;
  }
  .badge.paper { background:#12344a; color:var(--paper); border-color:#1f5f82; }
  .badge.lock { background:#3a2f12; color:var(--lock); border-color:#7a5b16; }
  .badge.ver { background:#152035; color:var(--muted); border-color:var(--line); }
  .hero {
    background:var(--card); border:1px solid var(--line); border-radius:20px;
    padding:26px 24px; margin-bottom:16px;
  }
  .label { color:var(--muted); font-size:13px; font-weight:700; letter-spacing:.04em; text-transform:uppercase; }
  .equity { font-size:56px; font-weight:800; font-variant-numeric:tabular-nums; margin:8px 0 18px; letter-spacing:-.03em; }
  .today { font-size:28px; font-weight:750; font-variant-numeric:tabular-nums; margin-top:6px; }
  .good { color:var(--good); } .bad { color:var(--bad); }
  .card {
    background:var(--card); border:1px solid var(--line); border-radius:16px;
    padding:18px 18px; margin-bottom:14px;
  }
  .card h2 { margin:0 0 12px; font-size:16px; font-weight:750; }
  canvas { width:100%; display:block; }
  #curve { height:220px; }
  table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; font-size:15px; }
  th { text-align:left; color:var(--muted); font-weight:650; font-size:12px; padding:0 0 8px; }
  td { padding:10px 0; border-top:1px solid var(--line); }
  .clickable { cursor:pointer; }
  .clickable:hover { background:#1a2b44; }
  tr.clickable td:first-child { border-radius:8px 0 0 8px; }
  tr.clickable td:last-child { border-radius:0 8px 8px 0; }
  .openRow {
    padding:10px 8px; border-top:1px solid var(--line); border-radius:10px;
  }
  .openRow:first-child { border-top:0; }
  .tapHint { color:var(--muted); font-size:12px; font-weight:600; margin:-4px 0 8px; }
  .modal {
    display:none; position:fixed; inset:0; z-index:20;
    background:rgba(6,10,18,.72); padding:18px; overflow:auto;
  }
  .modal.show { display:block; }
  .modal-card {
    max-width:820px; margin:24px auto; background:var(--card);
    border:1px solid var(--line); border-radius:18px; padding:18px 18px 16px;
  }
  .modal-head { display:flex; justify-content:space-between; gap:12px; align-items:flex-start; }
  .modal-head h2 { margin:4px 0 0; font-size:22px; }
  #chartBox { width:100%; height:320px; margin:12px 0 8px; }
  #chartBox canvas { height:320px; }
  .chartPnl { font-size:28px; font-weight:800; font-variant-numeric:tabular-nums; margin:8px 0 4px; }
  .chartMeta { color:var(--muted); font-size:14px; }
  .empty { color:var(--muted); padding:6px 0; }
  .row { display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin:16px 0 4px; }
  button {
    appearance:none; border:0; border-radius:12px; padding:12px 16px;
    background:#1f6feb; color:white; font-weight:750; font-size:15px; cursor:pointer;
  }
  button:hover { filter:brightness(1.06); }
  button.ghost { background:#243352; color:var(--fg); }
  button.big { font-size:17px; padding:16px 20px; }
  button.pause { background:#c9a227; color:#1a1404; }
  button.panic { background:#c23b4a; }
  button:disabled { opacity:.4; cursor:not-allowed; }
  .controls { margin-bottom:16px; }
  .controls .row { margin:0 0 10px; }
  .fillsWrap { max-height:380px; overflow:auto; border:1px solid var(--line); border-radius:10px; }
  .fillsWrap table { margin:0; }
  .fillsWrap thead th {
    position:sticky; top:0; background:var(--card); padding:10px 8px 8px;
    box-shadow:0 1px 0 var(--line);
  }
  .fillsWrap td { padding:10px 8px; }
  .toast {
    display:none; position:fixed; top:18px; left:50%; transform:translateX(-50%);
    z-index:40; padding:10px 16px; border-radius:12px; font-weight:750; font-size:15px;
    box-shadow:0 8px 24px rgba(0,0,0,.35);
  }
  .toast.show { display:block; }
  .toast.win { background:#123a2a; color:var(--good); border:1px solid #2fdd9a; }
  .toast.lose { background:#3a1520; color:var(--bad); border:1px solid #ff6b7a; }
  .hint { color:var(--muted); font-size:13px; }
  .banner {
    display:none; margin-bottom:14px; padding:12px 14px; border-radius:12px;
    background:#3a2f12; color:var(--lock); border:1px solid #7a5b16; font-weight:650;
  }
  footer { margin-top:20px; color:var(--muted); font-size:12px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="badges">
    <span class="badge paper">PAPER</span>
    <span class="badge lock">LIVE LOCKED</span>
    <span class="badge ver" id="dashVer">{{DASHBOARD_VERSION}}</span>
  </div>

  <div class="banner" id="pausedBanner">Paused — new trades are stopped</div>

  <div class="hero">
    <div class="label">Account value</div>
    <div class="equity" id="equity">—</div>
    <div class="label">Profit today</div>
    <div class="today" id="profit">—</div>
  </div>

  <div class="card controls">
    <h2>Paper controls</h2>
    <div class="row">
      <button id="btnDemo" type="button">Start demo paper</button>
      <button id="btnPause" type="button" class="big pause">Pause trading</button>
      <button id="btnExitAll" type="button" class="big panic">Panic / Exit all open trades</button>
      <button id="btnResume" type="button" class="ghost">Resume trading</button>
    </div>
    <div class="row">
      <button type="button" disabled title="Not available in paper">Transfer profits to wallet</button>
      <span class="hint">Coming when live is unlocked</span>
      <button id="btnMute" type="button" class="ghost">Alerts on</button>
      <span class="hint" id="msg">Updates every few seconds</span>
    </div>
  </div>

  <div class="card">
    <h2>Open trades</h2>
    <div class="tapHint">Tap a trade to open its candle chart</div>
    <div id="opens"><div class="empty">None right now</div></div>
  </div>

  <div class="card">
    <h2>Account over time</h2>
    <div class="tapHint">Account value ($) by day — each close is a point</div>
    <canvas id="curve" height="220"></canvas>
  </div>

  <div class="card">
    <h2 id="fillsTitle">Closed fills</h2>
    <div class="tapHint">All paper closes — scroll for older days. Tap a fill for entry and exit.</div>
    <div class="fillsWrap">
      <table>
        <thead><tr><th>When</th><th>Coin</th><th>Buy / sell</th><th>Profit</th></tr></thead>
        <tbody id="fills"></tbody>
      </table>
    </div>
  </div>

  <div class="modal" id="chartModal" role="dialog" aria-modal="true" aria-labelledby="chartTitle">
    <div class="modal-card">
      <div class="modal-head">
        <div>
          <div class="label" id="chartKind">Paper trade</div>
          <h2 id="chartTitle">—</h2>
        </div>
        <button id="chartClose" type="button" class="ghost">Close chart</button>
      </div>
      <div class="chartPnl" id="chartPnl">—</div>
      <div class="chartMeta" id="chartMeta">—</div>
      <div id="chartBox"></div>
      <div class="hint" id="chartSource">Paper only · live trading stays off</div>
      <div class="row" id="chartExitRow" style="margin:8px 0 0">
        <button id="chartExit" type="button" disabled>Exit this trade</button>
        <span class="hint" id="chartExitHint">Already closed</span>
      </div>
    </div>
  </div>

  <div class="toast" id="toast" role="status"></div>

  <footer>Fake money only · live trading stays off · local on your Mac</footer>
</div>
<script src="https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js"></script>
<script>
function money(n){
  if(n==null||Number.isNaN(n)) return '—';
  return Number(n).toLocaleString(undefined,{minimumFractionDigits:2, maximumFractionDigits:2});
}
function cls(n){ return n>0?'good':(n<0?'bad':''); }
function sideLabel(s){
  s=(s||'').toLowerCase();
  if(s==='long') return 'Buy';
  if(s==='short') return 'Sell';
  return s||'—';
}
function asCurvePts(raw){
  if(!raw||!raw.length) return [];
  return raw.map((p,i)=>{
    if(typeof p==='number') return {t:i, equity:p};
    const t=Date.parse(p.t||'') || i;
    return {t, equity:Number(p.equity)};
  });
}
function axisDate(ms, spanMs){
  const d=new Date(ms);
  if(Number.isNaN(d.getTime())) return '';
  if(spanMs < 2*86400000) return d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  return d.toLocaleDateString(undefined,{month:'short',day:'numeric'});
}
function drawCurve(raw){
  const c=document.getElementById('curve');
  const dpr=window.devicePixelRatio||1;
  const w=c.clientWidth, h=220;
  c.width=w*dpr; c.height=h*dpr;
  const ctx=c.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  const pts=asCurvePts(raw);
  const padL=58, padR=12, padT=18, padB=34;
  ctx.fillStyle='#9aa8c0'; ctx.font='12px sans-serif';
  ctx.fillText('Account value ($)', 8, 12);
  if(pts.length<2){
    ctx.font='14px sans-serif';
    ctx.fillText('No history yet — tap Start demo paper', padL, 48);
    return;
  }
  const ys=pts.map(p=>p.equity);
  const min=Math.min(...ys), max=Math.max(...ys);
  const t0=pts[0].t, t1=pts[pts.length-1].t;
  const span=Math.max(t1-t0, 1);
  const sx=t=> padL + ((t-t0)/span)*(w-padL-padR);
  const sy=v=> h-padB - ((v-min)/Math.max(max-min,1e-9))*(h-padT-padB);
  ctx.strokeStyle='#243352'; ctx.lineWidth=1;
  for(let i=0;i<4;i++){
    const v=min + (max-min)*(i/3);
    const y=sy(v);
    ctx.beginPath(); ctx.moveTo(padL,y); ctx.lineTo(w-padR,y); ctx.stroke();
    ctx.fillStyle='#9aa8c0'; ctx.font='11px sans-serif';
    ctx.fillText('$'+money(v), 4, y+4);
  }
  ctx.beginPath(); ctx.moveTo(padL, padT); ctx.lineTo(padL, h-padB); ctx.lineTo(w-padR, h-padB); ctx.stroke();
  ctx.strokeStyle='#5ec8ff'; ctx.lineWidth=2.5; ctx.beginPath();
  pts.forEach((p,i)=>{ const x=sx(p.t), y=sy(p.equity); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  ctx.stroke();
  ctx.fillStyle='#9aa8c0'; ctx.font='11px sans-serif';
  const ticks=Math.min(5, pts.length);
  for(let i=0;i<ticks;i++){
    const p=pts[Math.round(i*(pts.length-1)/Math.max(ticks-1,1))];
    const label=axisDate(p.t, span);
    const x=sx(p.t);
    ctx.fillText(label, Math.max(padL, Math.min(x-18, w-80)), h-12);
  }
}
function render(d){
  const paused=!!d.paused;
  const ban=document.getElementById('pausedBanner');
  ban.style.display = paused ? 'block' : 'none';
  document.getElementById('btnPause').disabled = paused;
  document.getElementById('btnResume').disabled = !paused;

  document.getElementById('equity').textContent = '$'+money(d.equity);
  const p=Number(d.profit_today||0);
  const pel=document.getElementById('profit');
  pel.textContent = (p>0?'+':'')+'$'+money(p);
  pel.className = 'today '+cls(p);

  const opens=d.open_trades||[];
  const box=document.getElementById('opens');
  if(!opens.length) box.innerHTML='<div class="empty">None right now</div>';
  else box.innerHTML = opens.map(o=>{
    const up=Number(o.upnl||0);
    const sym=o.symbol||'';
    return `<div class="openRow clickable" data-kind="open" data-symbol="${sym}" role="button" tabindex="0">
      <strong>${sym}</strong> · ${sideLabel(o.side)} · tap for chart<br/>
      Open profit: <span class="${cls(up)}">$${money(up)}</span>
      <button type="button" class="ghost exitOne" data-sym="${sym}" style="margin-left:10px;padding:8px 10px;font-size:13px">Exit this trade</button>
    </div>`;
  }).join('');
  box.querySelectorAll('.exitOne').forEach(btn=>{
    btn.onclick=(ev)=>{ ev.stopPropagation(); exitOne(btn.getAttribute('data-sym')); };
  });
  box.querySelectorAll('.clickable').forEach(el=>{
    el.onclick=()=>openChart({kind:'open', symbol:el.getAttribute('data-symbol')});
    el.onkeydown=(ev)=>{ if(ev.key==='Enter'||ev.key===' '){ ev.preventDefault(); openChart({kind:'open', symbol:el.getAttribute('data-symbol')}); } };
  });

  const fills=d.recent_fills||[];
  const total=Number(d.fills_total||fills.length);
  document.getElementById('fillsTitle').textContent =
    'Closed fills · '+total+(total>fills.length?' (showing latest '+fills.length+')':'');
  const tb=document.getElementById('fills');
  if(!fills.length){
    tb.innerHTML='<tr><td colspan="4" class="empty">No fills yet — tap Start demo paper</td></tr>';
  } else {
    tb.innerHTML = fills.map(f=>{
      const pnl=Number(f.pnl||0);
      const when=(f.closed_at||'').replace('T',' ').slice(0,16);
      const id=f.id!=null?String(f.id):'';
      return `<tr class="clickable" data-kind="closed" data-symbol="${f.symbol||''}" data-id="${id}" data-closed="${f.closed_at||''}">
        <td>${when}</td><td>${f.symbol||''}</td><td>${sideLabel(f.side)}</td>
        <td class="${cls(pnl)}">$${money(pnl)}</td></tr>`;
    }).join('');
    tb.querySelectorAll('.clickable').forEach(el=>{
      el.onclick=()=>openChart({
        kind:'closed',
        symbol:el.getAttribute('data-symbol'),
        id:el.getAttribute('data-id'),
        closed_at:el.getAttribute('data-closed')
      });
    });
  }
  noteClosedFills(fills);
  drawCurve(d.equity_curve||[]);
  document.getElementById('msg').textContent = 'Updated '+new Date().toLocaleTimeString();
}
let chartWant=null;
let chartApi=null;
let candleSeries=null;
let entryLine=null;
let exitLine=null;
let nowLine=null;

function closeChart(){
  chartWant=null;
  document.getElementById('chartModal').classList.remove('show');
}
function showChartExit(canExit){
  const btn=document.getElementById('chartExit');
  const hint=document.getElementById('chartExitHint');
  btn.disabled=!canExit;
  hint.textContent = canExit ? 'Closes this paper trade only' : 'Already closed';
}
function openChart(spec){
  chartWant=spec;
  document.getElementById('chartModal').classList.add('show');
  document.getElementById('chartTitle').textContent = (spec.symbol||'')+' chart';
  document.getElementById('chartPnl').textContent = 'Loading…';
  document.getElementById('chartMeta').textContent = 'Paper trade · fake money only';
  showChartExit((spec.kind||'')==='open');
  refreshChart();
}
function drawCanvasCandles(j){
  const box=document.getElementById('chartBox');
  box.innerHTML='';
  const c=document.createElement('canvas');
  c.id='chartCanvas';
  box.appendChild(c);
  const dpr=window.devicePixelRatio||1;
  const w=box.clientWidth||640, h=320;
  c.width=w*dpr; c.height=h*dpr; c.style.width=w+'px'; c.style.height=h+'px';
  const ctx=c.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  const rows=j.candles||[];
  ctx.clearRect(0,0,w,h);
  if(!rows.length){
    ctx.fillStyle='#9aa8c0'; ctx.font='14px sans-serif';
    ctx.fillText('No candles for this paper trade', 8, 28);
    return;
  }
  const pad=18;
  const prices=[j.entry_line,j.exit_line,j.current_line].filter(v=>v>0);
  rows.forEach(r=>{ prices.push(r.high,r.low); });
  const min=Math.min(...prices), max=Math.max(...prices);
  const sx=i=> pad + (i/Math.max(rows.length-1,1))*(w-pad*2);
  const sy=v=> h-pad - ((v-min)/Math.max(max-min,1e-9))*(h-pad*2);
  const bw=Math.max(2, (w-pad*2)/rows.length*0.7);
  rows.forEach((r,i)=>{
    const x=sx(i), up=r.close>=r.open;
    ctx.strokeStyle=up?'#2fdd9a':'#ff6b7a';
    ctx.beginPath(); ctx.moveTo(x, sy(r.high)); ctx.lineTo(x, sy(r.low)); ctx.stroke();
    ctx.fillStyle=up?'#2fdd9a':'#ff6b7a';
    const y1=sy(r.open), y2=sy(r.close);
    ctx.fillRect(x-bw/2, Math.min(y1,y2), bw, Math.max(2, Math.abs(y2-y1)));
  });
  function hline(price, color, label, dash){
    if(!(price>0)) return;
    const y=sy(price);
    ctx.strokeStyle=color; ctx.setLineDash(dash||[5,4]);
    ctx.beginPath(); ctx.moveTo(pad,y); ctx.lineTo(w-pad,y); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle=color; ctx.font='12px sans-serif';
    ctx.fillText(label, pad+4, y-4);
  }
  hline(j.entry_line,'#5ec8ff','Entry',[5,4]);
  if(j.exit_line>0) hline(j.exit_line,'#ff7a59','Exit',[0,0]);
  else hline(j.current_line,'#ffc857','Now',[2,4]);
  (j.markers||[]).forEach(mk=>{
    let idx=0;
    rows.forEach((r,i)=>{ if(r.time<=mk.time) idx=i; });
    const px=(mk.text==='Exit')?(j.exit_line||rows[idx].close):(j.entry_line||rows[idx].close);
    const x=sx(idx), y=sy(px);
    ctx.fillStyle=mk.color||'#5ec8ff';
    ctx.beginPath();
    if(mk.shape==='arrowDown' || ((j.side||'')==='short' && mk.text!=='Exit') || (mk.text==='Exit' && (j.side||'')==='long')){
      ctx.moveTo(x, y-10); ctx.lineTo(x-6, y); ctx.lineTo(x+6, y);
    } else {
      ctx.moveTo(x, y+10); ctx.lineTo(x-6, y); ctx.lineTo(x+6, y);
    }
    ctx.closePath(); ctx.fill();
    ctx.beginPath(); ctx.arc(x,y,3.2,0,Math.PI*2); ctx.fill();
  });
}
function paintChart(j){
  const box=document.getElementById('chartBox');
  const data=(j.candles||[]).map(r=>({
    time: r.time, open:r.open, high:r.high, low:r.low, close:r.close
  }));
  if(window.LightweightCharts && box){
    if(!chartApi){
      box.innerHTML='';
      chartApi=LightweightCharts.createChart(box,{
        width: box.clientWidth||640,
        height:320,
        layout:{ background:{ color:'#152035' }, textColor:'#9aa8c0' },
        grid:{ vertLines:{ color:'#243352' }, horzLines:{ color:'#243352' } },
        rightPriceScale:{ borderColor:'#243352' },
        timeScale:{ borderColor:'#243352', timeVisible:true },
        crosshair:{ mode:0 }
      });
      candleSeries=chartApi.addCandlestickSeries({
        upColor:'#2fdd9a', downColor:'#ff6b7a', borderVisible:false,
        wickUpColor:'#2fdd9a', wickDownColor:'#ff6b7a'
      });
    }
    candleSeries.setData(data);
    if(entryLine){ candleSeries.removePriceLine(entryLine); entryLine=null; }
    if(exitLine){ candleSeries.removePriceLine(exitLine); exitLine=null; }
    if(nowLine){ candleSeries.removePriceLine(nowLine); nowLine=null; }
    if(j.entry_line>0){
      entryLine=candleSeries.createPriceLine({
        price:j.entry_line, color:'#5ec8ff', lineWidth:1,
        lineStyle:LightweightCharts.LineStyle.Dashed,
        axisLabelVisible:true, title:'Entry'
      });
    }
    if(j.exit_line>0){
      exitLine=candleSeries.createPriceLine({
        price:j.exit_line, color:'#ff7a59', lineWidth:2,
        lineStyle:LightweightCharts.LineStyle.Solid,
        axisLabelVisible:true, title:'Exit'
      });
    } else if(j.current_line>0){
      nowLine=candleSeries.createPriceLine({
        price:j.current_line, color:'#ffc857', lineWidth:1,
        lineStyle:LightweightCharts.LineStyle.Dotted,
        axisLabelVisible:true, title:'Now'
      });
    }
    if(j.markers) candleSeries.setMarkers(j.markers);
    const prices=[j.entry_line,j.exit_line,j.current_line].filter(v=>v>0);
    if(prices.length && candleSeries.applyOptions){
      candleSeries.applyOptions({
        autoscaleInfoProvider: orig=>{
          const res=orig();
          if(!res||!res.priceRange) return res;
          res.priceRange.minValue=Math.min(res.priceRange.minValue, ...prices);
          res.priceRange.maxValue=Math.max(res.priceRange.maxValue, ...prices);
          return res;
        }
      });
    }
    chartApi.timeScale().fitContent();
  } else {
    chartApi=null; candleSeries=null; entryLine=null; exitLine=null; nowLine=null;
    drawCanvasCandles(j);
  }
}
function fillChartHeader(j){
  const open=j.kind==='open';
  document.getElementById('chartKind').textContent = open ? 'Open paper trade' : 'Recent paper fill';
  document.getElementById('chartTitle').textContent = (j.symbol||'')+' · '+sideLabel(j.side);
  const pnl=Number(j.pnl||0);
  const pel=document.getElementById('chartPnl');
  pel.textContent = (open?'Open profit ':'Closed profit ')+(pnl>0?'+':'')+'$'+money(pnl);
  pel.className = 'chartPnl '+cls(pnl);
  document.getElementById('chartMeta').textContent = open
    ? ('Entry $'+money(j.entry)+'  ·  Now $'+money(j.current_price)+
       '  ·  Exit mark appears when this trade is closed')
    : ('Entry $'+money(j.entry)+'  ·  Exit $'+money(j.exit));
  document.getElementById('chartSource').textContent =
    (j.source_label||'Candles')+' · paper only · live stays locked';
  showChartExit(open);
}
async function refreshChart(){
  if(!chartWant) return;
  const q=new URLSearchParams();
  q.set('kind', chartWant.kind||'open');
  if(chartWant.symbol) q.set('symbol', chartWant.symbol);
  if(chartWant.id) q.set('id', chartWant.id);
  if(chartWant.closed_at) q.set('closed_at', chartWant.closed_at);
  try{
    const r=await fetch('/api/chart?'+q.toString());
    const j=await r.json();
    if(j.error){
      document.getElementById('chartPnl').textContent = j.error;
      return;
    }
    fillChartHeader(j);
    paintChart(j);
  }catch(e){
    document.getElementById('chartPnl').textContent = 'Chart waiting for server…';
  }
}
document.getElementById('chartClose').onclick = closeChart;
document.getElementById('chartModal').onclick = (ev)=>{
  if(ev.target.id==='chartModal') closeChart();
};
document.addEventListener('keydown', (ev)=>{ if(ev.key==='Escape') closeChart(); });
window.addEventListener('resize', ()=>{
  if(chartApi && chartWant){
    const box=document.getElementById('chartBox');
    chartApi.applyOptions({ width: box.clientWidth||640 });
  }
});

async function tick(){
  try{
    const r=await fetch('/api/snapshot'); render(await r.json());
    if(chartWant) refreshChart();
  }catch(e){ document.getElementById('msg').textContent='Waiting for server…'; }
}
async function post(url, body){
  const r=await fetch(url,{method:'POST', headers:{'Content-Type':'application/json'}, body: body?JSON.stringify(body):'{}'});
  return r.json();
}
document.getElementById('btnDemo').onclick = async ()=>{
  document.getElementById('msg').textContent='Starting demo…';
  const j=await post('/api/seed-demo');
  document.getElementById('msg').textContent = j.note||'Demo ready';
  tick();
};
document.getElementById('btnPause').onclick = async ()=>{
  const j=await post('/api/pause');
  document.getElementById('msg').textContent = j.note||'Paused';
  tick();
};
document.getElementById('btnResume').onclick = async ()=>{
  const j=await post('/api/resume');
  document.getElementById('msg').textContent = j.note||'Resumed';
  tick();
};
document.getElementById('btnExitAll').onclick = async ()=>{
  if(!confirm('Close all open PAPER trades now?')) return;
  const j=await post('/api/exit',{});
  document.getElementById('msg').textContent = j.note||'Closed';
  tick();
};
async function exitOne(sym){
  if(!confirm('Close this PAPER trade ('+sym+')?')) return;
  const j=await post('/api/exit',{symbol:sym});
  document.getElementById('msg').textContent = j.note||('Closed '+sym);
  tick();
}
async function exitFromChart(){
  const spec=chartWant;
  if(!spec || spec.kind!=='open' || !spec.symbol) return;
  if(!confirm('Close this PAPER trade ('+spec.symbol+') now?')) return;
  const btn=document.getElementById('chartExit');
  btn.disabled=true;
  try{
    const j=await post('/api/exit',{symbol:spec.symbol});
    document.getElementById('msg').textContent = j.note||('Closed '+spec.symbol);
    chartWant={kind:'closed', symbol:spec.symbol};
    showChartExit(false);
    await tick();
  }finally{
    btn.disabled=false;
  }
}
document.getElementById('chartExit').onclick = exitFromChart;

const MUTE_KEY='paperDashMuteAlerts';
let lastFillId=null;
let fillsPrimed=false;
function alertsMuted(){ return localStorage.getItem(MUTE_KEY)==='1'; }
function paintMute(){
  document.getElementById('btnMute').textContent = alertsMuted() ? 'Alerts muted' : 'Alerts on';
}
function beep(win){
  try{
    const ac=new (window.AudioContext||window.webkitAudioContext)();
    const o=ac.createOscillator();
    const g=ac.createGain();
    o.type='sine'; o.frequency.value = win?660:220;
    g.gain.value=0.035;
    o.connect(g); g.connect(ac.destination);
    o.start();
    g.gain.exponentialRampToValueAtTime(0.0001, ac.currentTime+0.14);
    o.stop(ac.currentTime+0.16);
    setTimeout(()=>ac.close(), 250);
  }catch(e){}
}
function toastClose(win, text){
  const el=document.getElementById('toast');
  el.className='toast show '+(win?'win':'lose');
  el.textContent=text;
  clearTimeout(toastClose._t);
  toastClose._t=setTimeout(()=>{ el.className='toast'; }, 3200);
}
function alertClose(f){
  if(alertsMuted()) return;
  const pnl=Number(f.pnl||0);
  const win=pnl>=0;
  const text=(win?'Paper trade closed — profit ':'Paper trade closed — loss ')+
    (f.symbol||'')+'  '+(pnl>0?'+':'')+'$'+money(pnl);
  toastClose(win, text);
  beep(win);
  if(window.Notification && Notification.permission==='granted'){
    try{ new Notification(win?'Paper profit':'Paper loss', {body:text, silent:true}); }catch(e){}
  }
}
function noteClosedFills(fills){
  const newest=fills.length?Number(fills[0].id||0):0;
  if(!fillsPrimed){ lastFillId=newest; fillsPrimed=true; return; }
  const fresh=fills.filter(f=>Number(f.id||0)>lastFillId);
  lastFillId=Math.max(lastFillId||0, newest);
  if(!fresh.length || fresh.length>3) return;
  fresh.slice().reverse().forEach(alertClose);
}
async function toggleMute(){
  const next=!alertsMuted();
  localStorage.setItem(MUTE_KEY, next?'1':'0');
  paintMute();
  if(!next && window.Notification && Notification.permission==='default'){
    try{ await Notification.requestPermission(); }catch(e){}
  }
}
document.getElementById('btnMute').onclick = toggleMute;
paintMute();
tick(); setInterval(tick, 2000);
</script>
</body>
</html>
""".replace("{{DASHBOARD_VERSION}}", DASHBOARD_VERSION)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, _INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/snapshot":
            try:
                raw = json.dumps(_snapshot(), default=str).encode("utf-8")
                self._send(200, raw, "application/json")
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/health":
            self._send(
                200,
                json.dumps(
                    {
                        "ok": True,
                        "paper": True,
                        "live_locked": True,
                        "dashboard_version": DASHBOARD_VERSION,
                    }
                ).encode("utf-8"),
                "application/json",
            )
            return
        if path == "/api/chart":
            try:
                qs = parse_qs(urlparse(self.path).query)
                args = parse_chart_query(qs)
                payload = build_chart_payload(
                    _bot(),
                    symbol=args["symbol"],
                    kind=args["kind"],
                    trade_id=args["trade_id"],
                    closed_at=args["closed_at"],
                )
                code = 400 if payload.get("error") else 200
                self._send(
                    code,
                    json.dumps(payload, default=str).encode("utf-8"),
                    "application/json",
                )
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {}
        try:
            if path == "/api/seed-demo":
                out = seed_demo()
            elif path == "/api/pause":
                out = pause_trading()
            elif path == "/api/resume":
                out = resume_trading()
            elif path == "/api/exit":
                sym = (body.get("symbol") or "").strip() or None
                out = exit_position(sym)
            else:
                self._send(404, b"not found", "text/plain")
                return
            self._send(200, json.dumps(out, default=str).encode("utf-8"), "application/json")
        except Exception as exc:  # noqa: BLE001
            self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")


def run_dashboard(
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    open_browser: bool = True,
    auto_seed_if_empty: bool = True,
) -> None:
    os.environ.setdefault("EXECUTION_MODE", "paper")
    if auto_seed_if_empty:
        try:
            bot = _bot()
            if bot.store.closed_trade_count() == 0 and not bot.store.list_open_positions():
                seed_demo()
                print("Loaded demo paper data (empty DB).")
        except Exception as exc:  # noqa: BLE001
            print(f"Demo seed skipped: {exc}")

    httpd = ThreadingHTTPServer((host, port), _Handler)
    url = f"http://{host}:{port}/"
    print(f"Open this in your browser: {url}")
    print("PAPER mode · LIVE LOCKED · Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.35, partial(webbrowser.open, url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    run_dashboard()
