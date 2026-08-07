"""akshare 数据源（通达信失败时兜底）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

import pandas as pd

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\d{6}$")


def fetch_kline(symbol: str, lookback_days: int = 800) -> pd.DataFrame:
    import akshare as ak

    end = datetime.now()
    start = end - timedelta(days=int(lookback_days * 1.6))
    start_s = start.strftime("%Y%m%d")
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
    return df[cols].dropna().tail(lookback_days)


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
