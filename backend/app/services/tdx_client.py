"""通达信行情客户端：连接池 + 故障转移（参考 tdx-quant）。"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import Callable, Iterator

import pandas as pd

logger = logging.getLogger(__name__)

FALLBACK_HOSTS = [
    ("119.147.212.81", 7709),
    ("123.125.108.24", 7709),
    ("115.238.56.198", 7709),
    ("218.75.126.9", 7709),
    ("124.160.88.183", 7709),
    ("14.215.128.18", 7709),
    ("180.153.18.170", 7709),
]

# pytdx 单次上限
MAX_BARS = 800
# 2010 至今约 4000 交易日，留足余量
MAX_PAGES = 12


def _market_code(symbol: str) -> tuple[int, str]:
    s = symbol.lower().replace("sh", "").replace("sz", "").replace("bj", "")
    if symbol.lower().startswith("sh") or s.startswith(("5", "6", "9")):
        return 1, s
    if symbol.lower().startswith("bj") or s.startswith(("4", "8")):
        return 2, s
    return 0, s


def _normalize_bars(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.rename(
        columns={
            "datetime": "trade_date",
            "open": "open",
            "high": "high",
            "low": "low",
            "close": "close",
            "vol": "volume",
            "amount": "amount",
        }
    )
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low", "close", "volume", "amount"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if "amount" not in df.columns:
        df["amount"] = 0.0
    df["symbol"] = symbol
    df["source"] = "tdx"
    cols = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]
    return df[cols].dropna(subset=["trade_date", "close"])


class TdxClient:
    def __init__(self) -> None:
        self._api = None
        self._host: tuple[str, int] | None = None

    def _probe(self) -> tuple[str, int] | None:
        try:
            from pytdx.hq import TdxHq_API
        except ImportError as e:
            raise RuntimeError("pytdx 未安装") from e

        def check(host_port: tuple[str, int]) -> tuple[str, int] | None:
            host, port = host_port
            api = TdxHq_API(multithread=True, raise_exception=False)
            try:
                if api.connect(host, port, time_out=2):
                    bars = api.get_security_bars(9, 1, "600519", 0, 1)
                    api.disconnect()
                    if bars:
                        return host, port
            except Exception:
                try:
                    api.disconnect()
                except Exception:
                    pass
            return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(check, hp) for hp in FALLBACK_HOSTS]
            for fut in as_completed(futs):
                hit = fut.result()
                if hit:
                    return hit
        return None

    @contextmanager
    def connect(self) -> Iterator:
        from pytdx.hq import TdxHq_API

        if self._host is None:
            self._host = self._probe()
        if self._host is None:
            raise ConnectionError("通达信服务器不可用")

        api = TdxHq_API(multithread=True, raise_exception=False)
        host, port = self._host
        if not api.connect(host, port, time_out=3):
            self._host = self._probe()
            if self._host is None:
                raise ConnectionError("通达信服务器不可用")
            host, port = self._host
            if not api.connect(host, port, time_out=3):
                raise ConnectionError("通达信连接失败")
        try:
            yield api
        finally:
            try:
                api.disconnect()
            except Exception:
                pass

    def _paged_kline(
        self,
        fetch_page: Callable[[object, int, int], list | None],
        symbol_out: str,
        start_date: str | None = None,
        max_pages: int = MAX_PAGES,
    ) -> pd.DataFrame:
        """按 offset 分页拉取日线，直至早于 start_date 或无更多数据。"""
        chunks: list[pd.DataFrame] = []
        offset = 0
        for _ in range(max_pages):
            raw: list = []
            # 每页独立连接，避免并发同步时长连接中断导致只拿到首屏 800 根
            try:
                with self.connect() as api:
                    raw = fetch_page(api, offset, MAX_BARS) or []
            except Exception as e:
                logger.warning("tdx page offset=%s failed for %s: %s", offset, symbol_out, e)
                break
            if not raw:
                break
            part = _normalize_bars(pd.DataFrame(raw), symbol_out)
            if part.empty:
                break
            chunks.append(part)
            oldest = str(part["trade_date"].min())
            if start_date and oldest <= start_date:
                break
            if len(raw) < MAX_BARS:
                break
            offset += MAX_BARS

        if not chunks:
            return pd.DataFrame()
        df = pd.concat(chunks, ignore_index=True)
        df = df.drop_duplicates(subset=["trade_date"], keep="last")
        if start_date:
            df = df[df["trade_date"] >= start_date]
        return df.sort_values("trade_date").reset_index(drop=True)

    def get_kline(
        self,
        symbol: str,
        count: int = 800,
        start_date: str | None = None,
    ) -> pd.DataFrame:
        market, code = _market_code(symbol)

        def fetch_page(api, offset: int, n: int):
            return api.get_security_bars(9, market, code, offset, n)

        if start_date:
            return self._paged_kline(fetch_page, code, start_date=start_date)

        # 兼容旧调用：单页最多 800
        count = min(count, MAX_BARS)
        with self.connect() as api:
            raw = fetch_page(api, 0, count) or []
        return _normalize_bars(pd.DataFrame(raw), code) if raw else pd.DataFrame()

    def get_index_kline(
        self,
        symbol: str,
        count: int = 800,
        start_date: str | None = None,
    ) -> pd.DataFrame:
        """指数 K 线。symbol 形如 000300.SH / 399006.SZ。"""
        from .indices import parse_index_symbol

        code, mkt = parse_index_symbol(symbol)
        market = 1 if mkt == "SH" else (0 if mkt == "SZ" else 2)

        def fetch_page(api, offset: int, n: int):
            return api.get_index_bars(9, market, code, offset, n)

        if start_date:
            return self._paged_kline(fetch_page, symbol, start_date=start_date)

        count = min(count, MAX_BARS)
        with self.connect() as api:
            raw = fetch_page(api, 0, count) or []
        return _normalize_bars(pd.DataFrame(raw), symbol) if raw else pd.DataFrame()

    def list_stocks(self, limit: int = 100) -> list[dict]:
        with self.connect() as api:
            rows = []
            for market in (0, 1):
                data = api.get_security_list(market, 0) or []
                for item in data:
                    code = str(item.get("code", ""))
                    name = str(item.get("name", ""))
                    if not code or len(code) != 6:
                        continue
                    if market == 1 and not code.startswith(("60", "68")):
                        continue
                    if market == 0 and not code.startswith(("00", "30")):
                        continue
                    rows.append({"symbol": code, "name": name, "market": "SH" if market == 1 else "SZ"})
                    if len(rows) >= limit:
                        return rows
            return rows


tdx_client = TdxClient()
