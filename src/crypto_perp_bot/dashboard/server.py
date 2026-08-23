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
from urllib.parse import urlparse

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
    return {
        "paper": False,
        "live_only": True,
        "live_locked": bool(locked),
        "strategy": extra.get("strategy") or "H8b",
        "equity": None if equity is None else round(float(equity), 2),
        "day_start": None if day_start is None else round(float(day_start), 2),
        "profit_today": None if profit is None else round(float(profit), 2),
        "open_trades": opens,
        "recent_fills": extra.get("recent_fills") or [],
        "equity_curve": extra.get("equity_curve") or [],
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


def flatten_h8b_live() -> dict[str, Any]:
    return _live_session().flatten("dashboard flatten")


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
  s=(s||'').toLowerCase();
  if(s==='long') return 'Buy';
  if(s==='short') return 'Sell';
  return s||'—';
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
  button:hover { filter:brightness(1.06); }
  button.ghost { background:#243352; color:var(--fg); }
  button:disabled { opacity:.4; cursor:not-allowed; }
  .hint { color:var(--muted); font-size:13px; }
  .liveRunning { display:none; color:var(--muted); font-weight:750; font-size:15px; }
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
  </div>

  <div class="card">
    <h2>Open trades</h2>
    <div id="opens"><div class="empty">None right now</div></div>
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
    <button id="btnStart" type="button">Start live</button>
    <span class="liveRunning" id="liveRunning">Live running</span>
    <button id="btnPause" type="button" class="ghost">Pause</button>
    <button id="btnResume" type="button" class="ghost">Resume</button>
    <button id="btnFlatten" type="button" class="ghost">Flatten</button>
    <span class="hint" id="msg">Updates every few seconds</span>
  </div>

  <footer>H8b live · money never leaves the exchange</footer>
</div>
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
function humanStatus(d){
  if(d.paused) return 'Paused';
  const opens=d.open_trades||[];
  if(opens.length) return 'In a trade';
  if(d.running||d.want_running) return 'Live · waiting for next trade';
  return 'Live · stopped';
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
    ctx.fillText('Waiting for the first live numbers', 8, 28);
    return;
  }
  const min=Math.min(...pts), max=Math.max(...pts), pad=10;
  const sx=i=> pad + (i/(pts.length-1))*(w-pad*2);
  const sy=v=> h-pad - ((v-min)/Math.max(max-min,1e-9))*(h-pad*2);
  ctx.strokeStyle='#2fdd9a'; ctx.lineWidth=2.5; ctx.beginPath();
  pts.forEach((v,i)=>{ const x=sx(i), y=sy(v); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  ctx.stroke();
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
    return `<div style="padding:10px 0;border-top:1px solid #243352">
      <strong>${sym}</strong> · ${sideLabel(o.side)}<br/>
      Open profit: <span class="${cls(up)}">$${money(up)}</span>
    </div>`;
  }).join('');

  const fills=d.recent_fills||[];
  const tb=document.getElementById('fills');
  if(!fills.length){
    tb.innerHTML='<tr><td colspan="4" class="empty">None yet</td></tr>';
  } else {
    tb.innerHTML = fills.map(f=>{
      const pnl=Number(f.pnl||0);
      const when=(f.closed_at||'').replace('T',' ').slice(0,16);
      return `<tr><td>${when||'—'}</td><td>${f.symbol||''}</td><td>${sideLabel(f.side)}</td>
        <td class="${cls(pnl)}">$${money(pnl)}</td></tr>`;
    }).join('');
  }
  drawCurve(d.equity_curve||[]);
  let msg='Updated '+new Date().toLocaleTimeString();
  if(d.last_error) msg='Could not refresh — will try again';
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
tick(); setInterval(tick, 2000);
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
                out = flatten_h8b_live()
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
