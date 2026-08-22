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
from urllib.parse import urlparse


def _bot():
    os.environ.setdefault("EXECUTION_MODE", "paper")
    from crypto_perp_bot.bot import PerpBot

    return PerpBot()


def _snapshot() -> dict[str, Any]:
    bot = _bot()
    st = bot.status()
    fills = bot.store.list_closed_trades(n=30)
    pnls = bot.store.list_closed_pnls_chrono()
    eq0 = float(bot.settings.paper_equity)
    curve = [eq0]
    for p in pnls:
        curve.append(curve[-1] + float(p))
    if abs(curve[-1] - float(st["equity"])) > 1e-6:
        curve.append(float(st["equity"]))
    day_pnl = float(st["equity"]) - float(st["day_start_equity"])
    return {
        "paper": True,
        "live_locked": True,
        "equity": round(float(st["equity"]), 2),
        "day_start": round(float(st["day_start_equity"]), 2),
        "profit_today": round(day_pnl, 2),
        "open_trades": st.get("open_positions") or [],
        "recent_fills": fills,
        "equity_curve": [round(x, 2) for x in curve[-200:]],
        "halted": bool(st.get("halted")),
        "paused": bool(st.get("halted")),
        "pause_reason": st.get("halt_reason") or "",
        "mode": st.get("execution_mode") or "paper",
        "db_path": str(bot.store.db_path),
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
                "closed_at": (now - timedelta(hours=6 - i)).isoformat(),
                "meta": {"demo": True},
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
        if sym not in bot.matcher.positions:
            continue
        book = bot.feed.snapshot(sym)
        trade = bot._realize_close(sym, book, meta={"reason": "dashboard_exit"})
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
<title>Paper Trading Watch</title>
<style>
  :root {
    --bg:#0b1220; --card:#152035; --line:#243352; --fg:#f2f6fc; --muted:#9aa8c0;
    --good:#2fdd9a; --bad:#ff6b7a; --paper:#5ec8ff; --lock:#ffc857;
  }
  * { box-sizing:border-box; }
  body {
    margin:0; min-height:100vh;
    font:16px/1.4 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    background:radial-gradient(1200px 600px at 10% -10%, #1a2b4a 0%, var(--bg) 55%);
    color:var(--fg);
  }
  .wrap { max-width:920px; margin:0 auto; padding:28px 20px 40px; }
  .badges { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:18px; }
  .badge {
    display:inline-flex; align-items:center; gap:6px;
    padding:6px 12px; border-radius:999px; font-size:13px; font-weight:700;
    letter-spacing:.02em; border:1px solid transparent;
  }
  .badge.paper { background:#12344a; color:var(--paper); border-color:#1f5f82; }
  .badge.lock { background:#3a2f12; color:var(--lock); border-color:#7a5b16; }
  h1 { margin:0 0 6px; font-size:22px; font-weight:700; }
  .sub { color:var(--muted); margin-bottom:22px; font-size:14px; }
  .hero {
    background:var(--card); border:1px solid var(--line); border-radius:18px;
    padding:22px 24px; margin-bottom:16px;
  }
  .label { color:var(--muted); font-size:13px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; }
  .equity { font-size:48px; font-weight:750; font-variant-numeric:tabular-nums; margin:6px 0 10px; letter-spacing:-.02em; }
  .today { font-size:22px; font-weight:700; font-variant-numeric:tabular-nums; }
  .good { color:var(--good); } .bad { color:var(--bad); }
  .grid { display:grid; gap:14px; grid-template-columns:1fr; }
  @media (min-width:720px){ .grid.two { grid-template-columns:1fr 1fr; } }
  .card {
    background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px 18px;
  }
  .card h2 { margin:0 0 12px; font-size:15px; font-weight:700; }
  canvas { width:100%; height:140px; display:block; }
  table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; font-size:14px; }
  th { text-align:left; color:var(--muted); font-weight:600; font-size:12px; padding:0 0 8px; }
  td { padding:8px 0; border-top:1px solid var(--line); }
  .empty { color:var(--muted); padding:8px 0; }
  .bar { display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin:14px 0 8px; }
  button {
    appearance:none; border:0; border-radius:12px; padding:10px 14px;
    background:#1f6feb; color:white; font-weight:700; font-size:14px; cursor:pointer;
  }
  button:hover { filter:brightness(1.08); }
  button.secondary { background:#243352; color:var(--fg); }
  .hint { color:var(--muted); font-size:13px; }
  footer { margin-top:18px; color:var(--muted); font-size:12px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="badges">
    <span class="badge paper" id="modeBadge">PAPER</span>
    <span class="badge lock">LIVE LOCKED</span>
  </div>
  <h1>Paper trading watch</h1>
  <div class="sub">Fake money only. Real live trading stays off.</div>

  <div class="hero">
    <div class="label">Account value</div>
    <div class="equity" id="equity">—</div>
    <div class="label">Profit today</div>
    <div class="today" id="profit">—</div>
  </div>

  <div class="card" style="margin-bottom:14px">
    <h2>Controls</h2>
    <div id="pauseState" class="hint" style="margin-bottom:10px">Status: —</div>
    <div class="bar" style="margin:0">
      <button id="btnPause" type="button">Pause trading</button>
      <button id="btnResume" type="button" class="secondary">Resume trading</button>
      <button id="btnExitAll" type="button" class="secondary">Exit all open trades</button>
      <button id="btnDemo" type="button" class="secondary">Load demo data</button>
    </div>
    <div class="bar" style="margin-top:10px">
      <button type="button" disabled title="Not available in paper" style="opacity:.45;cursor:not-allowed;background:#3a3f4b">Transfer profits to wallet</button>
      <span class="hint">Coming when live is unlocked · not available in paper</span>
    </div>
    <div class="hint" id="msg" style="margin-top:10px">Updates every 2 seconds</div>
  </div>

  <div class="grid two" style="margin-bottom:14px">
    <div class="card">
      <h2>Open trades</h2>
      <div id="opens"><div class="empty">None right now</div></div>
    </div>
    <div class="card">
      <h2>Account over time</h2>
      <canvas id="curve" height="140"></canvas>
    </div>
  </div>

  <div class="card">
    <h2>Recent fills</h2>
    <table>
      <thead><tr><th>When</th><th>Coin</th><th>Side</th><th>Profit</th></tr></thead>
      <tbody id="fills"></tbody>
    </table>
  </div>

  <footer>Paper mode · live trading locked · local only</footer>
</div>
<script>
function money(n){
  if(n==null||Number.isNaN(n)) return '—';
  return Number(n).toLocaleString(undefined,{minimumFractionDigits:2, maximumFractionDigits:2});
}
function cls(n){ return n>0?'good':(n<0?'bad':''); }
function drawCurve(pts){
  const c=document.getElementById('curve');
  const dpr=window.devicePixelRatio||1;
  const w=c.clientWidth, h=140;
  c.width=w*dpr; c.height=h*dpr;
  const ctx=c.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  if(!pts||pts.length<2){
    ctx.fillStyle='#9aa8c0'; ctx.font='13px sans-serif';
    ctx.fillText('No history yet — tap “Load demo data”', 8, 24);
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
  document.getElementById('modeBadge').textContent = (d.mode||'paper').toUpperCase();
  const paused=!!d.paused;
  const ps=document.getElementById('pauseState');
  ps.textContent = paused ? ('Paused — new trades stopped'+(d.pause_reason?(' ('+d.pause_reason+')'):'')) : 'Trading on (paper)';
  ps.style.color = paused ? '#ffc857' : '#9aa8c0';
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
    return `<div style="padding:8px 0;border-top:1px solid #243352">
      <strong>${sym}</strong> · ${o.side||''}<br/>
      <span style="color:#9aa8c0">Entry $${money(o.entry)} · Stop $${money(o.stop)}</span><br/>
      Open profit: <span class="${cls(up)}">$${money(up)}</span><br/>
      <button type="button" class="secondary exitOne" data-sym="${sym}" style="margin-top:8px;padding:8px 10px;font-size:13px">Exit this trade</button>
    </div>`;
  }).join('');
  box.querySelectorAll('.exitOne').forEach(btn=>{
    btn.onclick=()=>exitOne(btn.getAttribute('data-sym'));
  });
  const fills=d.recent_fills||[];
  const tb=document.getElementById('fills');
  if(!fills.length){
    tb.innerHTML='<tr><td colspan="4" class="empty">No fills yet — tap “Load demo data”</td></tr>';
  } else {
    tb.innerHTML = fills.map(f=>{
      const pnl=Number(f.pnl||0);
      const when=(f.closed_at||'').replace('T',' ').slice(0,16);
      return `<tr><td>${when}</td><td>${f.symbol||''}</td><td>${f.side||''}</td>
        <td class="${cls(pnl)}">$${money(pnl)}</td></tr>`;
    }).join('');
  }
  drawCurve(d.equity_curve||[]);
  document.getElementById('msg').textContent = 'Updated '+new Date().toLocaleTimeString();
}
async function tick(){
  try{
    const r=await fetch('/api/snapshot'); render(await r.json());
  }catch(e){ document.getElementById('msg').textContent='Waiting for server…'; }
}
async function post(url, body){
  const r=await fetch(url,{method:'POST', headers:{'Content-Type':'application/json'}, body: body?JSON.stringify(body):'{}'});
  return r.json();
}
document.getElementById('btnDemo').onclick = async ()=>{
  document.getElementById('msg').textContent='Loading demo…';
  const j=await post('/api/seed-demo');
  document.getElementById('msg').textContent = j.note||'Demo loaded';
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
            self._send(200, b'{"ok":true,"paper":true,"live_locked":true}', "application/json")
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
