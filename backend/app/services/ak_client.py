"""akshare 数据源（最后兜底）。

注意：akshare 内部有若干接口使用 `py_mini_racer`（V8）。V8 的 address pool 在
同一进程内只能初始化一次，多线程并发 new `MiniRacer()` 会让 libmini_racer 直接
FATAL abort（见 backend.log 的 `address_pool_manager.cc(67)`）。

因此这里：
1. 指数日线不再走 akshare 的 `stock_zh_index_daily`（那正是崩溃点）。
2. 所有 akshare 调用串行化（全局锁），彻底消除并发初始化 V8 的可能。
3. 个股/指数优先走纯 HTTP 源（http_source），akshare 仅作为最后一级兜底。
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime

import pandas as pd

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\d{6}$")
DEFAULT_START = "2010-01-01"

# 串行化所有 akshare 调用，避免 V8 并发初始化崩溃
_AK_LOCK = threading.RLock()

_OUT_COLS = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]


def fetch_kline(
    symbol: str,
    lookback_days: int = 0,
    start_date: str | None = None,
) -> pd.DataFrame:
    with _AK_LOCK:
        try:
            import akshare as ak
        except Exception as e:  # pragma: no cover
            logger.warning("akshare 导入失败: %s", e)
            return pd.DataFrame(columns=_OUT_COLS)

        end = datetime.now()
        if start_date:
            start_s = start_date.replace("-", "")[:8]
        elif lookback_days and lookback_days > 0:
            start_s = (end - pd.Timedelta(days=int(lookback_days * 1.6))).strftime("%Y%m%d")
        else:
            start_s = DEFAULT_START.replace("-", "")
        end_s = end.strftime("%Y%m%d")

        try:
            # 不复权：与通达信（raw）口径一致，避免增量时复权因子跳变
            df = ak.stock_zh_a_hist(
                symbol=symbol,
                period="daily",
                start_date=start_s,
                end_date=end_s,
                adjust="",
            )
        except Exception as e:
            logger.debug("akshare fetch failed %s: %s", symbol, e)
            return pd.DataFrame(columns=_OUT_COLS)

    if df is None or df.empty:
        return pd.DataFrame(columns=_OUT_COLS)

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
    out = df[_OUT_COLS].dropna()
    if start_date:
        out = out[out["trade_date"] >= start_date[:10]]
    return out.reset_index(drop=True)


def fetch_index_kline(
    symbol: str,
    lookback_days: int = 0,
    start_date: str | None = None,
) -> pd.DataFrame:
    """指数日线兜底：先东财直连，再腾讯，最后才是 akshare。

    这里绝不调用 akshare 的 `stock_zh_index_daily`（它正是 V8 崩溃来源）。
    """
    from .http_source import http_client

    for fetch in (
        lambda: http_client.fetch_eastmoney_kline(symbol, start_date=start_date),
        lambda: http_client.fetch_tencent_kline(symbol, start_date=start_date),
    ):
        try:
            df = fetch()
            if df is not None and not df.empty:
                return df
        except Exception as e:  # noqa: BLE001
            logger.debug("index http fallback failed %s: %s", symbol, e)

    with _AK_LOCK:
        try:
            import akshare as ak

            from .indices import to_ak_index_symbol

            df = ak.stock_zh_index_daily_tx(symbol=to_ak_index_symbol(symbol))
        except Exception as e:
            logger.debug("akshare index fetch failed %s: %s", symbol, e)
            return pd.DataFrame(columns=_OUT_COLS)

    if df is None or df.empty:
        return pd.DataFrame(columns=_OUT_COLS)
    if "date" in df.columns:
        df = df.rename(columns={"date": "trade_date"})
    elif "日期" in df.columns:
        df = df.rename(columns={"日期": "trade_date"})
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
    out = df[_OUT_COLS].dropna(subset=["trade_date", "close"])
    cut = (start_date or DEFAULT_START)[:10]
    out = out[out["trade_date"] >= cut]
    return out.reset_index(drop=True)


def fetch_spot_names() -> dict[str, str]:
    rows = list_a_share_universe()
    return {r["symbol"]: r["name"] for r in rows}


def list_a_share_universe() -> list[dict]:
    """全市场 A 股代码（沪/深/北）。"""
    with _AK_LOCK:
        try:
            import akshare as ak

            df = ak.stock_info_a_code_name()
        except Exception as e:
            logger.warning("akshare stock_info_a_code_name failed: %s", e)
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
