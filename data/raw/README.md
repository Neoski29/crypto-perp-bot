# Raw historical cache

Full 5m OHLCV + funding JSON caches are gitignored (large).

Fetch / replay via:

```bash
python -m crypto_perp_bot.cli.main paper-run --real --days 90 --symbols BTCUSDT,ETHUSDT
```

**Data source on this harness box:** OKX USDT-M swap (`okx_{SYMBOL}_5m.json` +
`okx_{SYMBOL}_funding.json` prefetch). Binance futures returns HTTP 451;
Bybit 403; MEXC contract is flaky. Fee model remains MEXC API rates
(maker 0.06% / taker 0.08%).

`sample_*.json` files are tiny fixtures for offline tests.
