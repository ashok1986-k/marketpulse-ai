import os, sqlite3, math
from datetime import datetime, timezone
import requests
import pandas as pd
import streamlit as st

APP_TITLE = "MarketPulse AI — Forex & Gold"
API_BASE = "https://api.twelvedata.com"
SYMBOLS = ["EUR/USD", "GBP/USD", "USD/JPY", "GBP/JPY", "AUD/USD",
           "USD/CAD", "USD/CHF", "NZD/USD", "EUR/JPY", "GBP/CHF", "XAU/USD"]
CAPITAL_INR = 10000.0
RISK_PCT = 0.005
DB_PATH = os.getenv("DB_PATH", "paper_trades.db")

st.set_page_config(page_title=APP_TITLE, page_icon="📈", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 1.3rem; max-width: 1450px;}
[data-testid="stMetric"] {background: rgba(128,128,128,.08); padding: 14px; border-radius: 12px;}
.small-muted {color: #888; font-size: .85rem;}
</style>
""", unsafe_allow_html=True)

def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL, side TEXT NOT NULL, entry REAL NOT NULL,
        stop REAL NOT NULL, target REAL NOT NULL, units REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN', exit_price REAL,
        opened_at TEXT NOT NULL, closed_at TEXT
    )""")
    con.commit()
    return con

def fetch_candles(symbol, api_key):
    r = requests.get(f"{API_BASE}/time_series",
        params={"symbol": symbol, "interval": "5min", "outputsize": 150,
                "apikey": api_key, "format": "JSON"}, timeout=20)
    r.raise_for_status()
    data = r.json()
    if "values" not in data:
        raise RuntimeError(data.get("message", data.get("code", "No candle data returned")))
    df = pd.DataFrame(data["values"])
    for c in ["open", "high", "low", "close"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["datetime"] = pd.to_datetime(df["datetime"], errors="coerce")
    return df.sort_values("datetime").dropna().reset_index(drop=True)

def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()

def calc_signal(df):
    if len(df) < 60:
        raise ValueError("At least 60 candles are required.")
    c = df["close"]
    e9, e20, e50 = ema(c, 9), ema(c, 20), ema(c, 50)
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    ema12, ema26 = ema(c, 12), ema(c, 26)
    macd = ema12 - ema26
    macd_sig = ema(macd, 9)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - c.shift()).abs(),
        (df["low"] - c.shift()).abs()
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean()
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    plus_di = 100 * plus_dm.ewm(alpha=1/14, adjust=False).mean() / atr.replace(0, float("nan"))
    minus_di = 100 * minus_dm.ewm(alpha=1/14, adjust=False).mean() / atr.replace(0, float("nan"))
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, float("nan"))
    adx = dx.ewm(alpha=1/14, adjust=False).mean()

    i = len(df) - 1
    bullish = e9.iloc[i] > e20.iloc[i] > e50.iloc[i]
    bearish = e9.iloc[i] < e20.iloc[i] < e50.iloc[i]
    r = float(rsi.iloc[i]) if pd.notna(rsi.iloc[i]) else 50.0
    m_bull = macd.iloc[i] > macd_sig.iloc[i]
    m_bear = macd.iloc[i] < macd_sig.iloc[i]
    trend = float(adx.iloc[i]) if pd.notna(adx.iloc[i]) else 0.0
    # Transparent weighted technical score; this is not a win probability.
    bull_score = (25 if bullish else 0) + (20 if r > 55 else 0) + (15 if m_bull else 0) + (15 if trend > 20 else 0)
    bear_score = (25 if bearish else 0) + (20 if r < 45 else 0) + (15 if m_bear else 0) + (15 if trend > 20 else 0)
    side, score = ("BUY", bull_score) if bull_score >= bear_score else ("SELL", bear_score)
    if score < 65 or (side == "BUY" and not bullish) or (side == "SELL" and not bearish):
        side = "WATCH"
    price = float(c.iloc[i])
    a = float(atr.iloc[i]) if pd.notna(atr.iloc[i]) else price * 0.001
    if not math.isfinite(a) or a <= 0:
        a = price * 0.001
    if side == "BUY":
        stop, target = price - 1.5*a, price + 1.5*a
    elif side == "SELL":
        stop, target = price + 1.5*a, price - 1.5*a
    else:
        stop = target = float("nan")
    return {"symbol": "", "side": side, "score": int(score), "price": price,
            "rsi": r, "adx": trend, "atr": a, "stop": stop, "target": target,
            "time": str(df["datetime"].iloc[i])}

def init_state():
    if "scan_results" not in st.session_state:
        st.session_state.scan_results = []
    if "scan_errors" not in st.session_state:
        st.session_state.scan_errors = []

def run_scan(api_key):
    results, errors = [], []
    bar = st.progress(0, text="Fetching 5-minute candles…")
    for n, symbol in enumerate(SYMBOLS, start=1):
        try:
            frame = fetch_candles(symbol, api_key)
            row = calc_signal(frame)
            row["symbol"] = symbol
            results.append(row)
        except Exception as e:
            errors.append(f"{symbol}: {e}")
        bar.progress(n / len(SYMBOLS), text=f"Scanning {symbol}…")
    bar.empty()
    st.session_state.scan_results = results
    st.session_state.scan_errors = errors
    st.session_state.last_scan = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

