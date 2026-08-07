"""通达信行情客户端：连接池 + 故障转移（参考 tdx-quant）。"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import Iterator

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

MAX_BARS = 800


def _market_code(symbol: str) -> tuple[int, str]:
    s = symbol.lower().replace("sh", "").replace("sz", "").replace("bj", "")
    if symbol.lower().startswith("sh") or s.startswith(("5", "6", "9")):
        return 1, s
    if symbol.lower().startswith("bj") or s.startswith(("4", "8")):
        return 2, s
    return 0, s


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
                raise ConnectionError("通达信重连失败")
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

    def get_kline(self, symbol: str, count: int = 800) -> pd.DataFrame:
        market, code = _market_code(symbol)
        count = min(count, MAX_BARS)
        with self.connect() as api:
            raw = api.get_security_bars(9, market, code, 0, count)
        if not raw:
            return pd.DataFrame()
        df = pd.DataFrame(raw)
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
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df["symbol"] = code
        df["source"] = "tdx"
        return df[["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]].dropna()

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
