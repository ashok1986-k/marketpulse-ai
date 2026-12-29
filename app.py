
import os
import time
import sqlite3
from datetime import datetime, timezone

import requests
import pandas as pd
import streamlit as st


# ============================================================
# MARKETPULSE AI - FOREX & GOLD SCANNER
# 5-minute timeframe | PAPER TRADING ONLY
# ============================================================

st.set_page_config(
    page_title="MarketPulse AI",
    page_icon="📈",
    layout="wide"
)

API_BASE = "https://api.twelvedata.com"
DB_FILE = "marketpulse_trades.db"

STARTING_CAPITAL = 10000.0
INTERVAL = "5min"
OUTPUT_SIZE = 150
SCAN_DELAY_SECONDS = 2

# Seven symbols to reduce API usage
SYMBOLS = [
    "EUR/USD",
    "GBP/USD",
    "USD/JPY",
    "GBP/JPY",
    "AUD/USD",
    "USD/CAD",
    "XAU/USD"
]


from zoneinfo import ZoneInfo

from otc_feed import (
    OTCFeedError,
    fetch_otc_candles,
    fetch_otc_symbols,
)

IST = ZoneInfo("Asia/Kolkata")


# ============================================================
# PAGE STYLE
# ============================================================

st.markdown("""
<style>
.main {
    background-color: #0e1117;
}
.metric-card {
    background-color: #1c2333;
    padding: 15px;
    border-radius: 10px;
}
</style>
""", unsafe_allow_html=True)


# ============================================================
# AUTOMATIC FOREX SCHEDULER FEED
# ============================================================

FOREX_SIGNAL_URL = (
    "https://raw.githubusercontent.com/ashok1986-k/marketpulse-ai/"
    "main/latest-signal.json"
)

