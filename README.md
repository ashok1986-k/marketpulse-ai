# MarketPulse AI — Forex & Gold (Paper Trading)

A private Streamlit dashboard starter for 5-minute Forex and XAU/USD technical scanning.
It is intentionally data-only: there is no broker integration and no live order capability.

## Included
- 10 FX pairs + XAU/USD watchlist
- Twelve Data REST candle adapter (5-minute candles)
- EMA 9/20/50, RSI 14, MACD 12/26/9, ADX 14, ATR 14
- Rule-based BUY / SELL / WATCH ranking
- ATR-based illustrative SL/TP
- SQLite paper-trade ledger
- ₹10,000 virtual capital reference

## Important limitations
- This is a starter implementation, not a production trading system.
- Paper positions use fixed simulated units; INR-converted P&L and proper FX pip-value sizing are not yet implemented.
- Refresh is manual to control API consumption.
- Validate each instrument's exact Twelve Data symbol and plan entitlements in your account.
- Do not publish or redistribute market data unless your data license permits it.
- No broker API is included.

## Run locally
1. Install Python 3.10+.
2. `python -m venv .venv`
3. Activate the environment.
4. `pip install -r requirements.txt`
5. Set `TWELVE_DATA_API_KEY` as an environment variable.
6. `streamlit run app.py`

## Cloud deployment (Streamlit Community Cloud)
1. Create a private GitHub repository and upload these files.
2. Deploy the repository through https://share.streamlit.io/
3. In app settings, add a secret named `TWELVE_DATA_API_KEY`.
4. Set `DB_PATH` only if using a persistent mounted volume. Streamlit Community Cloud local filesystem is not a durable database; use managed PostgreSQL/Supabase for persistent cloud trade history.
5. Keep the app private and do not expose your API key in source code.

Example Streamlit secrets:
```toml
TWELVE_DATA_API_KEY = "your_api_key_here"
```

## Recommended next engineering steps
- Add Postgres/Supabase persistence for cloud durability.
- Add market-data caching, rate-limit handling, and stale-feed detection.
- Confirm XAU/USD symbol/entitlement and candle timestamp behavior.
- Add proper bid/ask spread, slippage, trading sessions and completed-candle gating.
- Implement INR account-currency conversion and pip-value position sizing.
- Add automated test suite and historical walk-forward backtesting.


## Quotex OTC scanner (paper-only)
- Adds a separate, read-only OTCFeed adapter for **Quotex-specific** OTC candles.
- Uses the provider's `broker=quotex` filter and 5-minute candles.
- Only candles marked `complete=true` are used for signals.
- Signal timestamps are displayed in India Standard Time (Asia/Kolkata).
- The OTC scanner is manual-refresh and caches successful candle responses for five minutes.
- OTC signals are analytical examples only; the app does not log in to Quotex, automate the website, or place trades.

### OTCFeed setup
1. Create a free account and API key at https://otcfeed.com/.
2. Add `OTCFEED_API_KEY` to Streamlit Community Cloud → App settings → Secrets, or to the backend environment.
3. Never commit the real key to GitHub or put it in the APK.
4. The provider's published Free plan is limited to 50 requests/day and five different symbols/day, with up to three days of history. The daily quota resets at 00:00 UTC (05:30 IST). The app does not automatically retry daily-quota errors.
5. Start with one pair and manually scan only when needed. Five-minute expiry is a user-selected paper-trading horizon, not an assurance that a signal will be profitable.

### OTC data caveats
- OTC quotes are provider- and platform-specific. Confirm that the selected instrument is the Quotex symbol, not another broker's OTC quote.
- A symbol may be closed, delayed, stale, or unavailable. Do not treat missing data as WAIT or as a trade signal; the app reports the feed problem.
- OTCFeed is an independent data provider and is not affiliated with Quotex.
- No signal accuracy percentage is claimed until paper results are collected and independently evaluated.


## Automatic Forex paper-signal scheduler
- Workflow: `.github/workflows/forex-scheduler.yml`
- Generator: `scheduled_forex.py`
- Signals are scheduled every 10 minutes at **:04, :14, :24, :34, :44, :54 IST**, targeting paper entries one minute later and a five-minute expiry.
- Default pair: `GBP/USD`. Configure additional regular Forex pairs in GitHub → Settings → Secrets and variables → Actions → Variables → `FOREX_SYMBOLS`, comma-separated (for example `EUR/USD,GBP/USD,USD/JPY`). Keep the list small to stay within Twelve Data credits. Gold and OTC are deliberately excluded from this Forex scheduler.
- Add `TWELVE_DATA_API_KEY` as a GitHub Actions secret. Optional Telegram delivery requires `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets.
- Each run publishes a GitHub Actions summary and a JSON artifact containing the signal, completed-candle time, planned entry time and planned expiry time.
- The reference price is the last completed 5-minute candle close; it is **not** a guaranteed executable quote at the future entry time.
- GitHub scheduled workflows can start late or be delayed, so the one-minute lead is best-effort, not an exact-time guarantee. If a run is late, skip the stale signal rather than entering late.
- This scheduler generates signals and timing records only. It does not submit broker orders or claim actual binary-option expiry results. A true entry/expiry P&L ledger needs a reliable quote captured at entry and expiry and durable storage.
