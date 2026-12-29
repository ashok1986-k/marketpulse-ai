import os
import sqlite3
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

# MarketPulse AI — Forex signals and paper trading only.
# No Gold, no OTC feed, no broker connection, and no live order placement.

st.set_page_config(page_title="MarketPulse AI | Forex", page_icon="📈", layout="wide")

API_BASE = "https://api.twelvedata.com"
DB_FILE = os.getenv("DB_PATH", "marketpulse_forex_trades.db")
INTERVAL = "5min"
OUTPUT_SIZE = 180
IST = ZoneInfo("Asia/Kolkata")
DEFAULT_PAIRS = ["GBP/USD", "EUR/USD", "USD/JPY", "AUD/USD", "USD/CAD", "GBP/JPY", "EUR/JPY"]
SCHEDULED_URL = (
    "https://raw.githubusercontent.com/ashok1986-k/marketpulse-ai/"
    "main/latest-signal.json"
)


def get_api_key():
    try:
        value = st.secrets.get("TWELVE_DATA_API_KEY", "")
        if value:
            return str(value).strip()
    except Exception:
        pass
    return os.getenv("TWELVE_DATA_API_KEY", "").strip()


def db_connect():
    return sqlite3.connect(DB_FILE, check_same_thread=False)


def init_db():
    with db_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                entry REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                quantity REAL NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                closed_at TEXT,
                exit_price REAL,
                pnl REAL
            )
        """)


def calculate_indicators(frame):
    df = frame.copy()
    close = df["close"]
    df["EMA9"] = close.ewm(span=9, adjust=False).mean()
    df["EMA20"] = close.ewm(span=20, adjust=False).mean()
    df["EMA50"] = close.ewm(span=50, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    df["RSI"] = 100 - (100 / (1 + rs))

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_SIGNAL"] = df["MACD"].ewm(span=9, adjust=False).mean()

    previous_close = close.shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - previous_close).abs(),
            (df["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()

    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    atr_safe = df["ATR"].replace(0, float("nan"))
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    di_sum = (plus_di + minus_di).replace(0, float("nan"))
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    df["ADX"] = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return df


def fetch_completed_candles(symbol, api_key):
    response = requests.get(
        f"{API_BASE}/time_series",
        params={
            "symbol": symbol,
            "interval": INTERVAL,
            "outputsize": OUTPUT_SIZE,
            "timezone": "UTC",
            "format": "JSON",
        },
        headers={"Authorization": f"apikey {api_key}"},
        timeout=25,
    )
    if response.status_code == 429:
        raise RuntimeError("Twelve Data rate limit reached. Wait before scanning again.")
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") == "error" or not payload.get("values"):
        raise RuntimeError(payload.get("message", "No candle data returned."))

    df = pd.DataFrame(payload["values"])
    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    df = df.dropna(subset=["datetime", "open", "high", "low", "close"])
    df = df.sort_values("datetime").drop_duplicates("datetime").reset_index(drop=True)

    # Exclude the currently forming 5-minute candle.
    now = pd.Timestamp.now(tz="UTC")
    df = df[df["datetime"] + pd.Timedelta(minutes=5) <= now].reset_index(drop=True)
    if len(df) < 60:
        raise RuntimeError("Fewer than 60 completed candles are available.")
    return df


def analyse_pair(symbol, api_key):
    df = calculate_indicators(fetch_completed_candles(symbol, api_key))
    candle = df.iloc[-1]
    required = ["EMA9", "EMA20", "EMA50", "RSI", "MACD", "MACD_SIGNAL", "ATR", "ADX"]
    if candle[required].isna().any() or float(candle["ATR"]) <= 0:
        raise RuntimeError("Indicator values are not ready.")

    bullish = 0
    bearish = 0
    if candle["EMA9"] > candle["EMA20"] > candle["EMA50"]:
        bullish += 25
    if candle["EMA9"] < candle["EMA20"] < candle["EMA50"]:
        bearish += 25
    if candle["RSI"] > 55:
        bullish += 20
    elif candle["RSI"] < 45:
        bearish += 20
    if candle["MACD"] > candle["MACD_SIGNAL"]:
        bullish += 15
    elif candle["MACD"] < candle["MACD_SIGNAL"]:
        bearish += 15
    if candle["ADX"] > 20:
        if bullish > bearish:
            bullish += 15
        elif bearish > bullish:
            bearish += 15

    signal = "WAIT"
    score = max(bullish, bearish)
    price = float(candle["close"])
    atr = float(candle["ATR"])
    stop_loss = None
    take_profit = None
    if bullish >= 65 and bullish > bearish:
        signal = "BUY"
        stop_loss = price - 1.5 * atr
        take_profit = price + 1.5 * atr
    elif bearish >= 65 and bearish > bullish:
        signal = "SELL"
        stop_loss = price + 1.5 * atr
        take_profit = price - 1.5 * atr

    return {
        "Pair": symbol,
        "Signal": signal,
        "Score": f"{score}/75",
        "Reference price": price,
        "RSI": float(candle["RSI"]),
        "ADX": float(candle["ADX"]),
        "Entry": price if signal in ("BUY", "SELL") else None,
        "Stop Loss": stop_loss,
        "Take Profit": take_profit,
        "Completed candle (UTC)": candle["datetime"].strftime("%Y-%m-%d %H:%M UTC"),
        "Completed candle (IST)": candle["datetime"].tz_convert(IST).strftime("%d-%m-%Y %I:%M %p IST"),
        "_score": score,
        "_atr": atr,
    }


def create_trade(result):
    with db_connect() as conn:
        conn.execute(
            """INSERT INTO paper_trades
            (symbol, direction, entry, stop_loss, take_profit, quantity, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                result["Pair"], result["Signal"], result["Entry"],
                result["Stop Loss"], result["Take Profit"], 1000.0,
                "OPEN", datetime.now(timezone.utc).isoformat(),
            ),
        )


