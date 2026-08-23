# H8b live — Pedro overnight on Mac (fallback)

**Preferred always-on** is a VPS: [always-on-vps.md](always-on-vps.md) (DigitalOcean Toronto / Hetzner / Fly + Docker + Caddy or Cloudflare Tunnel). Use this Mac path when the VPS is not ready. **Do not** run Mac `--live-orders` and the VPS stack at the same time.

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

- Dashboard on the Mac: **http://127.0.0.1:8787** (combined paper + live; set `DASHBOARD_LIVE_ONLY=1` only if you want the phone-style live page with tap-to-chart)
- Phone (same Wi‑Fi): the start script prints `http://<mac-lan-ip>:8787/` — bookmark that. Allow Python incoming TCP 8787 in the Mac firewall if the phone cannot connect.
- Optional: set `DASHBOARD_TOKEN=...` in `.env` and open `http://<ip>:8787/?token=...` so flatten is not open on the LAN.
- **Arm H8b live watch** starts the loop if it is not already running.
- Deposit cleared (reported **$1076.30** equity / avail, flat). Live entries unlock when `fetch_balance` equity ≥ **$1000**.
- Dashboard `can_enter` can be **true** on the Mac runner after you pull/restart (cloud has no keys — stays watch).
- Tight 0.4% stops that need more than avail at 3× now **size down** (`sized_to_avail_margin`, effective risk &lt;2%). Skip only if stop &lt;0.4% or min venue size cannot fit. Not a global `defer_until_topup`. No 1-contract smoke.
- Do **not** pass `--allow-smoke-1-contract` unless you explicitly ask.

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

## Deposit cleared — pull / restart on the Mac

Reported MEXC: **equity=$1076.30 avail=$1076.30 flat**. Size off `fetch_balance` (do not hard-code).

```bash
cd crypto-perp-bot
git fetch origin && git checkout cursor/h8b-live-ccxt-5fb0 && git pull
source .venv/bin/activate
pip install -e .
# stop the old runner (Ctrl+C), then:
caffeinate -dims ./scripts/run_h8b_live.sh
# confirm:
perp-bot live status
```

`can_enter` should be **true** · `reason=armed_awaiting_signal` when the Mac process sees equity ≥ $1000. `computed_book` must show that live equity (not $76). A tight 0.4% pending setup that does not fit full 2% prints `sized_to_avail_margin` and will enter undersized — the account stays unlocked. Cloud agents never place live orders (no secrets).

## Sleep / reboot

`caffeinate -dims` keeps the Mac awake while the script runs. After a reboot, start the same command again. SQLite stores pending/halt; the loop arms on the latest closed 5m and waits for the next bar (no historical replay).
