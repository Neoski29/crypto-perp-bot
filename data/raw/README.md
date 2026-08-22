# Raw historical cache

Full 5m OHLCV + funding JSON caches are gitignored (large).

Fetch via:

```bash
python -m crypto_perp_bot.cli.main paper-run --real --days 90 --symbols BTCUSDT,ETHUSDT
```

Prefer MEXC public REST (`api.mexc.com`). If thin/unavailable, Binance USDT-M
public futures klines are used as proxy and labeled in the report.

`sample_*.json` files are tiny fixtures for offline tests.
