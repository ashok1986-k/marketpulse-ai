"""Read-only Quotex OTC candle adapter for MarketPulse AI.

This module fetches market data only. It has no Quotex login, session,
broker connection, or order-placement functionality.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

OTCFEED_BASE_URL = "https://otcfeed.com"
IST = ZoneInfo("Asia/Kolkata")
TIMEFRAME = "5m"
DEFAULT_OTC_SYMBOLS = [
    "EURUSD_otc",
    "GBPUSD_otc",
    "USDJPY_otc",
    "AUDUSD_otc",
    "XAUUSD_otc",
]


class OTCFeedError(RuntimeError):
    """Raised when the independent OTC data feed cannot provide safe data."""


def get_otc_api_key() -> str:
    """Read the key from environment only; never place it in source code."""
    return os.getenv("OTCFEED_API_KEY", "").strip()


def fetch_otc_symbols(api_key: str | None = None, timeout: int = 15) -> list[dict[str, Any]]:
    """Return the provider's symbol catalogue (no key required by docs)."""
    try:
        response = requests.get(
            f"{OTCFEED_BASE_URL}/v1/brokers/quotex/symbols",
            headers={"Authorization": f"Bearer {(api_key or get_otc_api_key()).strip()}"},
            timeout=timeout,
        )
        if response.status_code == 429:
            raise OTCFeedError("OTCFeed symbol catalogue rate limit reached.")
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise OTCFeedError(f"Could not load OTC symbol list: {exc}") from exc

    symbols = payload.get("symbols")
    if not isinstance(symbols, list):
        raise OTCFeedError("OTCFeed returned an unexpected symbol-list response.")
    return symbols


def fetch_otc_candles(
    symbol: str,
    api_key: str | None = None,
    limit: int = 200,
    timeout: int = 20,
) -> tuple[pd.DataFrame, dict[str, str]]:
    """Fetch complete 5-minute candles and convert candle times to IST.

    Returns (dataframe, quota_headers). The caller should cache successful
    results and display quota headers so the 50-request free daily limit is
    visible. Do not retry daily-quota 429 responses.
    """
    key = (api_key or get_otc_api_key()).strip()
    if not key:
        raise OTCFeedError(
            "OTCFEED_API_KEY is missing. Add it to the backend environment."
        )
    if not symbol.endswith("_otc"):
        raise OTCFeedError("Select a Quotex OTC symbol ending in '_otc'.")
    if not 1 <= int(limit) <= 5000:
        raise OTCFeedError("Candle limit must be between 1 and 5000.")

    try:
        response = requests.get(
            f"{OTCFEED_BASE_URL}/v1/candles",
            params={"symbol": symbol, "tf": TIMEFRAME, "limit": int(limit), "broker": "quotex"},
            headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise OTCFeedError(f"OTCFeed connection failed: {exc}") from exc

    quota = {
        name: response.headers.get(name, "")
        for name in (
            "X-RateLimit-Remaining",
            "X-RateLimit-Limit-Day",
            "X-RateLimit-Remaining-Day",
            "X-RateLimit-Reset-Day",
            "Retry-After",
        )
    }

    if response.status_code == 403:
        raise OTCFeedError(
            "OTCFeed refused this symbol. The free plan permits only five "
            "different symbols per account per day; check today's pair limit."
        )
    if response.status_code == 429:
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        code = detail.get("code", "")
        if code == "daily_quota_exceeded":
            raise OTCFeedError(
                "OTCFeed daily free quota (50 requests) is exhausted. "
                "Do not retry until the provider's UTC daily reset."
            )
        retry = response.headers.get("Retry-After", "later")
        raise OTCFeedError(
            f"OTCFeed request limit reached. Retry after {retry} seconds."
        )
    if response.status_code >= 400:
        raise OTCFeedError(
            f"OTCFeed returned HTTP {response.status_code}: "
            f"{response.text[:250]}"
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise OTCFeedError("OTCFeed returned invalid JSON.") from exc

    if not payload.get("ok"):
        raise OTCFeedError(
            f"OTCFeed error: {payload.get('error', 'unknown provider error')}"
        )

    candles = payload.get("candles")
    if not isinstance(candles, list) or not candles:
        raise OTCFeedError(
            "No OTC candles are available. The pair may be closed or have a data gap."
        )

    df = pd.DataFrame(candles)
    required = {"time", "open", "high", "low", "close", "complete"}
    if not required.issubset(df.columns):
        raise OTCFeedError("OTCFeed candle response is missing required fields.")

    # Only completed 5-minute candles may generate signals.
    df = df[df["complete"].astype(bool)].copy()
    if df.empty:
        raise OTCFeedError("No completed 5-minute OTC candles are available.")

    df["datetime_utc"] = pd.to_datetime(
        pd.to_numeric(df["time"], errors="coerce"),
        unit="s",
        utc=True,
    )
    df["datetime_ist"] = df["datetime_utc"].dt.tz_convert(IST)
    for column in ("open", "high", "low", "close"):
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(
        subset=["datetime_utc", "open", "high", "low", "close"]
    )
    df = df.sort_values("datetime_utc").reset_index(drop=True)

    if len(df) < 60:
        raise OTCFeedError(
            f"Only {len(df)} completed candles received; at least 60 are "
            "required for the current indicator calculation."
        )

    return df, quota


def utc_now_ist_label() -> str:
    """Current wall-clock time formatted for the dashboard."""
    return datetime.now(timezone.utc).astimezone(IST).strftime(
        "%d-%m-%Y %I:%M:%S %p IST"
    )