@st.cache_data(ttl=30, show_spinner=False)
def load_scheduled_forex_signals():
    response = requests.get(FOREX_SIGNAL_URL, timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()

st.divider()
st.subheader("Automatic Forex Signals")
st.caption(
    "Scheduled 10-minute signal feed | 5-minute candles | "
    "Planned entry +1 minute | 5-minute paper expiry | Asia/Kolkata (IST)"
)

refresh_col, status_col = st.columns([1, 3])
with refresh_col:
    if st.button("Refresh scheduled signals", key="refresh_auto_forex"):
        load_scheduled_forex_signals.clear()
        st.rerun()

try:
    scheduled_payload = load_scheduled_forex_signals()
    if not scheduled_payload:
        st.info(
            "No scheduled signal has been published yet. "
            "The scheduler must run on the main branch after the PR is merged."
        )
    else:
        generated_raw = scheduled_payload.get("generated_at_ist")
        generated_dt = pd.to_datetime(generated_raw, utc=True, errors="coerce")
        now_utc = pd.Timestamp.now(tz="UTC")
        age_minutes = (
            (now_utc - generated_dt).total_seconds() / 60
            if not pd.isna(generated_dt) else None
        )
        with status_col:
            if age_minutes is not None and age_minutes <= 20:
                st.success(
                    f"Latest scheduler update: "
                    f"{generated_dt.tz_convert('Asia/Kolkata').strftime('%d-%m-%Y %I:%M:%S %p IST')}"
                )
            else:
                st.warning(
                    "The last scheduler update is old or its timestamp is unavailable. "
                    "Treat these signals as stale; wait for a fresh run."
                )

        scheduled_signals = scheduled_payload.get("signals", [])
        if scheduled_signals:
            for signal_item in scheduled_signals:
                direction = signal_item.get("signal", "WAIT")
                st.markdown(f"#### {signal_item.get('symbol', 'Forex pair')} — {direction}")
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Signal", direction)
                c2.metric("Score", f"{signal_item.get('score', 0)}/75")
                c3.metric("Reference price", str(signal_item.get("reference_price", "—")))
                c4.metric("Expiry", "5 minutes")
                d1, d2 = st.columns(2)
                d1.write(f"**Entry time (IST):** {signal_item.get('planned_entry_at_ist', '—')}")
                d2.write(f"**Expiry time (IST):** {signal_item.get('planned_expiry_at_ist', '—')}")
                st.caption(
                    f"Completed candle: {signal_item.get('completed_candle_time_ist', '—')} | "
                    f"Generated: {signal_item.get('signal_generated_at_ist', '—')}"
                )
                st.divider()
        else:
            st.info("No valid Forex signal data was returned in the latest scheduler run.")

        for feed_error in scheduled_payload.get("errors", []):
            st.warning(
                f"Data error for {feed_error.get('symbol', 'pair')}: "
                f"{feed_error.get('error', 'Unknown error')}"
            )

        st.caption(
            "Paper signals only. Entry time is planned, not a guaranteed executable quote. "
            "GitHub scheduled runs can be delayed; skip stale signals. No broker order is placed."
        )
except requests.RequestException as exc:
    st.warning(f"Could not load the automatic Forex feed: {exc}")
except (ValueError, TypeError) as exc:
    st.warning(f"The latest Forex signal file could not be read: {exc}")


# ============================================================
# API KEY
# ============================================================

def get_api_key():

    try:
        key = st.secrets.get("TWELVE_DATA_API_KEY", "")
        if key:
            return str(key).strip()
    except Exception:
        pass

    return os.getenv("TWELVE_DATA_API_KEY", "").strip()


# ============================================================
# DATABASE
# ============================================================

def get_connection():

    return sqlite3.connect(DB_FILE, check_same_thread=False)


def initialize_database():

    conn = get_connection()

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

    conn.commit()
    conn.close()


initialize_database()


# ============================================================
# TECHNICAL INDICATORS
# ============================================================

def calculate_indicators(df):

    df = df.copy()

    df["EMA9"] = df["close"].ewm(
        span=9, adjust=False
    ).mean()

    df["EMA20"] = df["close"].ewm(
        span=20, adjust=False
    ).mean()

    df["EMA50"] = df["close"].ewm(
        span=50, adjust=False
    ).mean()

    # RSI 14
    delta = df["close"].diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1/14, adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1/14, adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))

    df["RSI"] = 100 - (100 / (1 + rs))

    # MACD
    ema12 = df["close"].ewm(
        span=12, adjust=False
    ).mean()

    ema26 = df["close"].ewm(
        span=26, adjust=False
    ).mean()

    df["MACD"] = ema12 - ema26

    df["MACD_SIGNAL"] = df["MACD"].ewm(
        span=9, adjust=False
    ).mean()

    # ATR 14
    previous_close = df["close"].shift(1)

    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - previous_close).abs()
    tr3 = (df["low"] - previous_close).abs()

    true_range = pd.concat(
        [tr1, tr2, tr3], axis=1
    ).max(axis=1)

    df["ATR"] = true_range.ewm(
        alpha=1/14, adjust=False
    ).mean()

    # ADX 14
    up_move = df["high"].diff()
    down_move = -df["low"].diff()

    plus_dm = up_move.where(
        (up_move > down_move) & (up_move > 0), 0
    )

    minus_dm = down_move.where(
        (down_move > up_move) & (down_move > 0), 0
    )

    atr_safe = df["ATR"].replace(0, float("nan"))

    plus_di = (
        100 * plus_dm.ewm(alpha=1/14, adjust=False).mean()
        / atr_safe
    )

    minus_di = (
        100 * minus_dm.ewm(alpha=1/14, adjust=False).mean()
        / atr_safe
    )

    di_sum = (plus_di + minus_di).replace(0, float("nan"))

    dx = (
        100 * (plus_di - minus_di).abs()
        / di_sum
    )

    df["ADX"] = dx.ewm(
        alpha=1/14, adjust=False
    ).mean()

    return df


# ============================================================
# TWELVE DATA API
# ============================================================

