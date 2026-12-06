"""纯 HTTP 行情源（腾讯 / 东方财富），线程安全、无 V8 依赖。

原实现用 akshare 的 `stock_zh_index_daily` 做指数兜底，它内部每次调用都 new 一个
`py_mini_racer.MiniRacer()`（V8）。两个同步线程并发首次初始化 V8 address pool 时，
libmini_racer 会直接 `Check failed: !pool->IsInitialized()` 触发 FATAL，整个进程
（含 FastAPI）被 abort —— 这就是 backend.log 里那次崩溃。

这里改用两个纯 HTTP 接口，返回 JSON / CSV，不创建任何 JS 运行时：
- 腾讯：`web.ifzq.gtimg.cn/appstock/app/kline/kline`（日线，单页 640 根，可往前翻页）
- 东财：`push2his.eastmoney.com/api/qt/stock/kline/get`（整段历史一次返回，含成交额）
两者都失败时才由 `ak_client` 走 akshare（并全局串行化，见 ak_client）。

所有请求走 per-thread `requests.Session`（连接复用），并对上游做熔断：
连续失败后短时间不再请求，避免一次断网/封 IP 让 5000+ 标的逐个超时。
"""

from __future__ import annotations

import json as _json
import logging
import random
import threading
import time
from datetime import datetime, timedelta

import pandas as pd
import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
EASTMONEY_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_LIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
SINA_KLINE_URL = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData"
)

# 腾讯单次最多返回 640 根日线
TENCENT_PAGE = 640

_OUT_COLS = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]


def _norm_date(v) -> str:
    return str(v)[:10]


def market_of(symbol: str) -> str:
    """CODE / CODE.SH → SH/SZ/BJ。"""
    s = (symbol or "").strip().upper()
    if "." in s:
        return s.rsplit(".", 1)[-1]
    code = s
    # 北交所（含 2025 年改号后的 920xxx）必须先判断，否则 92xxxx 会误判为沪市
    if code.startswith(("43", "83", "87", "88", "92", "4", "8")):
        return "BJ"
    if code.startswith(("60", "68", "90", "5", "9")):
        return "SH"
    return "SZ"


def tencent_symbol(symbol: str) -> str:
    s = (symbol or "").strip().upper()
    if "." in s:
        code, mkt = s.split(".", 1)
        return f"{mkt.lower()}{code}"
    return f"{market_of(s).lower()}{s}"


def eastmoney_secid(symbol: str) -> str:
    s = (symbol or "").strip().upper()
    if "." in s:
        code, mkt = s.split(".", 1)
    else:
        code, mkt = s, market_of(s)
    return f"{'1' if mkt == 'SH' else '0'}.{code}"


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=_OUT_COLS)


def _safe_date(s: str) -> datetime | None:
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d")
    except Exception:
        return None


class _CircuitBreaker:
    """连续失败 N 次后熔断 cooldown 秒。线程安全。"""

    def __init__(self, name: str, threshold: int = 3, cooldown: float = 120.0):
        self.name = name
        self.threshold = max(1, int(threshold))
        self.cooldown = float(cooldown)
        self._lock = threading.Lock()
        self._fails = 0
        self._open_until = 0.0
        self._logged = False

    def available(self) -> bool:
        with self._lock:
            return time.monotonic() >= self._open_until

    def ok(self) -> None:
        with self._lock:
            if self._fails or self._logged:
                self._logged = False
            self._fails = 0
            self._open_until = 0.0

    def fail(self, err: object = "") -> None:
        with self._lock:
            self._fails += 1
            if self._fails >= self.threshold and time.monotonic() >= self._open_until:
                self._open_until = time.monotonic() + self.cooldown
                self._logged = True
                logger.warning(
                    "%s 连续失败 %s 次，熔断 %.0fs：%s",
                    self.name,
                    self._fails,
                    self.cooldown,
                    str(err)[:160],
                )


