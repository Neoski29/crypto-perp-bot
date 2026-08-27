"""Simple paper watch UI — local browser on Mac.

Open http://127.0.0.1:8787 — H8b PAPER only, LIVE LOCKED.
"""

from __future__ import annotations

import json
import os
import threading
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from crypto_perp_bot.dashboard.chart import (
    build_chart_payload,
    build_live_chart_payload,
    parse_chart_query,
)
from crypto_perp_bot.live.curve import annotate_fill, build_live_equity_curve
from crypto_perp_bot.dashboard.lan import (
    assert_dashboard_token,
    configured_token,
    dashboard_live_only,
    dashboard_urls,
    is_public_probe,
    token_ok,
)
from crypto_perp_bot.paper_live import H8bPaperSession, get_session

_INCLUDE_LIVE = False
_LIVE_ONLY = False
_LIVE_SESSION = None

_PAPER_POST_PATHS = frozenset(
    {"/api/start-h8b", "/api/seed-demo", "/api/pause", "/api/resume", "/api/exit"}
)


def _live_only_mode() -> bool:
    return bool(_LIVE_ONLY) or dashboard_live_only()


def _session() -> H8bPaperSession:
    os.environ.setdefault("EXECUTION_MODE", "paper")
    return get_session()


def _snapshot() -> dict[str, Any]:
    if _live_only_mode():
        return _live_only_snapshot()
    session = _session()
    bot = session.bot
    st = bot.status()
    extra = session.snapshot_extra()
    fills = bot.store.list_closed_trades(n=30)
    pnls = bot.store.list_closed_pnls_chrono()
    eq0 = float(bot.settings.paper_equity)
    curve = [eq0]
    for p in pnls:
        curve.append(curve[-1] + float(p))
    if abs(curve[-1] - float(st["equity"])) > 1e-6:
        curve.append(float(st["equity"]))
    day_pnl = float(st["equity"]) - float(st["day_start_equity"])
    from crypto_perp_bot.live.caps import computed_book_flag

    live = _live_snapshot() if _INCLUDE_LIVE else None
    book = (live or {}).get("computed_book") or computed_book_flag()
    return {
        "paper": True,
        "live_locked": True,
        "strategy": extra.get("strategy") or "H8b",
        "equity": round(float(st["equity"]), 2),
        "day_start": round(float(st["day_start_equity"]), 2),
        "profit_today": round(day_pnl, 2),
        "open_trades": st.get("open_positions") or [],
        "recent_fills": fills,
        "equity_curve": [round(x, 2) for x in curve[-200:]],
        "halted": bool(st.get("halted")),
        "paused": bool(st.get("halted")),
        "pause_reason": st.get("halt_reason") or "",
        "mode": "paper",
        "db_path": str(bot.store.db_path),
        **extra,
        "computed_book": book,
        "can_enter": bool((live or {}).get("can_enter")) if live else False,
        "live": live,
    }


def start_h8b_paper() -> dict[str, Any]:
    """Start / resume multi-day H8b live paper (public 5m + simulated fills)."""
    return _session().start()


def seed_demo() -> dict[str, Any]:
    """Back-compat alias — Start runs H8b paper, not RNG demo fills."""
    return start_h8b_paper()


def pause_trading() -> dict[str, Any]:
    """Stop new paper entries. Does not close open trades."""
    return _session().pause()


def resume_trading() -> dict[str, Any]:
    return _session().resume()


def exit_position(symbol: str | None = None) -> dict[str, Any]:
    """Close one paper position, or all if symbol is None/empty."""
    return _session().exit_position(symbol)


def _live_session():
    global _LIVE_SESSION
    if _LIVE_SESSION is not None:
        return _LIVE_SESSION
    from crypto_perp_bot.live.runner import get_live_session

    _LIVE_SESSION = get_live_session()
    return _LIVE_SESSION


def _live_snapshot() -> dict[str, Any]:
    try:
        sess = _live_session()
        extra = sess.snapshot_extra()
        extra["ok"] = True
        return extra
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _live_book() -> dict[str, Any]:
    try:
        sess = _live_session()
        extra = sess.dashboard_snapshot() if hasattr(sess, "dashboard_snapshot") else sess.snapshot_extra()
        extra["ok"] = True
        return extra
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _live_only_snapshot() -> dict[str, Any]:
    """Phone page shape: live MEXC book, never paper SQLite equity."""
    extra = _live_book()
    acct = extra.get("account") or {}
    equity = extra.get("equity")
    if equity is None:
        equity = acct.get("equity")
    day_start = acct.get("day_start_equity")
    profit = extra.get("profit_today")
    if profit is None and equity is not None and day_start is not None:
        profit = round(float(equity) - float(day_start), 2)
    ready = extra.get("entry_readiness") or {}
    locked = (not extra.get("has_keys")) and (not extra.get("create_order_enabled"))
    if extra.get("ok") is False and not extra.get("has_keys"):
        locked = True
    paused = bool(extra.get("halted") or extra.get("paused"))
    running = bool(extra.get("running") or extra.get("want_running"))
    opens = extra.get("open_trades") or []
    fills = extra.get("recent_fills") or []
    curve = build_live_equity_curve(
        stored=extra.get("equity_curve") or [],
        fills=fills,
        day_start=day_start,
        live_equity=equity,
    )
    return {
        "paper": False,
        "live_only": True,
        "live_locked": bool(locked),
        "strategy": extra.get("strategy") or "H8b",
        "equity": None if equity is None else round(float(equity), 2),
        "day_start": None if day_start is None else round(float(day_start), 2),
        "profit_today": None if profit is None else round(float(profit), 2),
        "open_trades": opens,
        "recent_fills": [annotate_fill(f) for f in fills],
        "fills_total": int(extra.get("fills_total") or len(fills)),
        "fills_limit": int(extra.get("fills_limit") or 200),
        "equity_curve": curve,
        "halted": paused,
        "paused": paused,
        "pause_reason": extra.get("halt_reason") or extra.get("pause_reason") or "",
        "mode": "live",
        "running": running,
        "want_running": bool(extra.get("want_running")),
        "create_order_enabled": bool(extra.get("create_order_enabled")),
        "can_enter": bool(extra.get("can_enter") or ready.get("can_enter")),
        "entry_readiness": ready,
        "venue_label": extra.get("venue_label") or extra.get("venue") or "",
        "last_bar_ts": extra.get("last_bar_ts"),
        "last_step_at": extra.get("last_step_at"),
        "last_error": extra.get("last_error") or extra.get("error") or "",
        "pending_limits": extra.get("pending_limits") or [],
        "live": extra,
    }


