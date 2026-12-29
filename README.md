# MarketPulse AI — Forex Signals Only

A Streamlit dashboard for 5-minute Forex technical signals and simulated paper trading.

## Included
- Forex pairs only: GBP/USD, EUR/USD, USD/JPY, AUD/USD, USD/CAD, GBP/JPY and EUR/JPY.
- 5-minute candles from Twelve Data.
- EMA 9/20/50, RSI 14, MACD 12/26/9, ADX 14 and ATR 14.
- Rule-based BUY, SELL or WAIT signals with a score out of 65.
- Illustrative reference entry, stop loss and take profit based on ATR.
- SQLite paper-trade ledger with manually entered simulated exit prices.
- Optional display of the latest Forex signal published by GitHub Actions.

## Not included
- No Gold / XAU/USD.
- No Quotex OTC scanner or OTC provider connector.
- No broker connection, automated order placement or live trading.

## Deploy on Streamlit Community Cloud
1. Deploy this GitHub repository using https://share.streamlit.io/.
2. Set the main file path to `app.py`.
3. In app settings → Secrets, add:
   ```toml
   TWELVE_DATA_API_KEY = "your_api_key_here"
   ```
4. Save and restart the app.

## Local run (optional)
Python 3.10 or newer is required.

```bash
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
pip install -r requirements.txt
streamlit run app.py
```

## Automatic Forex signal scheduler
- Workflow: `.github/workflows/forex-scheduler.yml`
- Generator: `scheduled_forex.py`
- GitHub Actions secret required: `TWELVE_DATA_API_KEY`.
- Default scheduled pairs: GBP/USD, EUR/USD, USD/JPY, AUD/USD, USD/CAD, GBP/JPY and EUR/JPY. Optional `FOREX_SYMBOLS` repository variable can override this comma-separated list.
- Scheduled runs are best-effort and may be delayed.
- The reference price is the last completed candle close, not a guaranteed executable entry quote.
- The scheduler creates signal records only; it does not capture actual entry/expiry quotes or automatically calculate binary-option results.

## Signal rules (matches Windows 65-point scoring)

Each direction is scored independently using the same Windows weights:
- EMA 9/20/50 trend alignment: 20 points.
- RSI above 55 for BUY / below 45 for SELL: 15 points.
- MACD above its signal line for BUY / below its signal line for SELL: 15 points.
- ADX above 20: 15 points added to both directional scores.
- Maximum score: 65 points per direction.
- BUY when the BUY score is at least 65; otherwise SELL when the SELL score is at least 65; otherwise WAIT. The BUY check is evaluated first, matching the Windows program.
- The app and scheduled scanner exclude the currently forming 5-minute candle before calculating indicators.

## Important limitations
- Signals are technical-analysis outputs, not guarantees or verified win probabilities.
- Stop loss and take profit are illustrative ATR-based levels, not broker orders.
- Paper-trade quantity is fixed at 1,000 simulated units. P&L is price difference multiplied by quantity; it is not INR-converted Forex P&L or proper pip-value risk sizing.
- SQLite storage on Streamlit Community Cloud may not persist across restarts or redeployments. Use a persistent database for durable records.
- Check Twelve Data symbol availability, plan limits and market-data licensing before use.