class HttpKlineClient:
    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = float(timeout)
        self._local = threading.local()
        self.tencent_breaker = _CircuitBreaker("腾讯行情", threshold=4, cooldown=90)
        self.eastmoney_breaker = _CircuitBreaker("东财行情", threshold=3, cooldown=120)
        self.eastmoney_list_breaker = _CircuitBreaker("东财名录", threshold=3, cooldown=300)
        self.sina_breaker = _CircuitBreaker("新浪行情", threshold=4, cooldown=90)

    # ---------- transport ----------
    def _session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": _UA, "Accept": "*/*"})
            adapter = HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=0)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            self._local.session = sess
        return sess

    def _get_json(self, url: str, params: dict) -> dict:
        last: Exception | None = None
        for attempt in range(2):
            try:
                resp = self._session().get(url, params=params, timeout=self.timeout)
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                return resp.json()
            except Exception as e:  # noqa: BLE001 - 统一重试/熔断
                last = e
                if attempt == 0:
                    time.sleep(0.12 + random.random() * 0.18)
        raise last or RuntimeError("request failed")

    # ---------- 腾讯日线 ----------
    def fetch_tencent_kline(
        self,
        symbol: str,
        start_date: str | None = None,
        *,
        max_pages: int = 80,
    ) -> pd.DataFrame:
        """腾讯日线（不复权，与通达信口径一致）。

        每次最多 640 根，按 end 日期往前翻页，直到覆盖 start_date。
        """
        if not self.tencent_breaker.available():
            return _empty()
        tsym = tencent_symbol(symbol)
        start = _norm_date(start_date or "1990-01-01")
        end = datetime.now().strftime("%Y-%m-%d")
        frames: list[pd.DataFrame] = []
        collected = 0
        try:
            for _ in range(max(1, int(max_pages))):
                params = {"param": f"{tsym},day,{start},{end},{TENCENT_PAGE}"}
                payload = self._get_json(TENCENT_KLINE_URL, params)
                node = (payload or {}).get("data", {}).get(tsym) or {}
                rows = node.get("day") or []
                if not rows:
                    break
                part = pd.DataFrame(
                    [r[:6] for r in rows if isinstance(r, (list, tuple)) and len(r) >= 6],
                    columns=["trade_date", "open", "close", "high", "low", "volume"],
                )
                if part.empty:
                    break
                part = part[part["trade_date"].astype(str).str.len() >= 10]
                if part.empty:
                    break
                part["trade_date"] = part["trade_date"].astype(str).str.slice(0, 10)
                frames.append(part)
                collected += len(part)
                earliest = part["trade_date"].min()
                if earliest <= start or len(rows) < TENCENT_PAGE:
                    break
                dt = _safe_date(earliest)
                if dt is None:
                    break
                nxt = (dt - timedelta(days=1)).strftime("%Y-%m-%d")
                if nxt >= end:
                    break
                end = nxt
        except Exception as e:  # noqa: BLE001
            self.tencent_breaker.fail(e)
            if frames:
                # 已拿到部分数据（增量场景通常一页就够），照常返回
                logger.debug("腾讯分页中断 %s: %s", symbol, e)
            else:
                logger.debug("腾讯行情失败 %s: %s", symbol, e)
                return _empty()
        else:
            self.tencent_breaker.ok()

        if not frames:
            return _empty()
        df = pd.concat(frames, ignore_index=True)
        df = df.drop_duplicates(subset=["trade_date"], keep="first")
        df = df[df["trade_date"] >= start]
        if df.empty:
            return _empty()
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["open", "close"])
        if df.empty:
            return _empty()
        # 腾讯不返回成交额：置 0，load_panel 会退化为 (H+L+C)/3 的 VWAP 近似
        df["amount"] = 0.0
        df["symbol"] = symbol
        df["source"] = "tencent"
        return df.sort_values("trade_date").reset_index(drop=True)[_OUT_COLS]

    # ---------- 新浪日线 ----------
    def fetch_sina_kline(
        self,
        symbol: str,
        start_date: str | None = None,
        *,
        datalen: int = 1023,
    ) -> pd.DataFrame:
        """新浪日线（不复权）。单次最多约 1023 根，主要用于腾讯缺失的北交所标的。"""
        if not self.sina_breaker.available():
            return _empty()
        tsym = tencent_symbol(symbol)
        params = {"symbol": tsym, "scale": 240, "ma": "no", "datalen": int(datalen)}
        try:
            resp = self._session().get(SINA_KLINE_URL, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            body = (resp.text or "").strip()
            if not body or body == "null":
                self.sina_breaker.ok()
                return _empty()
            rows = _json.loads(body)
            if not isinstance(rows, list) or not rows:
                self.sina_breaker.ok()
                return _empty()
        except Exception as e:  # noqa: BLE001
            self.sina_breaker.fail(e)
            logger.debug("新浪行情失败 %s: %s", symbol, e)
            return _empty()
        self.sina_breaker.ok()

        records = []
        for r in rows:
            try:
                # 新浪 volume 单位是「股」，系统内统一为「手」
                records.append(
                    (
                        str(r["day"])[:10],
                        float(r["open"]),
                        float(r["high"]),
                        float(r["low"]),
                        float(r["close"]),
                        float(r["volume"]) / 100.0,
                    )
                )
            except Exception:
                continue
        if not records:
            return _empty()
        df = pd.DataFrame(
            records, columns=["trade_date", "open", "high", "low", "close", "volume"]
        )
        df["amount"] = 0.0
        df["symbol"] = symbol
        df["source"] = "sina"
        start = _norm_date(start_date or "1990-01-01")
        df = df[df["trade_date"] >= start]
        if df.empty:
            return _empty()
        return df.sort_values("trade_date").reset_index(drop=True)[_OUT_COLS]

    # ---------- 东财日线 ----------
    def fetch_eastmoney_kline(
        self,
        symbol: str,
        start_date: str | None = None,
        *,
        adjust: int = 0,
    ) -> pd.DataFrame:
        """东财日线，一次返回整段历史（含成交额）。adjust=0 不复权，1 前复权。"""
        if not self.eastmoney_breaker.available():
            return _empty()
        secid = eastmoney_secid(symbol)
        beg = _norm_date(start_date or "1990-01-01").replace("-", "")
        end = datetime.now().strftime("%Y%m%d")
        params = {
            "secid": secid,
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
            "klt": 101,
            "fqt": int(adjust),
            "beg": beg,
            "end": end,
            "ut": "7eea3edcaed734bea9cbfc24409ed989",
        }
        try:
            payload = self._get_json(EASTMONEY_KLINE_URL, params)
            data = (payload or {}).get("data") or {}
            klines = data.get("klines") or []
            if not klines:
                self.eastmoney_breaker.ok()
                return _empty()
            rows = []
            for line in klines:
                p = str(line).split(",")
                if len(p) < 7:
                    continue
                rows.append(
                    (
                        p[0][:10],
                        float(p[1]),
                        float(p[3]),
                        float(p[4]),
                        float(p[2]),
                        float(p[5]),
                        float(p[6]),
                    )
                )
        except Exception as e:  # noqa: BLE001
            self.eastmoney_breaker.fail(e)
            logger.debug("东财行情失败 %s: %s", symbol, e)
            return _empty()
        self.eastmoney_breaker.ok()
        if not rows:
            return _empty()
        df = pd.DataFrame(
            rows, columns=["trade_date", "open", "high", "low", "close", "volume", "amount"]
        )
        df["symbol"] = symbol
        df["source"] = "eastmoney"
        return df[_OUT_COLS]

    # ---------- 东财全 A 名录 ----------
    def fetch_eastmoney_universe(self) -> list[dict]:
        if not self.eastmoney_list_breaker.available():
            return []
        params = {
            "pn": 1,
            "pz": 6000,
            "po": 1,
            "np": 1,
            "fltt": 2,
            "invt": 2,
            "fid": "f3",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
            "fields": "f12,f13,f14",
        }
        try:
            payload = self._get_json(EASTMONEY_LIST_URL, params)
            diff = ((payload or {}).get("data") or {}).get("diff") or []
        except Exception as e:  # noqa: BLE001
            self.eastmoney_list_breaker.fail(e)
            logger.warning("东财名录失败: %s", e)
            return []
        self.eastmoney_list_breaker.ok()
        out: list[dict] = []
        for item in diff:
            code = str(item.get("f12") or "").strip()
            if len(code) != 6 or not code.isdigit():
                continue
            name = str(item.get("f14") or "").strip()
            mkt = "SH" if int(item.get("f13") or 0) == 1 else market_of(code)
            out.append({"symbol": code, "name": name, "market": mkt})
        return out


http_client = HttpKlineClient()
