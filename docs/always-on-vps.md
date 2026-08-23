# Always-on H8b — VPS (preferred)

Run **H8b `signal_15m_maker`** 24/7 on a small Linux box. The Mac overnight path is the **fallback** when you do not have a VPS yet — see [H8b-LIVE-MAC.md](H8b-LIVE-MAC.md).

Cloud agents still have **no keys**. This repo ships the package only. You paste secrets on the VPS into `.env` (gitignored).

**LIVE CAPS** (do not violate): `ccxt.mexc` swap · H8b `signal_15m_maker` · BTCUSDT · prefer full 2% · undersize-to-fit if that margin &gt; avail (Pedro unlocked) · lev ≤3× isolated · fees 6/8 · daily −3% · max 1/UTC day · withdraw never. Details: [H8b-LIVE-CAPS.md](H8b-LIVE-CAPS.md).

## What you get

| Piece | Role |
|--------|------|
| `Dockerfile` + `scripts/vps-entrypoint.sh` | H8b live loop + dashboard on `:8787` inside the container |
| `docker-compose.yml` | Persist SQLite on a volume; restart unless stopped |
| Caddy (`--profile caddy`) | Public HTTPS on 80/443 (DigitalOcean / Hetzner + your domain) |
| Cloudflare Tunnel (`--profile tunnel`) | Public URL with **no open 80/443** |
| `fly.toml` | Fly Machines in **yyz** (Toronto) — Fly terminates TLS, no Caddy |
| `DASHBOARD_TOKEN` | Required on VPS. Bookmark `https://your.host/?token=…` |

Do **not** publish port `8787` on the public NIC. Compose binds it to `127.0.0.1` only (debug). Phones use Caddy, the tunnel, or Fly.

The phone HTTPS URL is **live-only** (`DASHBOARD_LIVE_ONLY=1`): live MEXC equity and trades, no paper chrome. Tap an open trade or a recent fill to open the candle chart (entry + exit marks).

## One-time on the VPS

Trade-only MEXC key. **Withdrawals OFF.** Isolated USDT-M. Do not run a second live process on the Mac at the same time (double-arm).

```bash
git clone https://github.com/Neoski29/crypto-perp-bot.git && cd crypto-perp-bot
git checkout cursor/h8b-live-ccxt-5fb0   # PR#11 branch — or main after merge
cp .env.example .env
nano .env
```

Set **real values only in `.env`** (never commit, never put them in Dockerfile / compose / Caddyfile / `fly.toml`):

```
EXECUTION_MODE=live
MEXC_API_KEY=...
MEXC_API_SECRET=...
DASHBOARD_TOKEN=...          # long random string; required
REQUIRE_DASHBOARD_TOKEN=1
DASHBOARD_LIVE_ONLY=1        # phone URL: live UI only (no paper)
DB_PATH=/data/bot.db
DASHBOARD_PUBLIC_URL=https://h8b.example.com
H8B_DOMAIN=h8b.example.com   # Caddy profile only
CADDY_EMAIL=you@example.com  # Let's Encrypt contact; Caddy profile only
# CLOUDFLARE_TUNNEL_TOKEN=   # tunnel profile only
```

Generate a token (do not reuse API keys):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Install Docker Engine + Compose plugin from Docker’s docs, then pick **one** front door below.

### Caddy (domain + Let’s Encrypt)

Point an A/AAAA record at the VPS. Open **22 / 80 / 443** only.

```bash
docker compose --profile caddy up -d --build
docker compose --profile caddy ps
curl -sS https://h8b.example.com/healthz
```

Bookmark **`https://h8b.example.com/?token=YOUR_DASHBOARD_TOKEN`**. Flatten / pause / resume live on that page.

### Cloudflare Tunnel (no open web ports)

Create a tunnel in Zero Trust → Networks → Tunnels. Public hostname → `http://h8b:8787` (or `http://127.0.0.1:8787` if you run `cloudflared` on the host). Put the **tunnel token** in `.env` as `CLOUDFLARE_TUNNEL_TOKEN`. Leave 80/443 closed.

```bash
docker compose --profile tunnel up -d --build
```

`deploy/cloudflared.yml.example` is a named-tunnel sketch only. Prefer the token env var so credentials stay off disk in git.

