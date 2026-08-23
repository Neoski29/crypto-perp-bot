# H8b live — Pedro overnight on Mac

Always-on **H8b `signal_15m_maker`** under [LIVE CAPS](H8b-LIVE-CAPS.md).
Cloud does **not** place orders (no keys there).

## One-time

1. Trade-only MEXC API key. **Withdrawals OFF** on the key.
2. Isolated USDT-M. Do not enable other bots.
3. On the Mac:

```bash
git clone https://github.com/Neoski29/crypto-perp-bot.git && cd crypto-perp-bot
git checkout cursor/h8b-live-ccxt-5fb0   # or main after merge
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

4. Edit `.env` (never commit it):

```
EXECUTION_MODE=live
MEXC_API_KEY=...
MEXC_API_SECRET=...
```

If python.org Python fails TLS (`CERTIFICATE_VERIFY_FAILED`):

```bash
export SSL_CERT_FILE="$(python3 -c 'import certifi; print(certifi.where())')"
```

The live broker also sets certifi automatically.

## Overnight start (always-on)

Leave the lid open, plug in power, and disable sleep for this process:

```bash
source .venv/bin/activate
caffeinate -dims ./scripts/run_h8b_live.sh
```

Or equivalently:

```bash
source .venv/bin/activate
set -a && source .env && set +a
perp-bot live start --live-orders --with-dashboard
```

- Dashboard on the Mac: **http://127.0.0.1:8787**
- Phone (same Wi‑Fi): the start script prints `http://<mac-lan-ip>:8787/` — bookmark that. Allow Python incoming TCP 8787 in the Mac firewall if the phone cannot connect.
- Optional: set `DASHBOARD_TOKEN=...` in `.env` and open `http://<ip>:8787/?token=...` so flatten is not open on the LAN.
- **Arm H8b live watch** starts the loop if it is not already running.
- Live card shows `can_enter=false` / `defer_until_topup` / `margin_need≈127` / `avail≈76` until equity ≥ **$1000**.
- After the ~+$1000 top-up **hits the MEXC balance**, the next signal can place a fib618 maker limit if 2% margin still fits at ≤3×.
- Do **not** pass `--allow-smoke-1-contract` unless you explicitly ask for a 1-contract smoke.

Watch-only (no keys / no orders):

```bash
perp-bot live start --watch-only --with-dashboard
perp-bot live status
```

## Kill switches (Mac)

```bash
perp-bot live pause          # no new entries
perp-bot live resume
perp-bot live flatten        # cancel + reduce-only close; halt
```

Same buttons exist on the dashboard live card. **Transfer / withdraw stays disabled.**

## After top-up

1. `perp-bot live status` — equity must show **≥ $1000**. Do not assume $1076.
2. Dashboard `can_enter` flips only after that floor **and** the per-trade 2% margin fits.
3. Tight 0.4% stops can still defer (2% @ 0.4% / 3× needs more isolated margin than equity). Wider H8b fib stops are the ones that can fill.

## Sleep / reboot

`caffeinate -dims` keeps the Mac awake while the script runs. After a reboot, start the same command again. SQLite stores pending/halt; the loop arms on the latest closed 5m and waits for the next bar (no historical replay).