def start_h8b_live() -> dict[str, Any]:
    """Arm H8b live watch. create_order still gated (equity floor / per-signal / dry-run)."""
    return _live_session().start()


def pause_h8b_live() -> dict[str, Any]:
    return _live_session().pause()


def resume_h8b_live() -> dict[str, Any]:
    return _live_session().resume()


def flatten_h8b_live(symbol: str | None = None) -> dict[str, Any]:
    return _live_session().flatten("dashboard flatten", symbol=symbol)


_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>H8b Paper Trading</title>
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
  .badge.h8b { background:#1b2f1f; color:#9be7a8; border-color:#2f6b3a; }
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
  canvas { width:100%; height:120px; display:block; }
  table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; font-size:15px; }
  th { text-align:left; color:var(--muted); font-weight:650; font-size:12px; padding:0 0 8px; }
  td { padding:10px 0; border-top:1px solid var(--line); }
  .empty { color:var(--muted); padding:6px 0; }
  .row { display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin:16px 0 4px; }
  button {
    appearance:none; border:0; border-radius:12px; padding:12px 16px;
    background:#1f6feb; color:white; font-weight:750; font-size:15px; cursor:pointer;
  }
  @media (max-width: 640px) {
    .equity { font-size:42px; }
    .today { font-size:24px; }
    .row button { width:100%; }
    .wrap { padding:16px 12px 36px; }
  }
  .gate {
    margin-top:10px; padding:12px 12px; border-radius:12px;
    background:#1a2438; border:1px solid var(--line); font-variant-numeric:tabular-nums;
  }
  .gate .no { color:var(--lock); font-weight:800; }
  .gate .yes { color:var(--good); font-weight:800; }
  .gate div { margin:4px 0; font-size:14px; }
  button:hover { filter:brightness(1.06); }
  button.ghost { background:#243352; color:var(--fg); }
  button:disabled { opacity:.4; cursor:not-allowed; }
  .hint { color:var(--muted); font-size:13px; }
  .banner {
    display:none; margin-bottom:14px; padding:12px 14px; border-radius:12px;
    background:#3a2f12; color:var(--lock); border:1px solid #7a5b16; font-weight:650;
  }
  details.more { margin-top:8px; color:var(--muted); font-size:14px; }
  details.more summary { cursor:pointer; margin-bottom:10px; }
  footer { margin-top:20px; color:var(--muted); font-size:12px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="badges">
    <span class="badge h8b">H8b</span>
    <span class="badge paper">PAPER</span>
    <span class="badge lock">LIVE LOCKED</span>
  </div>

  <div class="banner" id="pausedBanner">Paused — new trades are stopped</div>

  <div class="hero">
    <div class="label">Account value</div>
    <div class="equity" id="equity">—</div>
    <div class="label">Profit today</div>
    <div class="today" id="profit">—</div>
    <div class="hint" id="statusLine" style="margin-top:12px">BTCUSDT · waiting to start</div>
  </div>

  <div class="card">
    <h2>Open trades</h2>
    <div id="opens"><div class="empty">None right now</div></div>
    <div class="hint" id="pending" style="margin-top:8px"></div>
  </div>

  <div class="card">
    <h2>Account over time</h2>
    <canvas id="curve" height="120"></canvas>
  </div>

  <div class="card">
    <h2>Recent fills</h2>
    <table>
      <thead><tr><th>When</th><th>Coin</th><th>Buy / sell</th><th>Profit</th></tr></thead>
      <tbody id="fills"></tbody>
    </table>
  </div>

  <div class="row">
    <button id="btnStart" type="button">Start H8b paper</button>
    <span class="hint" id="msg">Updates every few seconds</span>
  </div>

  <details class="more">
    <summary>More paper actions</summary>
    <div class="row" style="margin-top:0">
      <button id="btnPause" type="button" class="ghost">Pause trading</button>
      <button id="btnResume" type="button" class="ghost">Resume trading</button>
      <button id="btnExitAll" type="button" class="ghost">Exit all open trades</button>
    </div>
    <div class="row">
      <button type="button" disabled title="Withdraw never">Transfer profits to wallet</button>
      <span class="hint">Withdraw / transfer never — paper or live</span>
    </div>
  </details>

  <div class="card" id="liveCard">
    <h2>H8b live (ccxt.mexc) · HARD CAPS</h2>
    <div class="hint" id="liveCaps">signal_15m_maker · 2% · lev≤3× isolated · daily −3% · max 1/UTC day · equity floor $1000 (deposit cleared) · no 1-contract smoke</div>
    <div class="hint" id="liveStatus" style="margin-top:8px">ARM/WATCH OK. Live entries unlock when fetch_balance equity ≥ $1000.</div>
    <div class="gate" id="liveGate">
      <div><span class="no" id="canEnter">can_enter = …</span></div>
      <div id="gateReason">reason = waiting for live equity</div>
      <div id="gateNeed">margin_need = full 2% @ ≥0.4% / 3× (per setup)</div>
      <div id="gateAvail">avail / equity from fetch_balance · floor = $1,000</div>
      <div id="gateSmoke">1ctr ~$7.7 venue-ok · Trader forbids smoke / margin-cap</div>
    </div>
    <div class="row">
      <button id="btnLiveArm" type="button">Arm H8b live watch</button>
      <button id="btnLivePause" type="button" class="ghost">Pause live</button>
      <button id="btnLiveResume" type="button" class="ghost">Resume live</button>
      <button id="btnLiveFlatten" type="button" class="ghost">Flatten live</button>
    </div>
    <div class="hint" id="liveMsg">create_order gated. Phone: same Wi‑Fi as the Mac. No smoke 1-contract from this UI.</div>
  </div>

  <footer>H8b live · token on the URL · withdraw never · cloud has no keys</footer>
</div>
<script>
function money(n){
  if(n==null||Number.isNaN(n)) return '—';
  return Number(n).toLocaleString(undefined,{minimumFractionDigits:2, maximumFractionDigits:2});
}
function cls(n){ return n>0?'good':(n<0?'bad':''); }
function sideLabel(s){
  s=String(s==null?'':s).toLowerCase().trim();
  if(s==='1'||s==='4'||s==='buy'||s==='long'||s==='open_long'||s==='openlong'||s==='close_long'||s==='closelong') return 'Buy';
  if(s==='2'||s==='3'||s==='sell'||s==='short'||s==='open_short'||s==='openshort'||s==='close_short'||s==='closeshort') return 'Sell';
  return '—';
}
function drawCurve(pts){
  const c=document.getElementById('curve');
  const dpr=window.devicePixelRatio||1;
  const w=c.clientWidth, h=120;
  c.width=w*dpr; c.height=h*dpr;
  const ctx=c.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  if(!pts||pts.length<2){
    ctx.fillStyle='#9aa8c0'; ctx.font='14px sans-serif';
    ctx.fillText('Waiting for H8b paper fills (public 5m · simulated only)', 8, 28);
    return;
  }
  const min=Math.min(...pts), max=Math.max(...pts), pad=10;
  const sx=i=> pad + (i/(pts.length-1))*(w-pad*2);
  const sy=v=> h-pad - ((v-min)/Math.max(max-min,1e-9))*(h-pad*2);
  ctx.strokeStyle='#5ec8ff'; ctx.lineWidth=2.5; ctx.beginPath();
  pts.forEach((v,i)=>{ const x=sx(i), y=sy(v); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  ctx.stroke();
}
function render(d){
  const paused=!!d.paused;
  const ban=document.getElementById('pausedBanner');
  ban.style.display = paused ? 'block' : 'none';
  document.getElementById('btnPause').disabled = paused;
  document.getElementById('btnResume').disabled = !paused;
  const startBtn=document.getElementById('btnStart');
  startBtn.disabled = !!d.running;
  startBtn.textContent = d.running ? 'H8b paper running' : 'Start H8b paper';

  document.getElementById('equity').textContent = '$'+money(d.equity);
  const p=Number(d.profit_today||0);
  const pel=document.getElementById('profit');
  pel.textContent = (p>0?'+':'')+'$'+money(p);
  pel.className = 'today '+cls(p);

  const venue=d.venue_label||d.venue||'public 5m';
  const run=d.running?'watching live paper':'idle';
  const bar=d.last_bar_ts?(' · last 5m '+String(d.last_bar_ts).replace('T',' ').slice(0,16)+' UTC'):'';
  document.getElementById('statusLine').textContent =
    'H8b · BTCUSDT · '+venue+' · '+run+bar;

  const pending=d.pending_limits||[];
  const pendEl=document.getElementById('pending');
  if(pending.length){
    const p0=pending[0];
    pendEl.textContent = 'Paper limit resting: '+sideLabel(p0.side)+' '+p0.symbol+
      ' @ '+money(p0.limit)+' (fib 61.8) · stop '+money(p0.stop);
  } else {
    pendEl.textContent = '';
  }

  const opens=d.open_trades||[];
  const box=document.getElementById('opens');
  if(!opens.length) box.innerHTML='<div class="empty">None right now</div>';
  else box.innerHTML = opens.map(o=>{
    const up=Number(o.upnl||0);
    const sym=o.symbol||'';
    return `<div style="padding:10px 0;border-top:1px solid #243352">
      <strong>${sym}</strong> · ${sideLabel(o.side)}<br/>
      Open profit: <span class="${cls(up)}">$${money(up)}</span>
      <button type="button" class="ghost exitOne" data-sym="${sym}" style="margin-left:10px;padding:8px 10px;font-size:13px">Exit this trade</button>
    </div>`;
  }).join('');
  box.querySelectorAll('.exitOne').forEach(btn=>{
    btn.onclick=()=>exitOne(btn.getAttribute('data-sym'));
  });

  const fills=d.recent_fills||[];
  const tb=document.getElementById('fills');
  if(!fills.length){
    tb.innerHTML='<tr><td colspan="4" class="empty">No paper fills yet — watching the next closed 5m</td></tr>';
  } else {
    tb.innerHTML = fills.map(f=>{
      const pnl=Number(f.pnl||0);
      const when=(f.closed_at||'').replace('T',' ').slice(0,16);
      return `<tr><td>${when}</td><td>${f.symbol||''}</td><td>${sideLabel(f.side)}</td>
        <td class="${cls(pnl)}">$${money(pnl)}</td></tr>`;
    }).join('');
  }
  drawCurve(d.equity_curve||[]);
  let msg='Updated '+new Date().toLocaleTimeString();
  if(d.last_error) msg='Feed note: '+d.last_error;
  document.getElementById('msg').textContent = msg;
}
async function tick(){
  try{
    const r=await fetch(withTok('/api/snapshot')); render(await r.json());
  }catch(e){ document.getElementById('msg').textContent='Waiting for server…'; }
}
const _tok = new URLSearchParams(location.search).get('token')||'';
function withTok(url){
  if(!_tok) return url;
  return url + (url.indexOf('?')>=0?'&':'?') + 'token='+encodeURIComponent(_tok);
}
async function post(url, body){
  const headers={'Content-Type':'application/json'};
  if(_tok) headers['X-Dashboard-Token']=_tok;
  const r=await fetch(withTok(url),{method:'POST', headers, body: body?JSON.stringify(body):'{}'});
  return r.json();
}
document.getElementById('btnStart').onclick = async ()=>{
  document.getElementById('msg').textContent='Starting H8b paper…';
  const j=await post('/api/start-h8b');
  document.getElementById('msg').textContent = j.note||j.error||'H8b paper started';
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
function renderLive(d){
  const live=d.live||{};
  const book=live.computed_book||{};
  const ready=live.entry_readiness||{};
  const el=document.getElementById('liveStatus');
  const msg=document.getElementById('liveMsg');
  const acct=live.account||{};
  const liveEq=acct.equity!=null?acct.equity:book.equity;
  const liveAv=acct.available_margin!=null?acct.available_margin:book.avail;
  if(el){
    el.textContent = 'ARM/WATCH OK · live equity '+(liveEq==null?'n/a (watch)':('$'+money(liveEq)))+
      ' · avail '+(liveAv==null?'n/a':('$'+money(liveAv)))+
      ' · create_order '+(live.create_order_enabled?'ON':'OFF')+
      ' · '+(live.running?'running':'stopped');
  }
  const can = !!(ready.can_enter||live.can_enter);
  const need = ready.margin_need!=null ? ready.margin_need : book.margin_need;
  const avail = ready.avail!=null ? ready.avail : liveAv;
  const beq = liveEq;
  const skip = ready.pending_skip || book.pending_skip;
  const reason = ready.reason || book.reason || 'watch_only_no_balance';
  document.getElementById('canEnter').className = can?'yes':'no';
  document.getElementById('canEnter').textContent = 'can_enter = '+(can?'true':'false')+(can?'':' · BLOCKED');
  document.getElementById('gateReason').textContent = 'reason = '+reason+(skip?(' · pending_skip = '+skip):'');
  document.getElementById('gateNeed').textContent = 'margin_need ≈ '+(need==null?'n/a (no pending setup)':('$'+money(need)))+' (this setup 2% / actual stop / 3×)';
  document.getElementById('gateAvail').textContent = 'avail = '+(avail==null?'n/a':('$'+money(avail)))+' · equity = '+(beq==null?'n/a':('$'+money(beq)))+' · floor = $1,000';
  const smoke=document.getElementById('gateSmoke');
  if(smoke){
    smoke.textContent = '1ctr ~$'+(book.min_1ctr_notional||7.7)+' venue-ok · Trader forbids smoke / margin-cap';
  }
  if(msg){
    msg.textContent = can
      ? 'Armed awaiting signal (equity ≥ $1000). H8b 2% / lev≤3× / ccxt only. Tight 0.4% setups skip that signal only.'
      : (ready.reason==='watch_only_no_balance'
          ? 'Watch/arm — no live balance in this process. Mac runner sizes off fetch_balance.'
          : (book.note||'Live entries need fetch_balance equity ≥ $1000.'));
  }
}
const _renderPaper = render;
render = function(d){ _renderPaper(d); renderLive(d); };
document.getElementById('btnLiveArm').onclick = async ()=>{
  document.getElementById('liveMsg').textContent='Arming H8b live watch…';
  const j=await post('/api/live/start');
  document.getElementById('liveMsg').textContent = j.note||j.error||'Armed';
  tick();
};
document.getElementById('btnLivePause').onclick = async ()=>{
  const j=await post('/api/live/pause');
  document.getElementById('liveMsg').textContent = j.note||'Paused';
  tick();
};
document.getElementById('btnLiveResume').onclick = async ()=>{
  const j=await post('/api/live/resume');
  document.getElementById('liveMsg').textContent = j.note||'Resumed';
  tick();
};
document.getElementById('btnLiveFlatten').onclick = async ()=>{
  if(!confirm('Flatten LIVE H8b on MEXC (cancel + reduce-only close)? Withdraw never.')) return;
  const j=await post('/api/live/flatten');
  document.getElementById('liveMsg').textContent = j.reason||j.note||'Flatten requested';
  tick();
};
tick(); setInterval(tick, 2000);
</script>
</body>
</html>
"""


_LIVE_ONLY_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>H8b Live</title>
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
  .badge.h8b { background:#1b2f1f; color:#9be7a8; border-color:#2f6b3a; }
  .badge.live { background:#12344a; color:var(--good); border-color:#2f6b3a; }
  .badge.lock { background:#3a2f12; color:var(--lock); border-color:#7a5b16; }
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
  .empty { color:var(--muted); padding:6px 0; }
  .row { display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin:16px 0 4px; }
  button {
    appearance:none; border:0; border-radius:12px; padding:12px 16px;
    background:#1f6feb; color:white; font-weight:750; font-size:15px; cursor:pointer;
  }
  @media (max-width: 640px) {
    .equity { font-size:42px; }
    .today { font-size:24px; }
    .row button { width:100%; }
    .wrap { padding:16px 12px 36px; }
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
  .hint { color:var(--muted); font-size:13px; }
  .liveRunning { display:none; color:var(--muted); font-weight:750; font-size:15px; }
  .banner {
    display:none; margin-bottom:14px; padding:12px 14px; border-radius:12px;
    background:#3a2f12; color:var(--lock); border:1px solid #7a5b16; font-weight:650;
  }
  footer { margin-top:20px; color:var(--muted); font-size:12px; }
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
</style>
</head>
<body>
<div class="wrap">
  <div class="badges">
    <span class="badge h8b">H8b</span>
    <span class="badge live">LIVE</span>
    <span class="badge lock" id="lockBadge" style="display:none">Locked</span>
  </div>

  <div class="banner" id="pausedBanner">Paused — new trades are stopped</div>

  <div class="hero">
    <div class="label">Account value</div>
    <div class="equity" id="equity">—</div>
    <div class="label">Profit today</div>
    <div class="today" id="profit">—</div>
    <div class="hint" id="statusLine" style="margin-top:12px">Live · waiting for next trade</div>
    <div class="hint" id="audioHint" style="margin-top:8px">Tap once to hear fills</div>
  </div>

  <div class="card controls">
    <div class="row">
      <button id="btnStart" type="button">Start live</button>
      <span class="liveRunning" id="liveRunning">Live running</span>
      <button id="btnPause" type="button" class="big pause">Pause</button>
      <button id="btnFlatten" type="button" class="big panic">Flatten</button>
      <button id="btnResume" type="button" class="ghost">Resume</button>
    </div>
    <div class="hint" id="msg">Updates every few seconds</div>
  </div>

  <div class="card">
    <h2>Open trades</h2>
    <div class="tapHint">Tap a trade to open its candle chart</div>
    <div id="opens"><div class="empty">None right now</div></div>
  </div>

  <div class="card">
    <h2>Account over time</h2>
    <div class="tapHint">Account value ($) by day</div>
    <canvas id="curve" height="220"></canvas>
  </div>

  <div class="card">
    <h2 id="fillsTitle">Recent fills</h2>
    <div class="tapHint">Tap a fill for entry and exit</div>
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
          <div class="label" id="chartKind">Live trade</div>
          <h2 id="chartTitle">—</h2>
        </div>
        <button id="chartClose" type="button" class="ghost">Close chart</button>
      </div>
      <div class="chartPnl" id="chartPnl">—</div>
      <div class="chartMeta" id="chartMeta">—</div>
      <div id="chartBox"></div>
      <div class="hint" id="chartSource">Public 5-minute candles</div>
      <div class="row" id="chartExitRow" style="margin:8px 0 0">
        <button id="chartExit" type="button" disabled>Exit this trade</button>
        <span class="hint" id="chartExitHint">Already closed</span>
      </div>
    </div>
  </div>

  <footer>H8b live · money never leaves the exchange</footer>
</div>
<script src="https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js"></script>
<script>
function money(n){
  if(n==null||Number.isNaN(n)) return '—';
  return Number(n).toLocaleString(undefined,{minimumFractionDigits:2, maximumFractionDigits:2});
}
function cls(n){ return n>0?'good':(n<0?'bad':''); }
function sideLabel(s){
  s=String(s==null?'':s).toLowerCase().trim();
  if(s==='1'||s==='4'||s==='buy'||s==='long'||s==='open_long'||s==='openlong'||s==='close_long'||s==='closelong') return 'Buy';
  if(s==='2'||s==='3'||s==='sell'||s==='short'||s==='open_short'||s==='openshort'||s==='close_short'||s==='closeshort') return 'Sell';
  return '—';
}
function humanStatus(d){
  if(d.paused) return 'Paused';
  const opens=d.open_trades||[];
  if(opens.length) return 'In a trade';
  if(d.running||d.want_running) return 'Live · waiting for next trade';
  return 'Live · stopped';
}
let fillAudioCtx=null;
let fillAudioArmed=false;
let seenFillKeys=null;
function classifyFillKind(f){
  if(!f) return 'entry';
  if(f.fill_kind==='exit'||f.kind==='exit') return 'exit';
  if(f.fill_kind==='entry'||f.kind==='entry') return 'entry';
  const flag=v=>{
    if(v===true||v===1) return true;
    const s=String(v==null?'':v).toLowerCase().trim();
    return s==='1'||s==='true'||s==='yes'||s==='close'||s==='exit'||s==='flatten';
  };
  if(flag(f.reduce_only)||flag(f.is_close)) return 'exit';
  const close=f.close;
  if(close===true) return 'exit';
  if(typeof close==='string' && flag(close)) return 'exit';
  const comment=String(f.comment||f.remark||f.note||'').toLowerCase();
  if(comment && /flatten|close|exit|reduce-only|reduce_only|reduce only/.test(comment)) return 'exit';
  const side=String(f.raw_side!=null&&f.raw_side!==''?f.raw_side:f.side||'').toLowerCase().trim();
  if(side==='2'||side==='4'||side==='close'||side==='close_long'||side==='closelong'||side==='close_short'||side==='closeshort'||side==='exit'||side==='flatten') return 'exit';
  const ex=f.exit;
  if(typeof ex==='string' && (ex.toLowerCase()==='exit'||ex.toLowerCase()==='close'||ex.toLowerCase()==='flatten')) return 'exit';
  return 'entry';
}
function fillStableKey(f){
  if(f&&f.id!=null&&String(f.id)!=='') return 'id:'+f.id;
  return [f&&f.symbol||'', f&&f.side||'', f&&(f.closed_at||f.opened_at)||'', f&&f.entry!=null?f.entry:'', f&&f.exit!=null?f.exit:'', f&&f.pnl!=null?f.pnl:''].join('|');
}
function newFillsSince(fills, seen){
  const rows=fills||[];
  const keys=rows.map(fillStableKey);
  if(seen==null){
    return {fresh:[], seen:new Set(keys)};
  }
  const fresh=rows.filter((f,i)=>!seen.has(keys[i]));
  const next=new Set(seen);
  keys.forEach(k=>next.add(k));
  if(next.size>400){
    return {fresh, seen:new Set(Array.from(next).slice(-200))};
  }
  return {fresh, seen:next};
}
function unlockFillAudio(){
  const AC=window.AudioContext||window.webkitAudioContext;
  if(!AC) return;
  if(!fillAudioCtx) fillAudioCtx=new AC();
  if(fillAudioCtx.state==='suspended') fillAudioCtx.resume();
  fillAudioArmed=true;
  const hint=document.getElementById('audioHint');
  if(hint) hint.style.display='none';
}
function canPlayFillSound(){
  if(!fillAudioArmed||!fillAudioCtx) return false;
  if(document.hidden) return false;
  if(fillAudioCtx.state!=='running') return false;
  return true;
}
function playEntryChime(){
  if(!canPlayFillSound()) return;
  const ctx=fillAudioCtx;
  const ding=(freq, start, dur, type, gain)=>{
    const o=ctx.createOscillator();
    const g=ctx.createGain();
    o.type=type;
    o.frequency.setValueAtTime(freq, ctx.currentTime+start);
    g.gain.setValueAtTime(0.0001, ctx.currentTime+start);
    g.gain.exponentialRampToValueAtTime(gain, ctx.currentTime+start+0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime+start+dur);
    o.connect(g); g.connect(ctx.destination);
    o.start(ctx.currentTime+start);
    o.stop(ctx.currentTime+start+dur+0.02);
  };
  ding(1318.5, 0, 0.09, 'triangle', 0.12);
  ding(1760, 0.07, 0.16, 'triangle', 0.14);
  ding(2093, 0.12, 0.10, 'square', 0.035);
}
function playExitSwoosh(){
  if(!canPlayFillSound()) return;
  const ctx=fillAudioCtx;
  const dur=0.38;
  const n=Math.floor(ctx.sampleRate*dur);
  const buf=ctx.createBuffer(1, n, ctx.sampleRate);
  const data=buf.getChannelData(0);
  for(let i=0;i<n;i++) data[i]=(Math.random()*2-1)*(1-i/n);
  const src=ctx.createBufferSource();
  src.buffer=buf;
  const filter=ctx.createBiquadFilter();
  filter.type='bandpass';
  filter.Q.value=0.85;
  filter.frequency.setValueAtTime(2400, ctx.currentTime);
  filter.frequency.exponentialRampToValueAtTime(280, ctx.currentTime+dur);
  const g=ctx.createGain();
  g.gain.setValueAtTime(0.0001, ctx.currentTime);
  g.gain.exponentialRampToValueAtTime(0.16, ctx.currentTime+0.03);
  g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime+dur);
  src.connect(filter); filter.connect(g); g.connect(ctx.destination);
  src.start();
}
function noticeFills(fills){
  const out=newFillsSince(fills||[], seenFillKeys);
  seenFillKeys=out.seen;
  if(!out.fresh.length) return;
  out.fresh.forEach((f,i)=>{
    const kind=f.fill_kind||classifyFillKind(f);
    setTimeout(()=>{
      if(kind==='exit') playExitSwoosh();
      else playEntryChime();
    }, i*220);
  });
}
function asCurvePts(raw, lastTs){
  if(!raw||!raw.length) return [];
  const end = Date.parse(lastTs||'') || Date.now();
  return raw.map((p,i)=>{
    if(typeof p==='number'){
      return {t: end - (raw.length-1-i)*15000, equity:Number(p)};
    }
    let t;
    if(typeof p.t==='number'){
      t = p.t < 1e11 ? p.t*1000 : p.t;
    } else {
      t=Date.parse(p.t||'') || (end - (raw.length-1-i)*15000);
    }
    return {t, equity:Number(p.equity)};
  }).filter(p=>!Number.isNaN(p.equity));
}
function axisDate(ms, spanMs){
  const d=new Date(ms);
  if(Number.isNaN(d.getTime())) return '';
  if(spanMs < 2*86400000) return d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  return d.toLocaleDateString(undefined,{month:'short',day:'numeric'});
}
function drawCurve(raw, lastTs){
  const c=document.getElementById('curve');
  const dpr=window.devicePixelRatio||1;
  const w=c.clientWidth, h=220;
  c.width=w*dpr; c.height=h*dpr;
  const ctx=c.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  const pts=asCurvePts(raw, lastTs);
  const padL=58, padR=12, padT=18, padB=34;
  ctx.fillStyle='#9aa8c0'; ctx.font='12px sans-serif';
  ctx.fillText('Account value ($)', 8, 12);
  if(!pts.length){
    ctx.font='14px sans-serif';
    ctx.fillText('Waiting for the first live numbers', padL, 48);
    return;
  }
  if(pts.length===1){
    const v=pts[0].equity;
    const y=padT + (h-padT-padB)/2;
    ctx.strokeStyle='#243352'; ctx.lineWidth=1;
    ctx.beginPath(); ctx.moveTo(padL,y); ctx.lineTo(w-padR,y); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(padL, padT); ctx.lineTo(padL, h-padB); ctx.lineTo(w-padR, h-padB); ctx.stroke();
    ctx.strokeStyle='#5ec8ff'; ctx.lineWidth=2.5;
    ctx.beginPath(); ctx.moveTo(padL,y); ctx.lineTo(w-padR,y); ctx.stroke();
    ctx.fillStyle='#9aa8c0'; ctx.font='11px sans-serif';
    ctx.fillText('$'+money(v), 4, y+4);
    ctx.fillText(axisDate(pts[0].t, 1), padL, h-12);
    ctx.fillStyle='#f2f6fc'; ctx.font='13px sans-serif';
    ctx.fillText('$'+money(v)+' now', Math.max(padL+8, w-padR-110), y-8);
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
function syncStart(d){
  const already=!!(d.running||d.want_running);
  const start=document.getElementById('btnStart');
  const running=document.getElementById('liveRunning');
  if(already){
    start.style.display='none';
    start.disabled=true;
    running.style.display='inline';
  } else {
    start.style.display='';
    start.disabled=false;
    running.style.display='none';
  }
  document.getElementById('btnPause').disabled = !already || !!d.paused;
  document.getElementById('btnResume').disabled = !d.paused;
}
function render(d){
  const paused=!!d.paused;
  document.getElementById('pausedBanner').style.display = paused ? 'block' : 'none';
  const lock=document.getElementById('lockBadge');
  lock.style.display = d.live_locked ? 'inline-flex' : 'none';
  syncStart(d);

  document.getElementById('equity').textContent = d.equity==null ? '—' : ('$'+money(d.equity));
  const p=d.profit_today;
  const pel=document.getElementById('profit');
  if(p==null||Number.isNaN(Number(p))){
    pel.textContent='—';
    pel.className='today';
  } else {
    const n=Number(p);
    pel.textContent = (n>0?'+':'')+'$'+money(n);
    pel.className = 'today '+cls(n);
  }
  document.getElementById('statusLine').textContent = humanStatus(d);

  const opens=d.open_trades||[];
  const box=document.getElementById('opens');
  if(!opens.length) box.innerHTML='<div class="empty">None right now</div>';
  else box.innerHTML = opens.map(o=>{
    const up=Number(o.upnl||0);
    const sym=o.symbol||'';
    return `<div class="openRow clickable" data-kind="open" data-symbol="${sym}" data-side="${o.side||''}" role="button" tabindex="0">
      <strong>${sym}</strong> · ${sideLabel(o.side)} · tap for chart<br/>
      Open profit: <span class="${cls(up)}">$${money(up)}</span>
      <button type="button" class="ghost exitOne" data-sym="${sym}" style="margin-left:10px;padding:8px 10px;font-size:13px">Exit this trade</button>
    </div>`;
  }).join('');
  box.querySelectorAll('.exitOne').forEach(btn=>{
    btn.onclick=(ev)=>{ ev.stopPropagation(); flattenOne(btn.getAttribute('data-sym')); };
  });
  box.querySelectorAll('.clickable').forEach(el=>{
    el.onclick=()=>openChart({kind:'open', symbol:el.getAttribute('data-symbol'), side:el.getAttribute('data-side')});
    el.onkeydown=(ev)=>{ if(ev.key==='Enter'||ev.key===' '){ ev.preventDefault(); openChart({kind:'open', symbol:el.getAttribute('data-symbol'), side:el.getAttribute('data-side')}); } };
  });

  const fills=d.recent_fills||[];
  const total=Number(d.fills_total||fills.length);
  const fillsTitle=document.getElementById('fillsTitle');
  if(fillsTitle){
    fillsTitle.textContent =
      'Recent fills · '+total+(total>fills.length?' (showing latest '+fills.length+')':'');
  }
  const tb=document.getElementById('fills');
  if(!fills.length){
    tb.innerHTML='<tr><td colspan="4" class="empty">None yet</td></tr>';
  } else {
    tb.innerHTML = fills.map(f=>{
      const pnl=Number(f.pnl||0);
      const when=(f.closed_at||'').replace('T',' ').slice(0,16);
      const id=f.id!=null?String(f.id):'';
      return `<tr class="clickable" data-kind="closed" data-symbol="${f.symbol||''}" data-id="${id}" data-side="${f.side||''}" data-closed="${f.closed_at||''}" data-opened="${f.opened_at||''}" data-entry="${f.entry??''}" data-exit="${f.exit??''}">
        <td>${when||'—'}</td><td>${f.symbol||''}</td><td>${sideLabel(f.side)}</td>
        <td class="${cls(pnl)}">$${money(pnl)}</td></tr>`;
    }).join('');
    tb.querySelectorAll('.clickable').forEach(el=>{
      el.onclick=()=>openChart({
        kind:'closed',
        symbol:el.getAttribute('data-symbol'),
        id:el.getAttribute('data-id'),
        side:el.getAttribute('data-side'),
        closed_at:el.getAttribute('data-closed'),
        opened_at:el.getAttribute('data-opened'),
        entry:el.getAttribute('data-entry'),
        exit:el.getAttribute('data-exit')
      });
    });
  }
  drawCurve(d.equity_curve||[], d.last_bar_ts||d.last_step_at);
  noticeFills(d.recent_fills||[]);
  let msg='Updated '+new Date().toLocaleTimeString();
  if(d.last_error) msg='Could not refresh — will try again';
  document.getElementById('msg').textContent = msg;
}
let chartWant=null;
let chartApi=null;
let candleSeries=null;
let entryLine=null;
let exitLine=null;
let nowLine=null;
let chartViewKey=null;
let lastChartFetchAt=0;
const CHART_REFRESH_MS=60000;

function chartKey(spec){
  if(!spec) return '';
  return [spec.kind||'', spec.symbol||'', spec.id||'', spec.closed_at||''].join('|');
}

function closeChart(){
  chartWant=null;
  chartViewKey=null;
  lastChartFetchAt=0;
  document.getElementById('chartModal').classList.remove('show');
}
function showChartExit(canExit){
  const btn=document.getElementById('chartExit');
  const hint=document.getElementById('chartExitHint');
  btn.disabled=!canExit;
  hint.textContent = canExit ? 'Closes this live trade only' : 'Already closed';
}
function openChart(spec){
  const switched = chartKey(chartWant) !== chartKey(spec);
  chartWant=spec;
  if(switched){
    chartViewKey=null;
    lastChartFetchAt=0;
  }
  document.getElementById('chartModal').classList.add('show');
  document.getElementById('chartTitle').textContent = (spec.symbol||'')+' · '+sideLabel(spec.side);
  document.getElementById('chartPnl').textContent = 'Loading…';
  document.getElementById('chartMeta').textContent = 'Live trade';
  showChartExit((spec.kind||'')==='open');
  refreshChart({force:true});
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
  let rows=j.candles||[];
  const vf=Number(j.visible_from), vt=Number(j.visible_to);
  if(vf>0 && vt>vf){
    const cut=rows.filter(r=>r.time>=vf && r.time<=vt);
    if(cut.length) rows=cut;
  }
  ctx.clearRect(0,0,w,h);
  if(!rows.length){
    ctx.fillStyle='#9aa8c0'; ctx.font='14px sans-serif';
    ctx.fillText('No candles for this live trade', 8, 28);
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
function applyChartTimeRange(j, resetView, keepRange){
  if(!chartApi) return;
  const ts=chartApi.timeScale();
  if(!resetView && keepRange && keepRange.from!=null && keepRange.to!=null){
    ts.setVisibleRange(keepRange);
    return;
  }
  const from=Number(j.visible_from), to=Number(j.visible_to);
  if(from>0 && to>from){
    ts.setVisibleRange({from:from, to:to});
  } else {
    ts.fitContent();
  }
  if(chartWant) chartViewKey=chartKey(chartWant);
}
function paintChart(j, resetView){
  const box=document.getElementById('chartBox');
  const data=(j.candles||[]).map(r=>({
    time: r.time, open:r.open, high:r.high, low:r.low, close:r.close
  }));
  if(window.LightweightCharts && box){
    const keepRange = (!resetView && chartApi) ? chartApi.timeScale().getVisibleRange() : null;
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
    applyChartTimeRange(j, resetView, keepRange);
  } else {
    chartApi=null; candleSeries=null; entryLine=null; exitLine=null; nowLine=null;
    drawCanvasCandles(j);
  }
}
function fillChartHeader(j){
  const open=j.kind==='open';
  document.getElementById('chartKind').textContent = open ? 'Open live trade' : 'Recent live fill';
  document.getElementById('chartTitle').textContent = (j.symbol||'')+' · '+sideLabel(j.side);
  const pnl=Number(j.pnl||0);
  const pel=document.getElementById('chartPnl');
  pel.textContent = (open?'Open profit ':'Closed profit ')+(pnl>0?'+':'')+'$'+money(pnl);
  pel.className = 'chartPnl '+cls(pnl);
  document.getElementById('chartMeta').textContent = open
    ? ('Entry $'+money(j.entry)+'  ·  Now $'+money(j.current_price)+
       '  ·  Exit mark appears when this trade is closed')
    : ('Entry $'+money(j.entry)+'  ·  Exit $'+money(j.exit));
  document.getElementById('chartSource').textContent = j.source_label||'Public 5-minute candles';
  showChartExit(open);
}
async function refreshChart(opts){
  if(!chartWant) return;
  const force=!!(opts&&opts.force);
  const now=Date.now();
  if(!force && lastChartFetchAt && (now-lastChartFetchAt)<CHART_REFRESH_MS) return;
  lastChartFetchAt=now;
  const resetView = chartViewKey !== chartKey(chartWant);
  const q=new URLSearchParams();
  q.set('kind', chartWant.kind||'open');
  if(chartWant.symbol) q.set('symbol', chartWant.symbol);
  if(chartWant.id) q.set('id', chartWant.id);
  if(chartWant.closed_at) q.set('closed_at', chartWant.closed_at);
  if(chartWant.opened_at) q.set('opened_at', chartWant.opened_at);
  if(chartWant.entry) q.set('entry', chartWant.entry);
  if(chartWant.exit) q.set('exit', chartWant.exit);
  try{
    const r=await fetch(withTok('/api/chart?'+q.toString()));
    const j=await r.json();
    if(j.error){
      document.getElementById('chartPnl').textContent = j.error;
      return;
    }
    fillChartHeader(j);
    paintChart(j, resetView);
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
async function exitFromChart(){
  const spec=chartWant;
  if(!spec || spec.kind!=='open' || !spec.symbol) return;
  if(!confirm('Close this live trade ('+spec.symbol+') now? This never sends money off the exchange.')) return;
  const btn=document.getElementById('chartExit');
  btn.disabled=true;
  try{
    await post('/api/live/flatten',{symbol:spec.symbol});
    document.getElementById('msg').textContent = 'Flatten requested';
    chartWant={kind:'closed', symbol:spec.symbol};
    showChartExit(false);
    await tick();
    refreshChart({force:true});
  }finally{
    btn.disabled=false;
  }
}
document.getElementById('chartExit').onclick = exitFromChart;
async function tick(){
  try{
    const r=await fetch(withTok('/api/snapshot')); render(await r.json());
  }catch(e){ document.getElementById('msg').textContent='Waiting for server…'; }
}
const _tok = new URLSearchParams(location.search).get('token')||'';
function withTok(url){
  if(!_tok) return url;
  return url + (url.indexOf('?')>=0?'&':'?') + 'token='+encodeURIComponent(_tok);
}
async function post(url, body){
  const headers={'Content-Type':'application/json'};
  if(_tok) headers['X-Dashboard-Token']=_tok;
  const r=await fetch(withTok(url),{method:'POST', headers, body: body?JSON.stringify(body):'{}'});
  return r.json();
}
document.getElementById('btnStart').onclick = async ()=>{
  document.getElementById('msg').textContent='Starting…';
  const j=await post('/api/live/start');
  document.getElementById('msg').textContent = j.ok===false ? 'Could not start' : 'Live running';
  tick();
};
document.getElementById('btnPause').onclick = async ()=>{
  await post('/api/live/pause');
  document.getElementById('msg').textContent = 'Paused';
  tick();
};
document.getElementById('btnResume').onclick = async ()=>{
  await post('/api/live/resume');
  document.getElementById('msg').textContent = 'Resumed';
  tick();
};
document.getElementById('btnFlatten').onclick = async ()=>{
  if(!confirm('Close the live trade now? This never sends money off the exchange.')) return;
  await post('/api/live/flatten');
  document.getElementById('msg').textContent = 'Flatten requested';
  tick();
};
async function flattenOne(sym){
  if(!confirm('Close this live trade ('+sym+') now? This never sends money off the exchange.')) return;
  await post('/api/live/flatten',{symbol:sym});
  document.getElementById('msg').textContent = 'Flatten requested';
  tick();
}
function armFillAudioFromGesture(){
  unlockFillAudio();
}
['pointerdown','touchstart','click'].forEach(ev=>{
  document.addEventListener(ev, armFillAudioFromGesture, {passive:true});
});
tick(); setInterval(tick, 2000);
setInterval(function(){ if(chartWant) refreshChart(); }, CHART_REFRESH_MS);
</script>
</body>
</html>
"""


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
        if is_public_probe(self.path) or path == "/healthz":
            raw = json.dumps({"ok": True, "service": "h8b"}).encode("utf-8")
            self._send(200, raw, "application/json")
            return
        if not token_ok(self.path, dict(self.headers)):
            self._send(401, b'{"error":"dashboard token required"}', "application/json")
            return
        if path in ("/", "/index.html"):
            page = _LIVE_ONLY_HTML if _live_only_mode() else _INDEX_HTML
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/snapshot":
            try:
                raw = json.dumps(_snapshot(), default=str).encode("utf-8")
                self._send(200, raw, "application/json")
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/live/snapshot":
            try:
                snap = _live_only_snapshot() if _live_only_mode() else _live_snapshot()
                raw = json.dumps(snap, default=str).encode("utf-8")
                self._send(200, raw, "application/json")
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/health":
            from crypto_perp_bot.live.caps import computed_book_flag

            live_only = _live_only_mode()
            raw = json.dumps(
                {
                    "ok": True,
                    "paper": not live_only,
                    "live_only": live_only,
                    "strategy": "H8b",
                    "live_watch": True,
                    "computed_book": computed_book_flag(),
                },
                default=str,
            ).encode("utf-8")
            self._send(200, raw, "application/json")
            return
        if path == "/api/chart":
            try:
                qs = parse_qs(urlparse(self.path).query)
                args = parse_chart_query(qs)
                if _live_only_mode():
                    snap = _live_only_snapshot()
                    payload = build_live_chart_payload(
                        open_trades=snap.get("open_trades") or [],
                        recent_fills=snap.get("recent_fills") or [],
                        symbol=args["symbol"],
                        kind=args["kind"],
                        trade_id=args["trade_id"],
                        closed_at=args["closed_at"],
                        entry=args.get("entry"),
                        exit_px=args.get("exit"),
                        opened_at=args.get("opened_at"),
                    )
                else:
                    tid = args["trade_id"]
                    if tid is not None and not isinstance(tid, int):
                        try:
                            tid = int(tid)
                        except (TypeError, ValueError):
                            tid = None
                    payload = build_chart_payload(
                        _session().bot,
                        symbol=args["symbol"],
                        kind=args["kind"],
                        trade_id=tid,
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
        if not token_ok(self.path, dict(self.headers)):
            self._send(401, b'{"error":"dashboard token required"}', "application/json")
            return
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b"{}"
        if _live_only_mode() and path in _PAPER_POST_PATHS:
            self._send(
                404,
                b'{"error":"paper disabled (live-only dashboard)"}',
                "application/json",
            )
            return
        try:
            body = json.loads(raw_body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {}
        try:
            if path in ("/api/start-h8b", "/api/seed-demo"):
                out = start_h8b_paper()
            elif path == "/api/pause":
                out = pause_trading()
            elif path == "/api/resume":
                out = resume_trading()
            elif path == "/api/exit":
                sym = (body.get("symbol") or "").strip() or None
                out = exit_position(sym)
            elif path == "/api/live/start":
                out = start_h8b_live()
            elif path == "/api/live/pause":
                out = pause_h8b_live()
            elif path == "/api/live/resume":
                out = resume_h8b_live()
            elif path == "/api/live/flatten":
                sym = (body.get("symbol") or "").strip() or None
                out = flatten_h8b_live(sym)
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
    auto_seed_if_empty: bool = False,
    include_live: bool = False,
    live_session: Any = None,
    live_only: bool | None = None,
) -> None:
    global _INCLUDE_LIVE, _LIVE_SESSION, _LIVE_ONLY
    if live_only is None:
        live_only = dashboard_live_only()
    _LIVE_ONLY = bool(live_only)
    _INCLUDE_LIVE = bool(include_live) or _LIVE_ONLY
    if live_session is not None:
        _LIVE_SESSION = live_session
        _INCLUDE_LIVE = True
    if not _INCLUDE_LIVE and not _LIVE_ONLY:
        os.environ.setdefault("EXECUTION_MODE", "paper")
    assert_dashboard_token()
    session = None
    if not _LIVE_ONLY:
        session = get_session()
        if session.want_running:
            session.start()
            print("Resumed H8b paper loop (persisted session).")
    if _INCLUDE_LIVE:
        live = _live_session()
        if live.want_running and not live.loop_running:
            live.start()
            print("Resumed H8b live loop (entries still gated).")
    _ = auto_seed_if_empty

    httpd = ThreadingHTTPServer((host, port), _Handler)
    token = configured_token()
    urls = dashboard_urls(host, port, token)
    public = [u for u in urls if not u.startswith("http://127.0.0.1")]
    print(f"Open locally: {urls[0]}")
    if public:
        print("Phone / VPS public URL (bookmark with token):")
        for u in public:
            print(f"  {u}")
        if host in ("0.0.0.0", "::"):
            print("Firewall: allow only Caddy/Tunnel in. Do not publish 8787 to the world.")
    if _LIVE_ONLY:
        print("H8b · live-only phone UI · withdraw never · Ctrl+C to stop")
    else:
        print("H8b · paper + live watch · equity floor $1000 · withdraw never · Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.35, partial(webbrowser.open, urls[0])).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if session is not None:
            session.persist_session()
            session.stop_loop()
        if _INCLUDE_LIVE:
            try:
                live = _live_session()
                live.persist_session()
                live.stop_loop()
            except Exception:
                pass
        httpd.server_close()


if __name__ == "__main__":
    run_dashboard()