### Health + token

- `GET /healthz` — public, `{ok, service}`. Used by Docker / Caddy / Fly. No account data.
- Everything else (UI, snapshot, flatten) needs `?token=` or header `X-Dashboard-Token`.
- Missing token on the VPS → container **refuses to start**.

## DigitalOcean — Toronto (`tor1`)

1. Create a Droplet: **Ubuntu 24.04**, region **Toronto (`tor1`)**, 1 vCPU / 1 GB is enough (2 GB if you want headroom).
2. SSH keys only. Enable the firewall: allow 22, plus 80/443 if you use Caddy.
3. Install Docker, clone the branch, write `.env`, `docker compose --profile caddy up -d --build` (or `--profile tunnel`).
4. DNS: A record → droplet IPv4 (and AAAA if you use IPv6).

Toronto keeps the box in the same region as a typical CA/US-east phone check. MEXC is still remote; this is about the bot staying up, not colo.

## Hetzner

Hetzner has **no Toronto region**. Closest usual picks:

- **Ashburn, VA (`ash`)** — lower RTT to North America
- **Falkenstein / Nuremberg / Helsinki** — EU

Create a CX22 (or CAX11 ARM) Ubuntu box, same Docker + `.env` + compose steps as DigitalOcean. Firewall (Hetzner Cloud Firewall or `ufw`): 22, and 80/443 only for Caddy.

## Fly.io — Toronto (`yyz`)

Fly terminates HTTPS. You do **not** run Caddy or cloudflared here.

```bash
# on your laptop (flyctl), after `fly auth login`
fly launch --no-deploy --copy-config --name YOUR-APP --region yyz
fly volumes create h8b_data --region yyz --size 1
fly secrets set EXECUTION_MODE=live \
  MEXC_API_KEY='...' MEXC_API_SECRET='...' \
  DASHBOARD_TOKEN='...' \
  DASHBOARD_PUBLIC_URL='https://YOUR-APP.fly.dev'
fly deploy
fly status
curl -sS https://YOUR-APP.fly.dev/healthz
```

`fly.toml` pins `primary_region = "yyz"`, `min_machines_running = 1`, `auto_stop_machines = "off"`, and a volume at `/data` for SQLite. Change `app = "h8b-live"` to **your** app name before the first launch if that name is taken.

Never put secrets in `fly.toml`. Rotate via `fly secrets set`.

## Day-2

```bash
# status (from the VPS, uses the same .env)
docker compose exec h8b perp-bot live status

# logs
docker compose logs -f h8b

# pull this dashboard branch / later main
git fetch origin && git pull
# Toronto VPS: rebuild so the phone URL gets tap-to-chart
docker compose --profile caddy up -d --build   # or --profile tunnel

# kill switches — same as Mac
docker compose exec h8b perp-bot live pause
docker compose exec h8b perp-bot live resume
docker compose exec h8b perp-bot live flatten
```

Dashboard buttons do the same. **Transfer / withdraw stays disabled.**

SQLite lives on the `h8b-data` volume (`/data/bot.db`). Destroying the volume wipes halt / pending / paper book.

## Mac fallback

If the VPS is not ready (or Fly/DO is down), run overnight on the Mac:

```bash
caffeinate -dims ./scripts/run_h8b_live.sh
```

Full steps: [H8b-LIVE-MAC.md](H8b-LIVE-MAC.md).

Rules when falling back:

1. **One live `create_order` process.** Stop the VPS stack (`docker compose down` or `fly scale count 0`) before arming the Mac, and stop the Mac before bringing the VPS back.
2. Token is **optional** on the Mac LAN. On the VPS it is **required**.
3. Same caps, same trade-only key, same `$1000` equity floor.
4. After a Mac reboot you must start `caffeinate` again. The VPS restarts the container on boot (`restart: unless-stopped`).

## Do not

- Commit `.env`, tunnel tokens, or MEXC keys
- Expose `8787` on `0.0.0.0` / a public firewall
- Enable withdrawals on the API key
- Run 1-contract smoke unless you explicitly pass `--allow-smoke-1-contract` (undersize-to-fit is unlocked; smoke is not)
- Run Cloud agent / CI with live keys (they must stay empty)