def fetch_candles(symbol, api_key):

    url = f"{API_BASE}/time_series"

    params = {
        "symbol": symbol,
        "interval": INTERVAL,
        "outputsize": OUTPUT_SIZE,
        "format": "JSON"
    }

    headers = {
        "Authorization": f"apikey {api_key}"
    }

    try:

        response = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=25
        )

        if response.status_code == 429:
            raise RuntimeError(
                "RATE_LIMIT: Twelve Data request limit reached. "
                "Wait at least 60 seconds before scanning again."
            )

        response.raise_for_status()

        data = response.json()

        if data.get("status") == "error":
            message = data.get(
                "message", "Unknown Twelve Data API error"
            )
            raise RuntimeError(message)

        values = data.get("values")

        if not values:
            raise RuntimeError(
                "No candle data returned for this instrument."
            )

        df = pd.DataFrame(values)

        for col in ["open", "high", "low", "close"]:
            df[col] = pd.to_numeric(
                df[col], errors="coerce"
            )

        df["datetime"] = pd.to_datetime(
            df["datetime"], errors="coerce"
        )

        df = df.dropna(
            subset=["datetime", "open", "high", "low", "close"]
        )

        # API usually returns newest candle first.
        df = df.sort_values("datetime").reset_index(drop=True)

        if len(df) < 60:
            raise RuntimeError(
                "Not enough candles to calculate indicators."
            )

        return df

    except requests.exceptions.Timeout:
        raise RuntimeError("API request timed out.")

    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"API connection error: {exc}")


# ============================================================
# SIGNAL CALCULATION
# ============================================================

def analyse_symbol(symbol, api_key):

    df = fetch_candles(symbol, api_key)

    df = calculate_indicators(df)

    last = df.iloc[-1]

    required = [
        "EMA9", "EMA20", "EMA50",
        "RSI", "MACD", "MACD_SIGNAL",
        "ATR", "ADX"
    ]

    if last[required].isna().any():
        raise RuntimeError(
            "Indicators are not ready for this instrument."
        )

    price = float(last["close"])
    atr = float(last["ATR"])
    rsi = float(last["RSI"])
    adx = float(last["ADX"])

    if atr <= 0:
        raise RuntimeError("Invalid ATR value.")

    bull_score = 0
    bear_score = 0

    # EMA alignment: 25 points
    if last["EMA9"] > last["EMA20"] > last["EMA50"]:
        bull_score += 25

    if last["EMA9"] < last["EMA20"] < last["EMA50"]:
        bear_score += 25

    # RSI: 20 points
    if rsi > 55:
        bull_score += 20

    if rsi < 45:
        bear_score += 20

    # MACD: 15 points
    if last["MACD"] > last["MACD_SIGNAL"]:
        bull_score += 15

    if last["MACD"] < last["MACD_SIGNAL"]:
        bear_score += 15

    # ADX: 15 points
    if adx > 20:
        if bull_score > bear_score:
            bull_score += 15
        elif bear_score > bull_score:
            bear_score += 15

    signal = "WATCH"
    score = max(bull_score, bear_score)

    entry = price
    stop_loss = None
    take_profit = None

    # BUY setup
    if bull_score >= 65 and bull_score > bear_score:

        signal = "BUY"

        stop_loss = entry - (1.5 * atr)
        take_profit = entry + (1.5 * atr)

    # SELL setup
    elif bear_score >= 65 and bear_score > bull_score:

        signal = "SELL"

        stop_loss = entry + (1.5 * atr)
        take_profit = entry - (1.5 * atr)

    return {
        "Symbol": symbol,
        "Signal": signal,
        "Score": score,
        "Price": entry,
        "RSI": rsi,
        "ADX": adx,
        "ATR": atr,
        "Entry": entry if signal != "WATCH" else None,
        "Stop Loss": stop_loss,
        "Take Profit": take_profit,
        "Candle Time": str(last["datetime"])
    }


# ============================================================
# SCAN ALL SYMBOLS
# ============================================================

