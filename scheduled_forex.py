"""Scheduled Forex signal generator for MarketPulse AI.

Read-only Twelve Data market access. Signals are generated on a 10-minute
IST cadence, one minute before the planned paper entry. No broker integration.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
API_URL = "https://api.twelvedata.com/time_series"
INTERVAL = "5min"
OUTPUT_SIZE = 150
DEFAULT_SYMBOLS = ["GBP/USD", "EUR/USD", "USD/JPY", "AUD/USD", "USD/CAD", "GBP/JPY", "EUR/JPY"]


def configured_symbols() -> list[str]:
    raw = os.getenv("FOREX_SYMBOLS", ",".join(DEFAULT_SYMBOLS))
    symbols = [item.strip().upper() for item in raw.split(",") if item.strip()]
    # Keep this a Forex-only scheduler; OTC and XAU/USD use separate feeds.
    symbols = [item for item in symbols if "/" in item and item != "XAU/USD"]
    return symbols or DEFAULT_SYMBOLS


def fetch_completed_candles(symbol: str, api_key: str, now_utc: datetime) -> pd.DataFrame:
    response = requests.get(
        API_URL,
        params={
            "symbol": symbol,
            "interval": INTERVAL,
            "outputsize": OUTPUT_SIZE,
            "format": "JSON",
            "timezone": "UTC",
        },
        headers={"Authorization": f"apikey {api_key}"},
        timeout=25,
    )
    if response.status_code == 429:
        raise RuntimeError("Twelve Data rate limit reached; stopping this run.")
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") == "error":
        raise RuntimeError(payload.get("message", "Twelve Data API error"))
    values = payload.get("values") or []
    if not values:
        raise RuntimeError("No candle data returned.")

    frame = pd.DataFrame(values)
    for col in ("open", "high", "low", "close"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame["datetime"] = pd.to_datetime(frame["datetime"], utc=True, errors="coerce")
    frame = frame.dropna(subset=["datetime", "open", "high", "low", "close"])
    # Twelve Data timestamps represent candle open time. Exclude any candle
    # whose five-minute interval has not fully elapsed.
    frame = frame[frame["datetime"] + pd.Timedelta(minutes=5) <= now_utc]
    frame = frame.sort_values("datetime").reset_index(drop=True)
    if len(frame) < 60:
        raise RuntimeError(f"Only {len(frame)} completed candles available.")
    return frame


def indicators(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.copy()
    close = df["close"]
    df["ema9"] = close.ewm(span=9, adjust=False).mean()
    df["ema20"] = close.ewm(span=20, adjust=False).mean()
    df["ema50"] = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    df["rsi"] = 100 - 100 / (1 + rs)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    df["macd"] = ema12 - ema26
    df["macd_signal"] = df["macd"].ewm(span=9, adjust=False).mean()
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0)
    atr_safe = df["atr"].replace(0, float("nan"))
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe
    di_sum = (plus_di + minus_di).replace(0, float("nan"))
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    df["adx"] = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return df


def build_signal(symbol: str, df: pd.DataFrame, signal_at: datetime) -> dict:
    row = indicators(df).iloc[-1]
    required = ["ema9", "ema20", "ema50", "rsi", "macd", "macd_signal", "atr", "adx"]
    if row[required].isna().any() or float(row["atr"]) <= 0:
        raise RuntimeError("Indicator values are incomplete.")

    buy = 0
    sell = 0
    if row["ema9"] > row["ema20"] > row["ema50"]:
        buy += 20
    if row["ema9"] < row["ema20"] < row["ema50"]:
        sell += 20
    if row["rsi"] > 55:
        buy += 15
    if row["rsi"] < 45:
        sell += 15
    if row["macd"] > row["macd_signal"]:
        buy += 15
    if row["macd"] < row["macd_signal"]:
        sell += 15
    # Match Windows marketpulse_core.py: ADX strength adds 15 to both scores.
    if row["adx"] > 20:
        buy += 15
        sell += 15

    direction = "WAIT"
    score = max(buy, sell)
    # Match Windows decision order and threshold exactly.
    if buy >= 65:
        direction = "BUY"
    elif sell >= 65:
        direction = "SELL"

    entry_at = signal_at + timedelta(minutes=1)
    expiry_at = entry_at + timedelta(minutes=5)
    candle_at = row["datetime"].to_pydatetime().astimezone(IST)
    return {
        "symbol": symbol,
        "signal": direction,
        "score": int(score),
        "reference_price": round(float(row["close"]), 6),
        "rsi": round(float(row["rsi"]), 2),
        "adx": round(float(row["adx"]), 2),
        "completed_candle_time_ist": candle_at.strftime("%Y-%m-%d %I:%M:%S %p IST"),
        "signal_generated_at_ist": signal_at.astimezone(IST).strftime("%Y-%m-%d %I:%M:%S %p IST"),
        "planned_entry_at_ist": entry_at.astimezone(IST).strftime("%Y-%m-%d %I:%M:%S %p IST"),
        "planned_expiry_at_ist": expiry_at.astimezone(IST).strftime("%Y-%m-%d %I:%M:%S %p IST"),
        "expiry_minutes": 5,
        "mode": "PAPER_ONLY",
        "price_note": "Reference is the latest completed candle close, not a guaranteed executable entry quote.",
    }


def send_telegram(message: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": True},
        timeout=20,
    )
    response.raise_for_status()


def main() -> int:
    now = datetime.now(UTC)
    now_ist = now.astimezone(IST)
    # Only run at :04, :14, :24, :34, :44, :54 IST (one minute before
    # planned entries at :05, :15, :25, :35, :45, :55).
    if now_ist.minute % 10 != 4:
        print(f"Skipped: current IST minute is {now_ist:%M}; expected minute ending in 4.")
        return 0

    api_key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
    if not api_key:
        print("ERROR: TWELVE_DATA_API_KEY secret is not configured.", file=sys.stderr)
        return 2

    # Align the signal to the minute boundary, avoiding second-level drift.
    signal_at = now.replace(second=0, microsecond=0)
    results = []
    errors = []
    for symbol in configured_symbols():
        try:
            candles = fetch_completed_candles(symbol, api_key, now)
            results.append(build_signal(symbol, candles, signal_at))
        except Exception as exc:
            errors.append({"symbol": symbol, "error": str(exc)})
            if "rate limit" in str(exc).lower():
                break

    payload = {
        "generated_at_ist": signal_at.astimezone(IST).isoformat(),
        "schedule": "Every 10 minutes; signal 1 minute before planned entry",
        "timeframe": "5min",
        "expiry_minutes": 5,
        "mode": "PAPER_ONLY",
        "signals": results,
        "errors": errors,
        "warning": "Signals are rule-based and not guaranteed. No broker orders are sent.",
    }
    Path("signal-output.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "MARKETPULSE AI — FOREX PAPER SIGNALS",
        f"Generated: {signal_at.astimezone(IST):%d-%m-%Y %I:%M %p} IST",
        "Entry: one minute later | Paper expiry: five minutes",
        "",
    ]
    for item in results:
        lines.append(
            f"{item['symbol']}: {item['signal']} ({item['score']}/65) | "
            f"Reference {item['reference_price']} | Entry {item['planned_entry_at_ist']} | "
            f"Expiry {item['planned_expiry_at_ist']}"
        )
    for item in errors:
        lines.append(f"{item['symbol']}: DATA ERROR — {item['error']}")
    message = "\n".join(lines)
    print(message)
    try:
        send_telegram(message)
    except Exception as exc:
        print(f"Telegram notification failed: {exc}", file=sys.stderr)
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
