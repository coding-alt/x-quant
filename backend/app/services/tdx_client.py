"""通达信行情客户端：per-thread 长连接 + 熔断 + 故障转移。

原实现有两个致命性能问题：
1. `_paged_kline` 每一页都新建 TCP 连接（4000 根日线 = 5 次握手），全市场同步时
   是数万次连接；
2. `_probe()` 只在 `self._host is None` 时调用，但探测失败时它仍然是 None，
   于是**每一个标的**都会重新并发探测 7 台服务器（每台 2s 超时）。TDX 不可用时，
   5000 个标的 × 每次 ~2s 的探测，直接把同步拖成数小时。

现在：探测结果（含失败）带冷却缓存；连接按线程复用；失败才重建；页面共享连接。
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import Callable, Iterator

import pandas as pd

from ..config import settings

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

_OUT_COLS = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]


def _market_code(symbol: str) -> tuple[int, str]:
    s = symbol.lower().replace("sh", "").replace("sz", "").replace("bj", "")
    # 北交所在 pytdx 为 market=2；920xxx 改号后仍属北交所
    if symbol.lower().startswith("bj") or s.startswith(("43", "83", "87", "88", "92", "4", "8")):
        return 2, s
    if symbol.lower().startswith("sh") or s.startswith(("5", "6", "9")):
        return 1, s
    return 0, s


def _normalize_bars(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=_OUT_COLS)
    df = df.rename(
        columns={
            "datetime": "trade_date",
            "vol": "volume",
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
    return df[_OUT_COLS].dropna(subset=["trade_date", "close"])


class TdxClient:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._probe_lock = threading.Lock()
        self._local = threading.local()
        self._host: tuple[str, int] | None = None
        self._blocked_until = 0.0
        self._last_error = ""
        self._logged_down = False

    # ---------- 熔断 ----------
    def available(self) -> bool:
        with self._lock:
            return time.monotonic() >= self._blocked_until

    def status(self) -> dict:
        with self._lock:
            return {
                "host": f"{self._host[0]}:{self._host[1]}" if self._host else None,
                "available": time.monotonic() >= self._blocked_until,
                "cooldown": max(0.0, round(self._blocked_until - time.monotonic(), 1)),
                "error": self._last_error,
            }

    def _mark_down(self, err: object) -> None:
        with self._lock:
            self._host = None
            self._last_error = str(err)[:200]
            self._blocked_until = time.monotonic() + max(5.0, float(settings.tdx_cooldown_seconds))
            if not self._logged_down:
                self._logged_down = True
                logger.warning(
                    "通达信不可用，%.0fs 内跳过（后续自动切换 HTTP 源）：%s",
                    float(settings.tdx_cooldown_seconds),
                    self._last_error,
                )

    def _mark_up(self, host: tuple[str, int]) -> None:
        with self._lock:
            self._host = host
            self._blocked_until = 0.0
            self._last_error = ""
            self._logged_down = False

    # ---------- 探测 ----------
    def _probe(self) -> tuple[str, int] | None:
        try:
            from pytdx.hq import TdxHq_API
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("pytdx 未安装") from e

        timeout = max(0.5, float(settings.tdx_probe_timeout))

        def check(host_port: tuple[str, int]) -> tuple[str, int] | None:
            host, port = host_port
            api = TdxHq_API(multithread=False, raise_exception=False)
            try:
                if api.connect(host, port, time_out=timeout):
                    bars = api.get_security_bars(9, 1, "600519", 0, 1)
                    if bars:
                        return host, port
            except Exception:
                pass
            finally:
                try:
                    api.disconnect()
                except Exception:
                    pass
            return None

        # 只并发探测一次；失败后进入冷却，不再逐标的重复探测
        pool = ThreadPoolExecutor(max_workers=min(7, len(FALLBACK_HOSTS)))
        try:
            futs = [pool.submit(check, hp) for hp in FALLBACK_HOSTS]
            for fut in as_completed(futs):
                hit = fut.result()
                if hit:
                    for f in futs:
                        f.cancel()
                    return hit
            return None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    # ---------- 连接 ----------
    def _new_api(self):
        from pytdx.hq import TdxHq_API

        return TdxHq_API(multithread=False, raise_exception=False)

    def _open(self):
        if not self.available():
            raise ConnectionError("通达信处于熔断冷却期")
        if self._host is None:
            # 只允许一个线程探测；其余线程等待结果，避免并发探活打爆网络
            with self._probe_lock:
                if not self.available():
                    raise ConnectionError("通达信处于熔断冷却期")
                if self._host is None:
                    hit = self._probe()
                    if hit is None:
                        self._mark_down("探测所有服务器失败")
                        raise ConnectionError("通达信服务器不可用")
                    self._mark_up(hit)

        api = self._new_api()
        host, port = self._host
        if not api.connect(host, port, time_out=max(1.0, float(settings.tdx_probe_timeout))):
            self._mark_down(f"连接 {host}:{port} 失败")
            raise ConnectionError("通达信连接失败")
        return api

    @contextmanager
    def connect(self) -> Iterator:
        """借用本线程的长连接；异常时断开并重建一次。"""
        api = getattr(self._local, "api", None)
        if api is None or getattr(api, "client", None) is None:
            api = self._open()
            self._local.api = api
        try:
            yield api
        except Exception:
            try:
                api.disconnect()
            except Exception:
                pass
            self._local.api = None
            raise

    def close(self) -> None:
        api = getattr(self._local, "api", None)
        if api is not None:
            try:
                api.disconnect()
            except Exception:
                pass
            self._local.api = None

    # ---------- 分页拉取 ----------
    def _paged_kline(
        self,
        fetch_page: Callable[[object, int, int], list | None],
        symbol_out: str,
        start_date: str | None = None,
        max_pages: int = MAX_PAGES,
    ) -> pd.DataFrame:
        """同一连接内按 offset 分页拉取，直至早于 start_date 或无更多数据。"""
        chunks: list[pd.DataFrame] = []
        offset = 0
        with self.connect() as api:
            for _ in range(max(1, int(max_pages))):
                try:
                    raw = fetch_page(api, offset, MAX_BARS) or []
                except Exception as e:
                    # 长连接可能被服务端断开：重连后重试当前页，并把新连接留给后续页
                    try:
                        api.disconnect()
                    except Exception:
                        pass
                    self._local.api = None
                    try:
                        api = self._open()
                        self._local.api = api
                        raw = fetch_page(api, offset, MAX_BARS) or []
                    except Exception as e2:
                        logger.debug("tdx reconnect failed %s: %s / %s", symbol_out, e, e2)
                        self._mark_down(e)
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
            return pd.DataFrame(columns=_OUT_COLS)
        df = pd.concat(chunks, ignore_index=True)
        df = df.drop_duplicates(subset=["trade_date"], keep="last")
        if start_date:
            df = df[df["trade_date"] >= start_date]
        return df.sort_values("trade_date").reset_index(drop=True)[_OUT_COLS]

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
        return _normalize_bars(pd.DataFrame(raw), code) if raw else pd.DataFrame(columns=_OUT_COLS)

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
        return _normalize_bars(pd.DataFrame(raw), symbol) if raw else pd.DataFrame(columns=_OUT_COLS)

    def list_stocks(self, limit: int = 6000) -> list[dict]:
        """分页拉取沪深名录（每页 1000）。"""
        rows: list[dict] = []
        with self.connect() as api:
            for market, prefix_ok in ((1, ("60", "68")), (0, ("00", "30"))):
                total = int(api.get_security_count(market) or 0)
                start = 0
                while start < total and len(rows) < limit:
                    data = api.get_security_list(market, start) or []
                    if not data:
                        break
                    for item in data:
                        code = str(item.get("code", ""))
                        if len(code) != 6 or not code.startswith(prefix_ok):
                            continue
                        rows.append(
                            {
                                "symbol": code,
                                "name": str(item.get("name", "")),
                                "market": "SH" if market == 1 else "SZ",
                            }
                        )
                        if len(rows) >= limit:
                            break
                    start += len(data)
                    if len(data) < 1000:
                        break
        return rows


tdx_client = TdxClient()
