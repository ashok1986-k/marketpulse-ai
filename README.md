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