def add_trade(row):
    con = db()
    # Fixed paper units for safe first prototype; no broker connection or order API exists.
    units = 1000.0
    con.execute("""INSERT INTO trades(symbol,side,entry,stop,target,units,status,opened_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (row["symbol"], row["side"], row["price"], row["stop"], row["target"],
                 units, "OPEN", datetime.now(timezone.utc).isoformat()))
    con.commit()
    con.close()

def close_trade(trade_id, exit_price):
    con = db()
    con.execute("UPDATE trades SET status='CLOSED', exit_price=?, closed_at=? WHERE id=? AND status='OPEN'",
                (float(exit_price), datetime.now(timezone.utc).isoformat(), int(trade_id)))
    con.commit()
    con.close()

init_state()
st.title("📈 MarketPulse AI")
st.caption("Forex + Gold • 5-minute scanner • Private cloud dashboard • Paper trading only")

api_key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
with st.sidebar:
    st.header("Scanner settings")
    st.metric("Virtual starting capital", "₹10,000")
    st.metric("Risk guideline", "0.5% / trade")
    st.write("**Timeframe:** 5 minutes")
    st.write("**Scan list:** 10 FX pairs + XAU/USD")
    st.divider()
    st.success("PAPER MODE — no broker execution")
    st.caption("API key is read from the server environment. Do not paste it into public code or share it.")
    st.caption("Refresh manually to control API usage.")

if not api_key:
    st.warning("Market data is not connected yet. Add TWELVE_DATA_API_KEY to your cloud app's Secrets / environment variables.")
    st.markdown("[Create a Twelve Data account and API key](https://twelvedata.com/pricing)")
    st.info("The dashboard shell is ready. Live scanning will start after the API key is configured.")
else:
    if st.button("🔄 Refresh 5-minute market scan", type="primary"):
        run_scan(api_key)

results = st.session_state.scan_results
if results:
    buys = sum(x["side"] == "BUY" for x in results)
    sells = sum(x["side"] == "SELL" for x in results)
    watches = sum(x["side"] == "WATCH" for x in results)
    c1,c2,c3,c4 = st.columns(4)
    c1.metric("Markets scanned", len(results))
    c2.metric("BUY setups", buys)
    c3.metric("SELL setups", sells)
    c4.metric("WATCH", watches)
    st.caption(f"Last scan: {st.session_state.get('last_scan','—')} · Scores are technical rankings, not win probabilities.")
    df = pd.DataFrame(results).sort_values("score", ascending=False)
    show = df[["symbol","side","score","price","rsi","adx","stop","target","time"]].copy()
    show.columns = ["Instrument","Signal","Score / 100","Last close","RSI","ADX","Proposed SL","Proposed TP","Candle time"]
    st.subheader("Ranked market opportunities")
    st.dataframe(show, use_container_width=True, hide_index=True)
    st.subheader("Create a simulated trade")
    eligible = [x for x in results if x["side"] in ("BUY","SELL")]
    if eligible:
        choice = st.selectbox("Choose a qualifying setup", [f'{x["symbol"]} — {x["side"]} — score {x["score"]}' for x in eligible])
        selected = eligible[[f'{x["symbol"]} — {x["side"]} — score {x["score"]}' for x in eligible].index(choice)]
        st.write(f'Entry: `{selected["price"]:.5f}` · SL: `{selected["stop"]:.5f}` · TP: `{selected["target"]:.5f}`')
        if st.button("＋ Open paper trade"):
            add_trade(selected)
            st.success("Simulated trade recorded. No real order was sent.")
    else:
        st.info("No qualifying BUY/SELL setups currently meet the configured filters.")
if st.session_state.scan_errors:
    with st.expander("Data errors"):
        for err in st.session_state.scan_errors:
            st.write("• " + err)

st.divider()
st.subheader("Paper-trading ledger")
con = db()
trades = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", con)
con.close()
if not trades.empty:
    open_trades = trades[trades.status == "OPEN"]
    closed = trades[trades.status == "CLOSED"]
    a,b,c = st.columns(3)
    a.metric("Total simulated trades", len(trades))
    b.metric("Open trades", len(open_trades))
    c.metric("Closed trades", len(closed))
    st.dataframe(trades, use_container_width=True, hide_index=True)
    if not open_trades.empty:
        st.markdown("**Close a simulated position manually**")
        tid = st.selectbox("Open trade ID", open_trades.id.tolist())
        ex = st.number_input("Simulated exit price", min_value=0.000001, value=float(open_trades.iloc[0].entry), format="%.6f")
        if st.button("Close paper trade"):
            close_trade(tid, ex)
            st.success("Paper trade closed.")
            st.rerun()
else:
    st.info("No simulated trades yet. Scan markets and open a paper position to populate this ledger.")

st.divider()
st.subheader("Rules & limitations")
st.markdown("""
- Indicators: EMA 9/20/50, RSI 14, MACD 12/26/9, ADX 14 and ATR 14.
- Initial signal filter: trend alignment plus momentum confirmation; scores are rule-based, not machine-learning predictions.
- ATR-based illustrative stop/target levels; review spread, slippage and candle completion before relying on signals.
- This starter records paper trades only. It contains no broker credentials, broker connection, order endpoint or live execution function.
- Starting capital is a virtual reference balance. The first prototype uses fixed simulated units and does not yet calculate INR-converted account equity or risk-sized lot quantities.
- This prototype is for research and testing, not investment advice.
""")
