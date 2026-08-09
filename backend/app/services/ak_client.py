"""akshare 数据源（通达信失败时兜底）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime

import pandas as pd

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\d{6}$")
DEFAULT_START = "2010-01-01"


def fetch_kline(
    symbol: str,
    lookback_days: int = 0,
    start_date: str | None = None,
) -> pd.DataFrame:
    import akshare as ak

    end = datetime.now()
    if start_date:
        start_s = start_date.replace("-", "")[:8]
    elif lookback_days and lookback_days > 0:
        start_s = (end - pd.Timedelta(days=int(lookback_days * 1.6))).strftime("%Y%m%d")
    else:
        start_s = DEFAULT_START.replace("-", "")
    end_s = end.strftime("%Y%m%d")

    try:
        df = ak.stock_zh_a_hist(
            symbol=symbol,
            period="daily",
            start_date=start_s,
            end_date=end_s,
            adjust="qfq",
        )
    except Exception as e:
        logger.warning("akshare fetch failed %s: %s", symbol, e)
        return pd.DataFrame()

    if df is None or df.empty:
        return pd.DataFrame()

    rename = {
        "日期": "trade_date",
        "开盘": "open",
        "收盘": "close",
        "最高": "high",
        "最低": "low",
        "成交量": "volume",
        "成交额": "amount",
    }
    df = df.rename(columns=rename)
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low", "close", "volume", "amount"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["symbol"] = symbol
    df["source"] = "akshare"
    cols = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]
    out = df[cols].dropna()
    if start_date:
        out = out[out["trade_date"] >= start_date[:10]]
    return out.reset_index(drop=True)


def fetch_index_kline(
    symbol: str,
    lookback_days: int = 0,
    start_date: str | None = None,
) -> pd.DataFrame:
    """拉取指数日线。symbol 形如 000300.SH。"""
    import akshare as ak

    from .indices import to_ak_index_symbol

    ak_sym = to_ak_index_symbol(symbol)
    try:
        df = ak.stock_zh_index_daily(symbol=ak_sym)
    except Exception as e:
        logger.warning("akshare index fetch failed %s (%s): %s", symbol, ak_sym, e)
        return pd.DataFrame()

    if df is None or df.empty:
        return pd.DataFrame()

    # 兼容 date / 日期
    if "date" in df.columns:
        df = df.rename(columns={"date": "trade_date"})
    elif "日期" in df.columns:
        df = df.rename(
            columns={
                "日期": "trade_date",
                "开盘": "open",
                "收盘": "close",
                "最高": "high",
                "最低": "low",
                "成交量": "volume",
            }
        )
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low", "close", "volume"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if "amount" not in df.columns:
        df["amount"] = 0.0
    else:
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df["symbol"] = symbol
    df["source"] = "akshare"
    cols = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]
    out = df[cols].dropna(subset=["trade_date", "close"])
    cut = (start_date or DEFAULT_START)[:10]
    out = out[out["trade_date"] >= cut]
    if lookback_days and lookback_days > 0 and not start_date:
        out = out.tail(lookback_days)
    return out.reset_index(drop=True)


def fetch_spot_names() -> dict[str, str]:
    rows = list_a_share_universe()
    return {r["symbol"]: r["name"] for r in rows}


def list_a_share_universe() -> list[dict]:
    """全市场 A 股代码（沪/深/北，含主板/创业板/科创板）。"""
    import akshare as ak

    try:
        df = ak.stock_info_a_code_name()
    except Exception as e:
        logger.warning("akshare stock_info_a_code_name failed: %s", e)
        try:
            spot = ak.stock_zh_a_spot_em()
            df = spot[["代码", "名称"]].rename(columns={"代码": "code", "名称": "name"})
        except Exception as e2:
            logger.warning("akshare spot fallback failed: %s", e2)
            return []

    code_col = "code" if "code" in df.columns else ("代码" if "代码" in df.columns else None)
    name_col = "name" if "name" in df.columns else ("名称" if "名称" in df.columns else None)
    if not code_col or not name_col:
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for code, name in zip(df[code_col].astype(str), df[name_col].astype(str)):
        code = code.strip()
        if not _CODE_RE.match(code) or code in seen:
            continue
        # 过滤明显非股票号段（如部分基金/债券前缀）
        if not code.startswith(("00", "30", "60", "68", "43", "83", "87", "92")):
            continue
        seen.add(code)
        if code.startswith(("60", "68")):
            market = "SH"
        elif code.startswith(("00", "30")):
            market = "SZ"
        else:
            market = "BJ"
        out.append({"symbol": code, "name": name.strip(), "market": market})
    out.sort(key=lambda x: x["symbol"])
    return out