def run_scan(api_key):

    results = []
    errors = []

    progress = st.progress(0)
    status = st.empty()

    total = len(SYMBOLS)

    for index, symbol in enumerate(SYMBOLS):

        status.write(
            f"Scanning {symbol} ({index + 1}/{total})..."
        )

        try:

            result = analyse_symbol(symbol, api_key)
            results.append(result)

        except RuntimeError as exc:

            message = str(exc)

            errors.append(f"{symbol}: {message}")

            if "RATE_LIMIT" in message:

                status.error(
                    "API rate limit reached. Scan stopped to avoid "
                    "additional rejected requests."
                )

                break

        except Exception as exc:

            errors.append(
                f"{symbol}: Unexpected error: {exc}"
            )

        progress.progress((index + 1) / total)

        # Delay between requests, not after the final symbol.
        if index < total - 1:
            time.sleep(SCAN_DELAY_SECONDS)

    progress.empty()

    if status:
        status.empty()

    return results, errors


# ============================================================
# PAPER TRADING
# ============================================================

def create_paper_trade(
    symbol,
    direction,
    entry,
    stop_loss,
    take_profit
):

    # Fixed simulated quantity.
    # This is not INR risk-based position sizing.
    quantity = 1000.0

    conn = get_connection()

    conn.execute("""
        INSERT INTO paper_trades (
            symbol,
            direction,
            entry,
            stop_loss,
            take_profit,
            quantity,
            status,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        symbol,
        direction,
        float(entry),
        float(stop_loss),
        float(take_profit),
        quantity,
        "OPEN",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()


def get_paper_trades():

    conn = get_connection()

    df = pd.read_sql_query(
        "SELECT * FROM paper_trades ORDER BY id DESC",
        conn
    )

    conn.close()

    return df


def close_paper_trade(trade_id, exit_price):

    conn = get_connection()

    row = conn.execute("""
        SELECT direction, entry, quantity
        FROM paper_trades
        WHERE id = ? AND status = 'OPEN'
    """, (int(trade_id),)).fetchone()

    if row is None:
        conn.close()
        return False

    direction, entry, quantity = row

    if direction == "BUY":
        pnl = (float(exit_price) - entry) * quantity
    else:
        pnl = (entry - float(exit_price)) * quantity

    conn.execute("""
        UPDATE paper_trades
        SET status = 'CLOSED',
            closed_at = ?,
            exit_price = ?,
            pnl = ?
        WHERE id = ? AND status = 'OPEN'
    """, (
        datetime.now(timezone.utc).isoformat(),
        float(exit_price),
        pnl,
        int(trade_id)
    ))

    conn.commit()
    conn.close()

    return True


# ============================================================
# DASHBOARD HEADER
# ============================================================

st.title("📈 MarketPulse AI")

st.caption(
    "Forex & Gold | 5-minute scanner | Simulated paper trading only"
)

st.warning(
    "PAPER TRADING ONLY. This application does not connect to a "
    "broker and cannot place real orders. Signals are not guaranteed."
)

api_key = get_api_key()

if not api_key:

    st.error(
        "Twelve Data API key not found. Add "
        "TWELVE_DATA_API_KEY to Streamlit Secrets."
    )

    st.code(
        'TWELVE_DATA_API_KEY = "YOUR_NEW_API_KEY"',
        language="toml"
    )

    st.stop()


# ============================================================
# SUMMARY METRICS
# ============================================================

trades = get_paper_trades()

open_trades = trades[
    trades["status"] == "OPEN"
] if not trades.empty else pd.DataFrame()

closed_trades = trades[
    trades["status"] == "CLOSED"
] if not trades.empty else pd.DataFrame()

total_pnl = (
    closed_trades["pnl"].sum()
    if not closed_trades.empty else 0.0
)

col1, col2, col3, col4 = st.columns(4)

col1.metric(
    "Virtual Starting Capital",
    f"₹{STARTING_CAPITAL:,.2f}"
)

col2.metric(
    "Open Paper Trades",
    len(open_trades)
)

col3.metric(
    "Closed Paper Trades",
    len(closed_trades)
)

col4.metric(
    "Closed Trade P&L",
    f"{total_pnl:,.2f}",
    help=(
        "Calculated as price difference × simulated quantity. "
        "This is in the instrument's quote-price units, not INR."
    )
)


st.divider()


# ============================================================
# SCANNER
# ============================================================

st.subheader("Market Scanner")

st.write(
    "Scan the selected Forex and Gold instruments using "
    "5-minute candle data."
)

if "scan_results" not in st.session_state:
    st.session_state.scan_results = []

if "scan_errors" not in st.session_state:
    st.session_state.scan_errors = []

if "last_scan_time" not in st.session_state:
    st.session_state.last_scan_time = None


if st.button(
    "🔍 SCAN MARKETS",
    type="primary",
    use_container_width=True
):

    with st.spinner("Fetching market data..."):

        results, errors = run_scan(api_key)

        st.session_state.scan_results = results
        st.session_state.scan_errors = errors

        st.session_state.last_scan_time = (
            datetime.now(IST).strftime("%d-%m-%Y %H:%M:%S IST")
        )


if st.session_state.last_scan_time:

    st.caption(
        f"Last scan: {st.session_state.last_scan_time}"
    )


results = st.session_state.scan_results
errors = st.session_state.scan_errors


# ============================================================
# SCAN RESULTS
# ============================================================

if results:

    result_df = pd.DataFrame(results)

    display_df = result_df[
        [
            "Symbol",
            "Signal",
            "Score",
            "Price",
            "RSI",
            "ADX",
            "Entry",
            "Stop Loss",
            "Take Profit"
        ]
    ].copy()

    st.dataframe(
        display_df,
        use_container_width=True,
        hide_index=True
    )

    buy_count = sum(
        1 for item in results if item["Signal"] == "BUY"
    )

    sell_count = sum(
        1 for item in results if item["Signal"] == "SELL"
    )

    watch_count = sum(
        1 for item in results if item["Signal"] == "WATCH"
    )

    a, b, c = st.columns(3)

    a.metric("BUY Signals", buy_count)
    b.metric("SELL Signals", sell_count)
    c.metric("WATCH Signals", watch_count)

else:

    st.info(
        "No scan results available. Click SCAN MARKETS to begin."
    )


# ============================================================
# QUOTEX OTC SCANNER (READ-ONLY DATA, PAPER MODE)
# ============================================================

st.divider()
st.subheader("Quotex OTC Scanner")
st.caption(
    "Independent Quotex-specific OTC data | 5-minute candles | "
    "5-minute paper expiry | All displayed times in IST"
)
st.warning(
    "OTC prices are platform-specific. This section reads market data only; "
    "it does not log in to Quotex or place orders."
)

def get_otc_key():
    try:
        value = st.secrets.get("OTCFEED_API_KEY", "")
        if value:
            return str(value).strip()
    except Exception:
        pass
    return os.getenv("OTCFEED_API_KEY", "").strip()

@st.cache_data(ttl=21600, show_spinner=False)
def cached_quotex_symbols(api_key):
    return fetch_otc_symbols(api_key=api_key)

@st.cache_data(ttl=300, show_spinner=False)
def cached_quotex_candles(symbol, api_key):
    return fetch_otc_candles(symbol=symbol, api_key=api_key, limit=200)

otc_key = get_otc_key()

if not otc_key:
    st.info(
        "OTC scanner is awaiting your free OTCFeed API key. Add "
        "OTCFEED_API_KEY to Streamlit Secrets or your backend environment. "
        "Do not put the key in GitHub source code."
    )
else:
    try:
        otc_symbols = cached_quotex_symbols(otc_key)
        live_otc_symbols = [
            item for item in otc_symbols
            if str(item.get("symbol", "")).endswith("_otc")
            and item.get("broker") in (None, "quotex")
            and item.get("status") not in ("CLOSED", "STALE", "UNAVAILABLE")
        ]

        if not live_otc_symbols:
            st.warning(
                "No currently live Quotex OTC symbols were returned by the provider."
            )
        else:
            labels = {
                item["symbol"]: (
                    f"{item.get('name', item['symbol'])} "
                    f"({item.get('status', 'UNKNOWN')})"
                )
                for item in live_otc_symbols
            }
            otc_symbol = st.selectbox(
                "Select one OTC pair (free plan: maximum five different symbols per day)",
                list(labels.keys()),
                format_func=lambda value: labels[value],
                key="quotex_otc_symbol",
            )

            if st.button("SCAN SELECTED OTC PAIR", type="primary"):
                try:
                    otc_df, otc_quota = cached_quotex_candles(otc_symbol, otc_key)
                    otc_ind = calculate_indicators(otc_df.rename(
                        columns={"datetime_ist": "datetime"}
                    ))
                    # The feed has already filtered out incomplete 5-minute candles.
                    candle = otc_ind.iloc[-1]
                    needed = [
                        "EMA9", "EMA20", "EMA50", "RSI",
                        "MACD", "MACD_SIGNAL", "ATR", "ADX"
                    ]
                    if candle[needed].isna().any():
                        raise OTCFeedError("Not enough completed candles for indicators.")

                    up = 0
                    down = 0
                    if candle["EMA9"] > candle["EMA20"] > candle["EMA50"]:
                        up += 25
                    if candle["EMA9"] < candle["EMA20"] < candle["EMA50"]:
                        down += 25
                    if candle["RSI"] > 55:
                        up += 20
                    if candle["RSI"] < 45:
                        down += 20
                    if candle["MACD"] > candle["MACD_SIGNAL"]:
                        up += 15
                    if candle["MACD"] < candle["MACD_SIGNAL"]:
                        down += 15
                    if candle["ADX"] > 20:
                        if up > down:
                            up += 15
                        elif down > up:
                            down += 15

                    direction = "WAIT"
                    score = max(up, down)
                    if up >= 65 and up > down:
                        direction = "BUY"
                    elif down >= 65 and down > up:
                        direction = "SELL"

                    signal_time = candle["datetime_ist"].strftime(
                        "%d-%m-%Y %I:%M:%S %p IST"
                    )
                    st.session_state["otc_last_scan"] = {
                        "symbol": otc_symbol,
                        "signal": direction,
                        "score": int(score),
                        "price": float(candle["close"]),
                        "rsi": float(candle["RSI"]),
                        "adx": float(candle["ADX"]),
                        "time": signal_time,
                        "quota": otc_quota,
                    }
                except OTCFeedError as exc:
                    st.error(str(exc))

            otc_result = st.session_state.get("otc_last_scan")
            if otc_result and otc_result["symbol"] == otc_symbol:
                st.markdown("### Latest completed-candle signal")
                m1, m2, m3 = st.columns(3)
                m1.metric("Signal", otc_result["signal"])
                m2.metric("Signal score", f"{otc_result['score']}/75")
                m3.metric("Reference price", f"{otc_result['price']:.5f}")
                st.write(
                    f"**Candle time:** {otc_result['time']}  |  "
                    f"**Preferred paper expiry:** 5 minutes"
                )
                st.write(
                    f"**RSI:** {otc_result['rsi']:.2f}  |  "
                    f"**ADX:** {otc_result['adx']:.2f}"
                )
                remaining = otc_result["quota"].get(
                    "X-RateLimit-Remaining-Day", ""
                )
                if remaining:
                    st.caption(
                        f"OTCFeed daily requests remaining (provider header): {remaining}"
                    )
                st.caption(
                    "This is a rule-based signal, not a verified probability or "
                    "guaranteed win rate. Confirm the same symbol and quote on Quotex."
                )
    except OTCFeedError as exc:
        st.error(f"OTCFeed: {exc}")
    except Exception as exc:
        st.error(f"Could not load Quotex OTC symbols: {exc}")


# ============================================================
# CREATE SIMULATED TRADE
# ============================================================

st.divider()

st.subheader("Create a Simulated Trade")

if results:

    qualified = [
        item for item in results
        if item["Signal"] in ["BUY", "SELL"]
    ]

    if qualified:

        selected_symbol = st.selectbox(
            "Select a qualifying signal",
            [item["Symbol"] for item in qualified]
        )

        selected = next(
            item for item in qualified
            if item["Symbol"] == selected_symbol
        )

        st.write(f"**Direction:** {selected['Signal']}")

        st.write(
            f"**Entry:** {selected['Entry']:.5f}"
        )

        st.write(
            f"**Stop Loss:** {selected['Stop Loss']:.5f}"
        )

        st.write(
            f"**Take Profit:** {selected['Take Profit']:.5f}"
        )

        risk = abs(
            selected["Entry"] - selected["Stop Loss"]
        )

        reward = abs(
            selected["Take Profit"] - selected["Entry"]
        )

        rr = reward / risk if risk else 0

        st.write(f"**Risk-to-Reward:** 1:{rr:.2f}")

        if st.button(
            "➕ CREATE PAPER TRADE",
            type="primary"
        ):

            create_paper_trade(
                selected["Symbol"],
                selected["Signal"],
                selected["Entry"],
                selected["Stop Loss"],
                selected["Take Profit"]
            )

            st.success(
                "Simulated trade created successfully. "
                "No real order was placed."
            )

            st.rerun()

    else:

        st.info(
            "No qualifying BUY or SELL setups currently meet "
            "the configured filters."
        )

else:

    st.caption(
        "Run a market scan first to see qualifying simulated trades."
    )


# ============================================================
# API ERRORS
# ============================================================

if errors:

    st.divider()

    st.subheader("Scanner Messages")

    for error in errors:
        st.warning(error)

    if any("RATE_LIMIT" in error for error in errors):

        st.error(
            "Twelve Data rate limit reached. Wait at least 60 seconds "
            "before trying again. Avoid repeated scan clicks."
        )


# ============================================================
# OPEN PAPER TRADES
# ============================================================

st.divider()

st.subheader("Open Paper Trades")

trades = get_paper_trades()

if not trades.empty:

    open_trades = trades[
        trades["status"] == "OPEN"
    ]

    if not open_trades.empty:

        open_display = open_trades[
            [
                "id", "symbol", "direction", "entry", "stop_loss",
                "take_profit", "quantity", "created_at"
            ]
        ].copy()
        open_display["created_at"] = pd.to_datetime(
            open_display["created_at"], utc=True, errors="coerce"
        ).dt.tz_convert("Asia/Kolkata").dt.strftime("%d-%m-%Y %I:%M:%S %p IST")
        st.dataframe(open_display, use_container_width=True, hide_index=True)

        selected_trade_id = st.selectbox(
            "Select trade ID to close",
            open_trades["id"].tolist()
        )

        exit_price = st.number_input(
            "Simulated exit price",
            min_value=0.00001,
            value=1.00000,
            format="%.5f"
        )

        if st.button("CLOSE PAPER TRADE"):

            success = close_paper_trade(
                selected_trade_id,
                exit_price
            )

            if success:
                st.success("Paper trade closed.")
                st.rerun()
            else:
                st.error("Trade could not be closed.")

    else:

        st.info("There are no open paper trades.")

else:

    st.info("No simulated trades have been created yet.")


# ============================================================
# CLOSED PAPER TRADES
# ============================================================

st.divider()

st.subheader("Closed Paper Trades")

trades = get_paper_trades()

if not trades.empty:

    closed = trades[
        trades["status"] == "CLOSED"
    ]

    if not closed.empty:

        closed_display = closed[
            [
                "id", "symbol", "direction", "entry", "exit_price",
                "quantity", "pnl", "closed_at"
            ]
        ].copy()
        closed_display["closed_at"] = pd.to_datetime(
            closed_display["closed_at"], utc=True, errors="coerce"
        ).dt.tz_convert("Asia/Kolkata").dt.strftime("%d-%m-%Y %I:%M:%S %p IST")
        st.dataframe(closed_display, use_container_width=True, hide_index=True)

    else:

        st.info("No closed trades yet.")

else:

    st.info("Your paper-trade history will appear here.")


# ============================================================
# FOOTER
# ============================================================

st.divider()

st.caption(
    "MarketPulse AI | Paper Trading Only | "
    "Technical indicators are analytical tools, not guarantees."
)

st.caption(
    "Position quantity is fixed at 1,000 simulated units. "
    "The ₹10,000 virtual capital is displayed for reference only "
    "and is not used for INR-based risk sizing. "
    "SQLite data on Streamlit Community Cloud may not persist "
    "across app restarts or redeployments."
)