def read_trades():
    with db_connect() as conn:
        return pd.read_sql_query("SELECT * FROM paper_trades ORDER BY id DESC", conn)


def close_trade(trade_id, exit_price):
    with db_connect() as conn:
        row = conn.execute(
            "SELECT direction, entry, quantity FROM paper_trades WHERE id=? AND status='OPEN'",
            (int(trade_id),),
        ).fetchone()
        if not row:
            return False
        direction, entry, quantity = row
        pnl = (exit_price - entry) * quantity if direction == "BUY" else (entry - exit_price) * quantity
        conn.execute(
            """UPDATE paper_trades SET status='CLOSED', closed_at=?, exit_price=?, pnl=?
            WHERE id=? AND status='OPEN'""",
            (datetime.now(timezone.utc).isoformat(), float(exit_price), float(pnl), int(trade_id)),
        )
    return True


@st.cache_data(ttl=30, show_spinner=False)
def get_latest_scheduled_signal():
    response = requests.get(SCHEDULED_URL, timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


# --------------------------- Dashboard ---------------------------

init_db()
st.title("📈 MarketPulse AI — Forex Signals")
st.caption("5-minute Forex scanner | EMA, RSI, MACD, ADX | Paper trading only")
st.warning(
    "Simulation only. No broker connection or live orders. Signals are not guarantees. "
    "Reference prices and illustrative SL/TP are not guaranteed execution prices."
)

api_key = get_api_key()
if not api_key:
    st.error("Twelve Data API key is missing. Add TWELVE_DATA_API_KEY in Streamlit → App settings → Secrets.")
    st.code('TWELVE_DATA_API_KEY = "your_api_key_here"', language="toml")
    st.stop()

with st.sidebar:
    st.header("Forex scanner settings")
    selected_pairs = st.multiselect(
        "Select Forex pairs",
        DEFAULT_PAIRS,
        default=["GBP/USD", "EUR/USD", "USD/JPY"],
    )
    st.caption("Each selected pair uses one Twelve Data request per scan.")

if st.button("🔍 SCAN FOREX NOW", type="primary", use_container_width=True):
    if not selected_pairs:
        st.warning("Select at least one Forex pair.")
    else:
        scan_results = []
        scan_errors = []
        progress = st.progress(0)
        status = st.empty()
        for index, pair in enumerate(selected_pairs):
            status.write(f"Scanning {pair} ({index + 1}/{len(selected_pairs)})…")
            try:
                scan_results.append(analyse_pair(pair, api_key))
            except Exception as exc:
                scan_errors.append(f"{pair}: {exc}")
            progress.progress((index + 1) / len(selected_pairs))
            if index < len(selected_pairs) - 1:
                time.sleep(1.5)
        progress.empty()
        status.empty()
        st.session_state["forex_results"] = scan_results
        st.session_state["forex_errors"] = scan_errors
        st.session_state["forex_scan_time"] = datetime.now(IST).strftime("%d-%m-%Y %I:%M:%S %p IST")

results = st.session_state.get("forex_results", [])
errors = st.session_state.get("forex_errors", [])
if st.session_state.get("forex_scan_time"):
    st.caption(f"Last scan: {st.session_state['forex_scan_time']}")

st.subheader("Latest Forex signals")
if results:
    display = pd.DataFrame(results).drop(columns=["_score", "_atr"], errors="ignore")
    st.dataframe(display, use_container_width=True, hide_index=True)
    buys = sum(item["Signal"] == "BUY" for item in results)
    sells = sum(item["Signal"] == "SELL" for item in results)
    waits = sum(item["Signal"] == "WAIT" for item in results)
    c1, c2, c3 = st.columns(3)
    c1.metric("BUY", buys)
    c2.metric("SELL", sells)
    c3.metric("WAIT", waits)
else:
    st.info("Select Forex pairs and click SCAN FOREX NOW to generate signals.")

for error in errors:
    st.warning(error)

st.divider()
st.subheader("Scheduled Forex signal")
st.caption("Displays the latest signal published by the GitHub Actions Forex scheduler.")
a, b = st.columns([1, 3])
with a:
    if st.button("Refresh scheduled signal"):
        get_latest_scheduled_signal.clear()
        st.rerun()
try:
    scheduled = get_latest_scheduled_signal()
    if not scheduled:
        st.info("No scheduled signal JSON has been published yet.")
    else:
        generated = scheduled.get("generated_at_ist", "Not provided")
        st.caption(f"Scheduler update: {generated}")
        for item in scheduled.get("signals", []):
            st.markdown(f"**{item.get('symbol', 'Forex pair')} — {item.get('signal', 'WAIT')}**")
            x1, x2, x3 = st.columns(3)
            x1.metric("Score", f"{item.get('score', 0)}/75")
            x2.metric("Reference price", str(item.get("reference_price", "—")))
            x3.metric("Expiry", "5 minutes (planned)")
            st.caption(
                f"Completed candle: {item.get('completed_candle_time_ist', '—')} | "
                f"Planned entry: {item.get('planned_entry_at_ist', '—')} | "
                f"Planned expiry: {item.get('planned_expiry_at_ist', '—')}"
            )
        for item in scheduled.get("errors", []):
            st.warning(f"{item.get('symbol', 'Pair')}: {item.get('error', 'Data error')}")
except requests.RequestException as exc:
    st.warning(f"Could not load scheduled Forex signals: {exc}")
except (ValueError, TypeError) as exc:
    st.warning(f"Scheduled signal file could not be read: {exc}")

st.divider()
st.subheader("Paper trading")
st.caption("Fixed simulated quantity: 1,000 units. Displayed P&L is price difference × units, not INR-converted Forex P&L.")
qualified = [item for item in results if item["Signal"] in ("BUY", "SELL")]
if qualified:
    chosen_label = st.selectbox(
        "Choose a BUY/SELL signal to record",
        [f"{item['Pair']} — {item['Signal']}" for item in qualified],
    )
    chosen = qualified[[f"{item['Pair']} — {item['Signal']}" for item in qualified].index(chosen_label)]
    st.write(
        f"Entry: **{chosen['Entry']:.5f}** | Stop Loss: **{chosen['Stop Loss']:.5f}** | "
        f"Take Profit: **{chosen['Take Profit']:.5f}**"
    )
    if st.button("➕ CREATE PAPER TRADE"):
        create_trade(chosen)
        st.success("Paper trade recorded. No real order was placed.")
        st.rerun()
else:
    st.info("A paper trade can be created when a BUY or SELL signal appears.")

trades = read_trades()
if not trades.empty:
    open_trades = trades[trades["status"] == "OPEN"]
    closed_trades = trades[trades["status"] == "CLOSED"]
    total_pnl = float(closed_trades["pnl"].sum()) if not closed_trades.empty else 0.0
    m1, m2, m3 = st.columns(3)
    m1.metric("Open paper trades", len(open_trades))
    m2.metric("Closed paper trades", len(closed_trades))
    m3.metric("Recorded P&L (quote-price units)", f"{total_pnl:.2f}")
    if not open_trades.empty:
        st.markdown("**Open trades**")
        st.dataframe(open_trades, use_container_width=True, hide_index=True)
        trade_id = st.selectbox("Trade ID to close", open_trades["id"].tolist())
        exit_price = st.number_input("Simulated exit price", min_value=0.00001, value=1.00000, format="%.5f")
        if st.button("CLOSE SELECTED PAPER TRADE"):
            if close_trade(trade_id, exit_price):
                st.success("Paper trade closed.")
                st.rerun()
    if not closed_trades.empty:
        st.markdown("**Closed trades**")
        st.dataframe(closed_trades, use_container_width=True, hide_index=True)
else:
    st.info("No paper trades recorded yet.")

st.divider()
st.caption("MarketPulse AI | Forex only | Paper trading only | No Gold, OTC or live broker execution.")
