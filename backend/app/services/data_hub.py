"""多源行情同步：TDX 优先，纯 HTTP 源兜底；默认同步全 A。

性能/稳定性要点（相对旧实现）：
- 抓取（多线程，网络 IO）与写库（单线程批量事务）分离，避免 SQLite 写锁互相打架；
- 批量 `INSERT OR REPLACE` executemany，替代逐行 ORM 对象 + 每标的 commit；
- 数据源按「通达信 → 东财 → 腾讯 → akshare」逐级降级，每个源都有熔断；
- 不再使用 akshare 的指数接口（py_mini_racer / V8，多线程会 FATAL abort 整个进程）；
- 进度/统计按 TTL 缓存，前端 1s 轮询不会触发千万级表的 count(*)。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, optimize_db
from ..models import ComputeJob, DailyBar, Instrument, SyncJob
from ..timeutil import clock_cn, now_cn, today_cn
from . import ak_client
from . import runtime_guard
from .http_source import http_client
from .indices import MAJOR_INDICES, is_index_symbol
from .tdx_client import tdx_client
from .universe import board_like_sql, board_of, boards_for_keys, search_patterns_for_query

logger = logging.getLogger(__name__)

_sync_lock = threading.Lock()
_active_job_id: int | None = None
_stats_lock = threading.Lock()
_stats_cache: dict | None = None
_stats_cache_at: float = 0.0
_universe_lock = threading.Lock()
_universe_cache: tuple[float, list[dict]] | None = None


# --------------------------------------------------------------------------- #
# 缓存
# --------------------------------------------------------------------------- #
def invalidate_stats_cache() -> None:
    global _stats_cache, _stats_cache_at
    with _stats_lock:
        _stats_cache = None
        _stats_cache_at = 0.0


def invalidate_date_range_cache() -> None:
    """同步进行中只让统计过期，不强制立刻重算。"""
    global _stats_cache_at
    with _stats_lock:
        _stats_cache_at = 0.0


def _bar_date_range(db: Session) -> tuple[str | None, str | None]:
    # 走 (trade_date, symbol) 索引的首列，min/max 都很轻
    row = db.execute(select(func.min(DailyBar.trade_date), func.max(DailyBar.trade_date))).one()
    date_min = str(row[0])[:10] if row and row[0] is not None else None
    date_max = str(row[1])[:10] if row and row[1] is not None else None
    return date_min, date_max


def _sync_start_date() -> str:
    """有效同步起点：默认 2010-01-01；若配置了 lookback 则取更早者。"""
    start = (settings.sync_start_date or "2010-01-01")[:10]
    if settings.sync_lookback_days and settings.sync_lookback_days > 0:
        by_lb = (now_cn() - timedelta(days=int(settings.sync_lookback_days * 1.6))).strftime("%Y-%m-%d")
        return min(start, by_lb)
    return start


def reconcile_orphan_jobs() -> int:
    """进程重启后，将库内仍为 running 的同步/计算任务标记失败（线程已不存在）。"""
    db = SessionLocal()
    n = 0
    try:
        msg = "服务重启，任务已中断"
        for job in db.scalars(select(SyncJob).where(SyncJob.status == "running")).all():
            detail = {}
            try:
                detail = json.loads(job.detail_json or "{}")
            except Exception:
                detail = {}
            detail["error"] = msg
            detail["message"] = msg
            job.status = "failed"
            job.detail_json = json.dumps(detail, ensure_ascii=False)
            job.finished_at = now_cn()
            n += 1
        for job in db.scalars(select(ComputeJob).where(ComputeJob.status == "running")).all():
            job.status = "failed"
            job.error = msg
            job.finished_at = now_cn()
            n += 1
        if n:
            db.commit()
            logger.info("reconciled %s orphan running job(s)", n)
    except Exception:
        db.rollback()
        logger.exception("reconcile orphan jobs failed")
    finally:
        db.close()
    return n


# --------------------------------------------------------------------------- #
# 抓取（无 DB 访问，线程安全）
# --------------------------------------------------------------------------- #
# 增量同步时往前回溯的日历日，用于覆盖晚到修正 / 复权微调
_SYNC_OVERLAP_DAYS = 5


def _load_symbol_last_dates(db: Session) -> dict[str, tuple[str, int]]:
    """批量读取各标的库内最新交易日与行数，供增量同步/补历史判断。"""
    rows = db.execute(
        text(
            "SELECT symbol, max(trade_date), COUNT(*) FROM daily_bars "
            "WHERE symbol IS NOT NULL GROUP BY symbol"
        )
    ).all()
    out: dict[str, tuple[str, int]] = {}
    for sym, d, c in rows:
        if sym is None or d is None:
            continue
        out[str(sym)] = (str(d)[:10], int(c or 0))
    return out


def _fetch_tdx(symbol: str, start: str) -> pd.DataFrame:
    if not tdx_client.available():
        return pd.DataFrame()
    if is_index_symbol(symbol):
        return tdx_client.get_index_kline(symbol, start_date=start)
    return tdx_client.get_kline(symbol, start_date=start)


def fetch_bars_failover(
    symbol: str,
    lookback_days: int | None = None,
    *,
    start_date: str | None = None,
) -> pd.DataFrame | None:
    """按优先级尝试各数据源，返回覆盖最好的一份；全部源熔断时返回 None。"""
    if start_date:
        start = start_date[:10]
    elif lookback_days and lookback_days > 0:
        start = (now_cn() - timedelta(days=int(lookback_days * 1.6))).strftime("%Y-%m-%d")
    else:
        start = _sync_start_date()

    sources = [
        ("tdx", lambda: _fetch_tdx(symbol, start)),
        ("eastmoney", lambda: http_client.fetch_eastmoney_kline(symbol, start_date=start)),
        ("tencent", lambda: http_client.fetch_tencent_kline(symbol, start_date=start)),
        ("sina", lambda: http_client.fetch_sina_kline(symbol, start_date=start)),
    ]
    # 腾讯对北交所只返回 1 根 K 线，改由新浪优先
    if _guess_market(symbol) == "BJ":
        sources = [s for s in sources if s[0] != "tencent"] + [
            s for s in sources if s[0] == "tencent"
        ]
    # 先判断哪些源当前可用（熔断中的直接跳过）；若全部熔断则返回 None，
    # 让上层把该标的计为「失败」而不是「已是最新」，避免数据源故障被静默吞掉。
    if not tdx_client.available():
        sources = [x for x in sources if x[0] != "tdx"]
    if not http_client.eastmoney_breaker.available():
        sources = [x for x in sources if x[0] != "eastmoney"]
    if not http_client.tencent_breaker.available():
        sources = [x for x in sources if x[0] != "tencent"]
    if not http_client.sina_breaker.available():
        sources = [x for x in sources if x[0] != "sina"]
    if not sources:
        return None  # type: ignore[return-value]

    span_days = 0
    try:
        span_days = (datetime.now() - datetime.strptime(start, "%Y-%m-%d")).days
    except Exception:
        span_days = 0
    long_request = span_days > 365

    best: pd.DataFrame | None = None
    best_n = 0
    for name, fetch in sources:
        try:
            df = fetch()
        except Exception as e:  # noqa: BLE001
            logger.debug("%s failed for %s: %s", name, symbol, e)
            continue
        if df is None or df.empty:
            continue
        n = len(df)
        if n > best_n:
            best, best_n = df, n
        # 增量请求直接采纳第一份；长区间请求若被源截断（例如 TX 对北交所只返回
        # 1 根），继续尝试后续源，最后取覆盖最多的一份。
        if not long_request:
            return df
        first = str(df["trade_date"].min())[:10]
        if first <= start or n >= 300:
            return df

    # 已有任意一份数据就不再走 akshare（避免为次新股做无谓的兜底请求）
    if best is not None:
        return best

    # 最后兜底：akshare（全局串行，避免 V8 并发崩溃）
    try:
        fb = (
            ak_client.fetch_index_kline(symbol, start_date=start)
            if is_index_symbol(symbol)
            else ak_client.fetch_kline(symbol, start_date=start)
        )
        if fb is not None and not fb.empty:
            return fb
    except Exception as e:  # noqa: BLE001
        logger.debug("akshare failed for %s: %s", symbol, e)
    return pd.DataFrame()


def _sync_one_fetch(
    symbol: str,
    name: str,
    market: str,
    last_date: str | None = None,
    history_rows: int = 0,
) -> dict:
    """只抓取、不写库；由主线程统一批量落库。"""
    kind = "index" if is_index_symbol(symbol) else "stock"
    # 库内只有零星几根（例如北交所改号后只剩 1 根）时，忽略增量水位，强制补全历史
    force_full = bool(last_date) and int(history_rows or 0) < 30
    try:
        if last_date and not force_full and last_date >= today_cn():
            return {
                "symbol": symbol,
                "name": name,
                "kind": kind,
                "status": "skipped",
                "mode": "incremental",
                "df": None,
                "rows": 0,
                "last_date": last_date,
                "message": f"已是最新（{last_date}）",
            }

        if last_date and not force_full:
            start = (pd.Timestamp(last_date) - pd.Timedelta(days=_SYNC_OVERLAP_DAYS)).strftime("%Y-%m-%d")
            mode = "incremental"
        else:
            start = _sync_start_date()
            mode = "full"

        df = fetch_bars_failover(symbol, start_date=start)
        if df is None:
            return {
                "symbol": symbol,
                "name": name,
                "kind": kind,
                "status": "error",
                "mode": mode,
                "df": None,
                "rows": 0,
                "error": "全部行情源暂不可用（已熔断，稍后重试）",
            }
        if df.empty:
            return {
                "symbol": symbol,
                "name": name,
                "kind": kind,
                "status": "no_data",
                "mode": mode,
                "df": None,
                "rows": 0,
                "last_date": last_date,
                "message": "无新数据",
            }

        fetched_max = str(df["trade_date"].max())[:10]
        if last_date and not force_full and fetched_max <= last_date:
            return {
                "symbol": symbol,
                "name": name,
                "kind": kind,
                "status": "skipped",
                "mode": mode,
                "df": None,
                "rows": 0,
                "last_date": last_date,
                "message": f"已是最新（{last_date}）",
            }

        return {
            "symbol": symbol,
            "name": name,
            "kind": kind,
            "status": "ok",
            "mode": mode,
            "df": df,
            "rows": int(len(df)),
            "source": str(df["source"].iloc[0]) if "source" in df.columns and len(df) else "",
            "last_date": last_date,
            "new_max": fetched_max,
        }
    except Exception as e:  # noqa: BLE001
        logger.debug("sync fetch %s failed: %s", symbol, e)
        return {
            "symbol": symbol,
            "name": name,
            "kind": kind,
            "status": "error",
            "mode": "incremental" if last_date else "full",
            "df": None,
            "rows": 0,
            "error": str(e),
        }


# --------------------------------------------------------------------------- #
# 写库（单线程，批量）
# --------------------------------------------------------------------------- #
_UPSERT_SQL = (
    "INSERT OR REPLACE INTO daily_bars "
    "(symbol, trade_date, open, high, low, close, volume, amount, source) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_UPSERT_INSTR_SQL = (
    "INSERT INTO instruments (symbol, name, market, kind, board, updated_at) "
    "VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(symbol) DO UPDATE SET "
    "name=excluded.name, market=excluded.market, kind=excluded.kind, "
    "board=excluded.board, updated_at=excluded.updated_at "
    # 只有元数据真的变化才更新 updated_at，避免空跑同步让整个面板缓存失效
    "WHERE instruments.name IS NOT excluded.name "
    "OR instruments.market IS NOT excluded.market "
    "OR instruments.kind IS NOT excluded.kind "
    "OR instruments.board IS NOT excluded.board"
)


def _frame_records(df: pd.DataFrame) -> list[tuple]:
    if df is None or df.empty:
        return []
    cols = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "source"]
    work = df.copy()
    for c in cols:
        if c not in work.columns:
            work[c] = "" if c in ("symbol", "trade_date", "source") else 0.0
    work = work[cols]
    # 强制数值列转 Python float、字符串列转 str，避免 sqlite3 拒绝 numpy.int64 绑定
    for c in ("open", "high", "low", "close", "volume", "amount"):
        work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0).astype("float64")
    for c in ("symbol", "trade_date", "source"):
        work[c] = work[c].astype(str)
    # to_records().tolist() 在 C 层完成 numpy → Python 标量转换，比逐行 float() 快
    return work.to_records(index=False).tolist()


def _flush_batch(db: Session, batch: list[dict]) -> int:
    """一个事务写入一批标的；返回写入行数。"""
    if not batch:
        return 0
    records: list[tuple] = []
    for res in batch:
        records.extend(_frame_records(res.get("df")))
    if not records:
        return 0
    try:
        db.connection().exec_driver_sql(_UPSERT_SQL, records)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(records)


def _ensure_instruments_bulk(
    db: Session,
    symbols: list[str],
    names: dict[str, str],
    markets: dict[str, str],
) -> None:
    if not symbols:
        return
    now = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    records = []
    for s in symbols:
        kind = "index" if is_index_symbol(s) else "stock"
        records.append(
            (
                s,
                (names.get(s) or "").replace(" ", "") or s,
                markets.get(s) or _guess_market(s),
                kind,
                board_of(s),
                now,
            )
        )
    try:
        db.connection().exec_driver_sql(_UPSERT_INSTR_SQL, records)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("ensure instruments bulk failed")


def _guess_market(symbol: str) -> str:
    s = (symbol or "").upper()
    if "." in s:
        return s.rsplit(".", 1)[-1]
    if s.startswith(("43", "83", "87", "88", "92", "4", "8")):
        return "BJ"
    if s.startswith(("60", "68", "90", "5", "9")):
        return "SH"
    return "SZ"


def upsert_bars(db: Session, df: pd.DataFrame) -> int:
    """兼容旧接口：单标的 upsert。"""
    return _flush_batch(db, [{"df": df}])


def ensure_instrument(
    db: Session,
    symbol: str,
    name: str = "",
    market: str = "",
    kind: str = "stock",
) -> None:
    inst = db.get(Instrument, symbol)
    if inst is None:
        db.add(
            Instrument(
                symbol=symbol,
                name=name or symbol,
                market=market or _guess_market(symbol),
                kind=kind or ("index" if is_index_symbol(symbol) else "stock"),
                board=board_of(symbol),
            )
        )
    else:
        if name:
            inst.name = name
        if kind:
            inst.kind = kind
        inst.board = board_of(symbol)
        inst.updated_at = now_cn()


# --------------------------------------------------------------------------- #
# 股票池
# --------------------------------------------------------------------------- #
def _append_major_indices(
    codes: list[str],
    names: dict[str, str],
    markets: dict[str, str],
    *,
    prepend: bool = True,
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """将主要宽基指数并入同步列表（默认前置，尽快补齐长历史基准）。"""
    idx_codes = [idx["symbol"] for idx in MAJOR_INDICES]
    for idx in MAJOR_INDICES:
        s = idx["symbol"]
        names[s] = idx["name"]
        markets[s] = idx["market"]
    idx_set = set(idx_codes)
    stock_codes = [c for c in codes if c not in idx_set]
    if prepend:
        out = list(idx_codes) + stock_codes
    else:
        seen = set(codes)
        out = list(codes)
        for s in idx_codes:
            if s not in seen:
                out.append(s)
                seen.add(s)
    return out, names, markets


def _universe_from_db(db: Session) -> list[dict]:
    rows = db.execute(
        select(Instrument.symbol, Instrument.name, Instrument.market).where(
            (Instrument.kind == "stock") | (Instrument.kind.is_(None)) | (Instrument.kind == "")
        )
    ).all()
    return [
        {"symbol": r[0], "name": (r[1] or "").replace(" ", ""), "market": r[2] or _guess_market(r[0])}
        for r in rows
        if r[0]
    ]


def _fetch_universe_cached() -> list[dict]:
    """全 A 名录：东财 → 通达信 → akshare → 本地 instruments。带 1h 缓存。"""
    global _universe_cache
    now = time.monotonic()
    with _universe_lock:
        if _universe_cache and _universe_cache[1] and now - _universe_cache[0] < 3600:
            return _universe_cache[1]

    universe: list[dict] = []
    try:
        universe = http_client.fetch_eastmoney_universe()
    except Exception as e:  # noqa: BLE001
        logger.warning("东财名录失败: %s", e)
    if not universe and tdx_client.available():
        try:
            universe = tdx_client.list_stocks(limit=6000)
        except Exception as e:  # noqa: BLE001
            logger.warning("通达信名录失败: %s", e)
    if not universe:
        universe = ak_client.list_a_share_universe()
    if not universe:
        db = SessionLocal()
        try:
            universe = _universe_from_db(db)
            if universe:
                logger.warning("外部名录均不可用，使用本地 instruments（%s 只）", len(universe))
        finally:
            db.close()

    if universe:
        with _universe_lock:
            _universe_cache = (now, universe)
    return universe


def resolve_universe(
    symbols: list[str] | None = None,
    *,
    include_indices: bool = True,
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """返回 (codes, names, markets)。symbols 为空则拉全 A；默认附带主要指数。"""
    if symbols:
        db = SessionLocal()
        try:
            known = {
                r[0]: (r[1] or "").replace(" ", "")
                for r in db.execute(
                    select(Instrument.symbol, Instrument.name).where(Instrument.symbol.in_(symbols))
                ).all()
            }
        finally:
            db.close()
        names = {s: known.get(s, "") or s for s in symbols}
        markets = {s: _guess_market(s) for s in symbols}
        codes = list(symbols)
        if include_indices:
            codes, names, markets = _append_major_indices(codes, names, markets)
        return codes, names, markets

    universe = _fetch_universe_cached()
    codes = [u["symbol"] for u in universe]
    names = {u["symbol"]: u.get("name", "") for u in universe}
    markets = {u["symbol"]: u.get("market", "") for u in universe}
    if include_indices:
        codes, names, markets = _append_major_indices(codes, names, markets)
    return codes, names, markets


# --------------------------------------------------------------------------- #
# 同步任务
# --------------------------------------------------------------------------- #
def _update_job(job_id: int, **fields) -> None:
    db = SessionLocal()
    try:
        job = db.get(SyncJob, job_id)
        if not job:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        db.add(job)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("update sync job %s failed", job_id)
    finally:
        db.close()


class _Progress:
    """收集同步进度，按时间节流写库（避免每个标的 1 次 commit）。"""

    def __init__(self, job_id: int, total: int, workers: int):
        self.job_id = job_id
        self.total = total
        self.workers = workers
        self.done = 0
        self.ok = 0
        self.fail = 0
        self.rows = 0
        self.skip = 0
        self.no_data = 0
        self.incremental = 0
        self.full = 0
        self.fails: list[dict] = []
        self.logs: list[str] = []
        self.sources: dict[str, int] = {}
        self.last_symbol = ""
        self.last_name = ""
        self._last_write = 0.0
        self._started = time.monotonic()

    def log(self, line: str) -> None:
        self.logs.append(f"[{clock_cn()}] {line}")
        del self.logs[:-40]

    def detail(self, *, percent: int | None = None, **extra) -> dict:
        if percent is None:
            percent = int(100 * self.done / max(self.total, 1))
        elapsed = max(0.001, time.monotonic() - self._started)
        speed = self.done / elapsed
        eta = int((self.total - self.done) / speed) if speed > 0 and self.done < self.total else 0
        msg = (
            f"已处理 {self.done}/{self.total} · 增量 {self.incremental} · 全量 {self.full} · "
            f"跳过 {self.skip} · 无数据 {self.no_data} · 失败 {self.fail} · "
            f"写入 {self.rows:,} 条 · {speed:.1f} 只/s · 预计剩余 {eta}s"
            if self.done
            else f"任务已启动，共 {self.total} 只标的（增量优先）"
        )
        out = {
            "total": self.total,
            "done": self.done,
            "ok": self.ok,
            "fail": self.fail,
            "rows": self.rows,
            "skipped": self.skip,
            "no_data": self.no_data,
            "incremental": self.incremental,
            "full": self.full,
            "fails": self.fails,
            "mode": "all_a" if self.total > 100 else "custom",
            "percent": percent,
            "workers": self.workers,
            "speed": round(speed, 2),
            "eta_seconds": eta,
            "sources": dict(self.sources),
            "message": msg,
            "logs": list(self.logs),
            "last_symbol": self.last_symbol,
            "last_name": self.last_name,
        }
        out.update(extra)
        return out

    def maybe_write(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_write) < 1.0:
            return
        self._last_write = now
        _update_job(
            self.job_id,
            detail_json=json.dumps(self.detail(), ensure_ascii=False),
        )


def _run_sync_job(job_id: int, symbols: list[str], names: dict[str, str], markets: dict[str, str]) -> None:
    global _active_job_id
    total = len(symbols)
    workers = max(1, int(settings.sync_workers))
    prog = _Progress(job_id, total, workers)
    prog.log(f"开始同步，共 {total} 只；抓取并发 {workers}，批量落库")

    db0 = SessionLocal()
    try:
        prog.log("读取各标的历史水位…")
        prog.maybe_write(force=True)
        try:
            last_dates = _load_symbol_last_dates(db0)
        except Exception:
            logger.exception("load symbol state failed")
            last_dates = {}
        try:
            _ensure_instruments_bulk(db0, symbols, names, markets)
        except Exception:
            logger.exception("ensure instruments failed")
    finally:
        db0.close()

    known = sum(1 for s in symbols if s in last_dates)
    prog.log(f"已有历史 {known} 只（增量）；其余全量")
    prog.maybe_write(force=True)

    def _state(sym: str) -> tuple[str | None, int]:
        st = last_dates.get(sym)
        return (st[0], st[1]) if st else (None, 0)

    batch: list[dict] = []
    batch_rows = 0
    batch_symbols = max(1, int(settings.sync_batch_symbols))
    batch_limit_rows = max(10_000, int(settings.sync_batch_rows))
    db = SessionLocal()
    last_flush = time.monotonic()

    def flush() -> None:
        nonlocal batch, batch_rows, last_flush
        if not batch:
            return
        try:
            n = _flush_batch(db, batch)
            prog.rows += n
        except Exception as e:  # noqa: BLE001
            logger.exception("batch flush failed")
            prog.log(f"写库失败：{e}")
        batch = []
        batch_rows = 0
        last_flush = time.monotonic()

    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sync") as pool:
            futs = {
                pool.submit(
                    _sync_one_fetch,
                    s,
                    names.get(s, ""),
                    markets.get(s, ""),
                    _state(s)[0],
                    _state(s)[1],
                ): s
                for s in symbols
            }
            for fut in as_completed(futs):
                try:
                    res = fut.result()
                except Exception as e:  # noqa: BLE001
                    res = {"symbol": futs.get(fut, ""), "status": "error", "error": str(e)}

                sym = str(res.get("symbol") or "")
                name = (names.get(sym) or "").replace(" ", "") or sym
                prog.done += 1
                prog.last_symbol = sym
                prog.last_name = name

                status = res.get("status")
                if status == "ok":
                    prog.ok += 1
                    df = res.get("df")
                    if df is not None and len(df):
                        batch.append(res)
                        batch_rows += int(res.get("rows") or 0)
                        src = res.get("source") or "unknown"
                        prog.sources[src] = prog.sources.get(src, 0) + 1
                    if res.get("mode") == "full":
                        prog.full += 1
                        prog.log(f"★ {sym} {name} · 全量 +{int(res.get('rows') or 0)} 行 · {res.get('source') or ''}")
                    else:
                        prog.incremental += 1
                        prog.log(
                            f"✓ {sym} {name} · 增量 +{int(res.get('rows') or 0)} 行 · {res.get('source') or ''}"
                            + (f" · →{res.get('new_max')}" if res.get("new_max") else "")
                        )
                elif status == "skipped":
                    prog.ok += 1
                    prog.skip += 1
                    prog.log(f"· {sym} {name} · {res.get('message') or '已是最新'}")
                elif status == "no_data":
                    prog.ok += 1
                    prog.no_data += 1
                    prog.log(f"· {sym} {name} · 无新数据")
                else:
                    prog.fail += 1
                    err = str(res.get("error") or "失败")[:120]
                    if len(prog.fails) < 100:
                        prog.fails.append({"symbol": sym, "error": err})
                    prog.log(f"✗ {sym} {name} · {err}")

                if (
                    len(batch) >= batch_symbols
                    or batch_rows >= batch_limit_rows
                    or (batch and time.monotonic() - last_flush > 2.0)
                ):
                    flush()
                    prog.maybe_write(force=True)
                else:
                    prog.maybe_write()

        flush()
        status = "done" if prog.fail == 0 else ("partial" if prog.ok else "failed")
        prog.log(
            f"结束 · 成功 {prog.ok}/{total} · 增量 {prog.incremental} · 全量 {prog.full} · "
            f"跳过 {prog.skip} · 无数据 {prog.no_data} · 失败 {prog.fail} · 写入 {prog.rows:,} 条"
        )
        _update_job(
            job_id,
            status=status,
            detail_json=json.dumps(prog.detail(percent=100), ensure_ascii=False),
            finished_at=now_cn(),
        )
        invalidate_stats_cache()
    except Exception as e:  # noqa: BLE001
        logger.exception("sync job %s crashed", job_id)
        flush()
        prog.log(f"任务异常：{e}")
        _update_job(
            job_id,
            status="failed",
            detail_json=json.dumps(prog.detail(error=str(e)), ensure_ascii=False),
            finished_at=now_cn(),
        )
    finally:
        db.close()
        runtime_guard.release("sync", job_id)
        with _sync_lock:
            if _active_job_id == job_id:
                _active_job_id = None
        try:
            optimize_db()
        except Exception:
            pass


def _fail_sync_job(job_id: int, error: str) -> None:
    global _active_job_id
    detail = {
        "total": 0,
        "done": 0,
        "ok": 0,
        "fail": 0,
        "rows": 0,
        "percent": 0,
        "error": error,
        "message": error,
        "logs": [f"[{clock_cn()}] {error}"],
    }
    _update_job(
        job_id,
        status="failed",
        detail_json=json.dumps(detail, ensure_ascii=False),
        finished_at=now_cn(),
    )
    runtime_guard.release("sync", job_id)
    with _sync_lock:
        if _active_job_id == job_id:
            _active_job_id = None


def _boot_and_run_sync(
    job_id: int,
    symbols: list[str] | None,
    *,
    include_indices: bool,
) -> None:
    """后台：先解析股票池（可能较慢），再执行增量/全量同步。"""
    try:
        _update_job(
            job_id,
            detail_json=json.dumps(
                {
                    "total": 0,
                    "done": 0,
                    "ok": 0,
                    "fail": 0,
                    "rows": 0,
                    "percent": 0,
                    "message": "正在获取股票列表…",
                    "logs": [f"[{clock_cn()}] 正在获取 A 股列表…"],
                },
                ensure_ascii=False,
            ),
        )
        codes, names, markets = resolve_universe(symbols, include_indices=include_indices)
        if not codes:
            _fail_sync_job(job_id, "未能获取 A 股列表，请检查网络或稍后重试")
            return
        n_idx = sum(1 for s in codes if is_index_symbol(s))
        n_stk = len(codes) - n_idx
        _update_job(
            job_id,
            detail_json=json.dumps(
                {
                    "total": len(codes),
                    "done": 0,
                    "ok": 0,
                    "fail": 0,
                    "rows": 0,
                    "stocks": n_stk,
                    "indices": n_idx,
                    "percent": 0,
                    "message": f"列表就绪：{n_stk} 只股票 + {n_idx} 个指数，开始同步…",
                    "logs": [
                        f"[{clock_cn()}] 列表就绪：{n_stk} 只股票 + {n_idx} 个指数，开始同步…"
                    ],
                },
                ensure_ascii=False,
            ),
        )
        _run_sync_job(job_id, codes, names, markets)
    except Exception as e:  # noqa: BLE001
        logger.exception("sync boot failed job=%s", job_id)
        _fail_sync_job(job_id, str(e))


def _claim_job_or_existing(db: Session, job: SyncJob) -> dict | None:
    """尝试占用 runtime；被阻塞时返回既有运行中任务信息。"""
    global _active_job_id
    blocked = runtime_guard.try_acquire("sync", job.id)
    if blocked:
        job.status = "failed"
        job.detail_json = json.dumps({"error": blocked, "message": blocked}, ensure_ascii=False)
        job.finished_at = now_cn()
        db.add(job)
        db.commit()
        snap = runtime_guard.active_snapshot()
        if "sync" in snap:
            return {
                "job_id": snap["sync"],
                "status": "running",
                "message": blocked,
                "detail": {},
            }
        raise ValueError(blocked)
    _active_job_id = job.id
    return None


def start_sync(
    db: Session,
    symbols: list[str] | None = None,
    *,
    include_indices: bool = True,
) -> dict:
    """启动同步任务（默认全 A + 主要指数），立即返回 job_id（股票列表在后台解析）。"""
    global _active_job_id
    with _sync_lock:
        if _active_job_id is not None:
            job = db.get(SyncJob, _active_job_id)
            if job and job.status == "running":
                return {
                    "job_id": job.id,
                    "status": "running",
                    "message": "已有同步任务进行中",
                    "detail": json.loads(job.detail_json or "{}"),
                }

        boot_msg = "任务已受理，正在获取股票列表…"
        job = SyncJob(
            status="running",
            detail_json=json.dumps(
                {
                    "total": 0,
                    "done": 0,
                    "ok": 0,
                    "fail": 0,
                    "rows": 0,
                    "percent": 0,
                    "message": boot_msg,
                    "logs": [f"[{clock_cn()}] {boot_msg}"],
                    "phase": "resolving_universe",
                },
                ensure_ascii=False,
            ),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        existing = _claim_job_or_existing(db, job)
        if existing:
            return existing
        job_id = job.id

    thread = threading.Thread(
        target=_boot_and_run_sync,
        args=(job_id, list(symbols) if symbols else None),
        kwargs={"include_indices": include_indices},
        daemon=True,
        name=f"sync-job-{job_id}",
    )
    thread.start()
    return {
        "job_id": job_id,
        "status": "running",
        "total": 0,
        "stocks": 0,
        "indices": 0,
        "message": "已启动同步，正在后台获取股票列表…",
    }


def start_sync_indices(db: Session) -> dict:
    """仅同步主要宽基指数（适合已有全 A 数据时快速补齐基准）。"""
    global _active_job_id
    codes = [x["symbol"] for x in MAJOR_INDICES]
    names = {x["symbol"]: x["name"] for x in MAJOR_INDICES}
    markets = {x["symbol"]: x["market"] for x in MAJOR_INDICES}

    with _sync_lock:
        if _active_job_id is not None:
            job = db.get(SyncJob, _active_job_id)
            if job and job.status == "running":
                return {
                    "job_id": job.id,
                    "status": "running",
                    "message": "已有同步任务进行中",
                    "detail": json.loads(job.detail_json or "{}"),
                }

        job = SyncJob(
            status="running",
            detail_json=json.dumps(
                {
                    "total": len(codes),
                    "done": 0,
                    "ok": 0,
                    "fail": 0,
                    "rows": 0,
                    "stocks": 0,
                    "indices": len(codes),
                    "mode": "indices",
                },
                ensure_ascii=False,
            ),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        existing = _claim_job_or_existing(db, job)
        if existing:
            return existing
        job_id = job.id

    thread = threading.Thread(
        target=_run_sync_job,
        args=(job_id, codes, names, markets),
        daemon=True,
        name=f"sync-indices-{job_id}",
    )
    thread.start()
    return {
        "job_id": job_id,
        "status": "running",
        "total": len(codes),
        "stocks": 0,
        "indices": len(codes),
        "message": f"已启动主要指数同步，共 {len(codes)} 个",
    }


# 兼容旧调用名
def sync_symbols(db: Session, symbols: list[str] | None = None) -> dict:
    return start_sync(db, symbols)


# --------------------------------------------------------------------------- #
# 面板读取 / 统计
# --------------------------------------------------------------------------- #
def _panel_load_start(start: str | None, lookback_calendar_days: int) -> str | None:
    if not start:
        return None
    return (
        pd.Timestamp(start) - pd.Timedelta(days=max(0, int(lookback_calendar_days)))
    ).strftime("%Y-%m-%d")


def _board_clause(column_prefix: str, board_keys: list[str] | None, params: dict) -> str | None:
    """优先用 instruments.board（小表、可索引），失败再退回 LIKE 号段。"""
    if board_keys is None:
        return None
    boards = boards_for_keys(board_keys)
    if not boards:
        return "1=0"
    ph = []
    for i, b in enumerate(boards):
        key = f"bd{i}"
        params[key] = b
        ph.append(f":{key}")
    return f"{column_prefix}.board IN ({', '.join(ph)})"


def estimate_panel_rows(
    db: Session,
    *,
    symbols: list[str] | None = None,
    include_indices: bool = False,
    start: str | None = None,
    end: str | None = None,
    lookback_calendar_days: int = 180,
    board_keys: list[str] | None = None,
) -> int:
    """估算 load_panel 将读取的行数（用于回测前护栏）。"""
    load_start = _panel_load_start(start, lookback_calendar_days)
    params: dict = {}
    if symbols:
        placeholders = ",".join([f":s{i}" for i in range(len(symbols))])
        where = [f"symbol IN ({placeholders})"]
        for i, s in enumerate(symbols):
            params[f"s{i}"] = s
        if load_start:
            where.append("trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            where.append("trade_date <= :end")
            params["end"] = end[:10]
        board_sql = board_like_sql("symbol", board_keys, params)
        if board_sql:
            where.append(board_sql)
        sql = f"SELECT COUNT(*) FROM daily_bars WHERE {' AND '.join(where)}"
    elif include_indices:
        where = []
        if load_start:
            where.append("trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            where.append("trade_date <= :end")
            params["end"] = end[:10]
        sql = "SELECT COUNT(*) FROM daily_bars"
        if where:
            sql += " WHERE " + " AND ".join(where)
    else:
        where = ["COALESCE(i.kind, 'stock') = 'stock'"]
        if load_start:
            where.append("b.trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            where.append("b.trade_date <= :end")
            params["end"] = end[:10]
        board_sql = _board_clause("i", board_keys, params)
        if board_sql:
            where.append(board_sql)
        sql = (
            "SELECT COUNT(*) FROM daily_bars b "
            "LEFT JOIN instruments i ON i.symbol = b.symbol "
            f"WHERE {' AND '.join(where)}"
        )
    n = db.execute(text(sql), params).scalar()
    return int(n or 0)


_PANEL_COLS = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "vwap"]
_panel_cache_lock = threading.Lock()
_panel_cache_dir_ready = False


def _cache_dir() -> Path:
    global _panel_cache_dir_ready
    d = Path(settings.panel_cache_dir)
    if not _panel_cache_dir_ready:
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            logger.warning("创建面板缓存目录失败: %s", d, exc_info=True)
        _panel_cache_dir_ready = True
    return d


def _market_data_version(db: Session) -> str:
    """行情数据版本：MAX(id) 随每次写入单调递增，且不受任务进度写库影响。"""
    try:
        # 分开查：合在一个 SELECT 里 SQLite 会退化成全表扫描
        bar_id = db.execute(text("SELECT MAX(id) FROM daily_bars")).scalar()
        bar_date = db.execute(text("SELECT MAX(trade_date) FROM daily_bars")).scalar()
        inst = db.execute(text("SELECT COUNT(*), MAX(updated_at) FROM instruments")).one()
        return f"{bar_id or 0}|{bar_date or ''}|{inst[0] or 0}|{inst[1] or ''}"
    except Exception:
        return "0"


def _panel_cache_key(
    db: Session,
    symbols: list[str] | None,
    include_indices: bool,
    start: str | None,
    end: str | None,
    lookback_calendar_days: int,
    board_keys: list[str] | None,
) -> str:
    if not settings.panel_cache_enabled:
        return ""
    try:
        sym_sig = (
            hashlib.sha1(",".join(sorted(str(s) for s in symbols)).encode()).hexdigest()
            if symbols
            else ""
        )
        payload = {
            "v": _market_data_version(db),
            "sym": sym_sig,
            "n_sym": len(symbols) if symbols else 0,
            "idx": bool(include_indices),
            "start": (start or "")[:10],
            "end": (end or "")[:10],
            "lb": int(lookback_calendar_days),
            "boards": sorted(board_keys) if board_keys else None,
            "load_start": _panel_load_start(start, lookback_calendar_days) or "",
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha1(raw).hexdigest()
    except Exception:
        return ""


def _read_panel_cache(path: Path) -> pd.DataFrame | None:
    try:
        df = pd.read_parquet(path)
    except Exception as e:
        logger.warning("读取面板缓存失败 %s: %s", path.name, e)
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        return None
    if df is None or df.empty:
        return None
    try:
        df = df[_PANEL_COLS].copy()
        df["symbol"] = df["symbol"].astype("category")
        df["trade_date"] = pd.to_datetime(df["trade_date"]).astype("datetime64[us]")
        for c in ("open", "high", "low", "close", "volume", "vwap"):
            df[c] = df[c].astype(np.float32)
    except Exception as e:
        logger.warning("面板缓存类型恢复失败 %s: %s", path.name, e)
        return None
    return df


def _prune_panel_cache() -> None:
    try:
        d = _cache_dir()
        keep = max(1, int(settings.panel_cache_max_files))
        files = sorted(d.glob("*.parquet"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[keep:]:
            p.unlink(missing_ok=True)
    except Exception:
        pass


def _write_panel_cache(path: Path, df: pd.DataFrame) -> None:
    if df is None or df.empty:
        return
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        df.to_parquet(tmp, index=False, compression="zstd")
        os.replace(tmp, path)
    except Exception as e:
        logger.warning("写面板缓存失败: %s", e)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return
    with _panel_cache_lock:
        _prune_panel_cache()


def load_panel(
    db: Session,
    symbols: list[str] | None = None,
    on_progress=None,
    *,
    include_indices: bool = False,
    start: str | None = None,
    end: str | None = None,
    lookback_calendar_days: int = 180,
    enforce_max_rows: bool = False,
    board_keys: list[str] | None = None,
) -> pd.DataFrame:
    """快速加载日线面板（pd.read_sql，避免 ORM 逐行开销）。

    默认排除指数（kind=index），避免选股/回测混入基准代码。
    显式传入 symbols 时按列表加载（可含指数）。
    board_keys：板块 key 列表；None 表示不按板块过滤。
    start/end：按区间加载；start 会再往前扩 lookback_calendar_days，供滚动因子预热。
    内存优化：SQL 内算 vwap、丢掉 amount、float32 + category(symbol)。
    """
    if on_progress:
        on_progress(0, "查询 SQLite 日线…")

    cache_key = _panel_cache_key(
        db, symbols, include_indices, start, end, lookback_calendar_days, board_keys
    )
    cache_path = (_cache_dir() / f"{cache_key}.parquet") if cache_key else None
    if cache_path is not None and cache_path.exists():
        cached = _read_panel_cache(cache_path)
        if cached is not None:
            cached.attrs["panel_key"] = cache_key
            cached.attrs["panel_cache_hit"] = True
            if on_progress:
                on_progress(
                    100,
                    f"面板缓存命中：{cached['symbol'].nunique()} 只 / {len(cached):,} 条",
                )
            return cached

    params: dict = {}
    load_start = _panel_load_start(start, lookback_calendar_days)
    # SQL 内计算 vwap；腾讯等源无成交额时退化为 (H+L+C)/3，避免整列 NaN
    vwap_b = (
        "CASE WHEN b.volume > 0 AND b.amount > 0 THEN b.amount * 1.0 / b.volume "
        "ELSE (b.high + b.low + b.close) / 3.0 END AS vwap"
    )
    vwap = vwap_b.replace("b.", "")

    if symbols:
        placeholders = ",".join([f":s{i}" for i in range(len(symbols))])
        where = [f"symbol IN ({placeholders})"]
        for i, s in enumerate(symbols):
            params[f"s{i}"] = s
        if load_start:
            where.append("trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            where.append("trade_date <= :end")
            params["end"] = end[:10]
        board_sql = board_like_sql("symbol", board_keys, params)
        if board_sql:
            where.append(board_sql)
        sql = (
            f"SELECT symbol, trade_date, open, high, low, close, volume, {vwap} "
            f"FROM daily_bars WHERE {' AND '.join(where)} "
            "ORDER BY symbol, trade_date"
        )
    elif include_indices:
        where = []
        if load_start:
            where.append("trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            where.append("trade_date <= :end")
            params["end"] = end[:10]
        sql = (
            f"SELECT symbol, trade_date, open, high, low, close, volume, {vwap} "
            "FROM daily_bars"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY symbol, trade_date"
    else:
        stock_where = ["COALESCE(i.kind, 'stock') = 'stock'"]
        if load_start:
            stock_where.append("b.trade_date >= :start")
            params["start"] = load_start[:10]
        if end:
            stock_where.append("b.trade_date <= :end")
            params["end"] = end[:10]
        board_sql = _board_clause("i", board_keys, params)
        if board_sql:
            stock_where.append(board_sql)
        sql = (
            "SELECT b.symbol, b.trade_date, b.open, b.high, b.low, b.close, b.volume, "
            f"{vwap_b} "
            "FROM daily_bars b "
            "LEFT JOIN instruments i ON i.symbol = b.symbol "
            f"WHERE {' AND '.join(stock_where)} "
            "ORDER BY b.symbol, b.trade_date"
        )

    if enforce_max_rows:
        est = estimate_panel_rows(
            db,
            symbols=symbols,
            include_indices=include_indices,
            start=start,
            end=end,
            lookback_calendar_days=lookback_calendar_days,
            board_keys=board_keys,
        )
        max_rows = int(settings.panel_max_rows)
        if est > max_rows:
            raise MemoryError(
                f"行情面板约 {est:,} 行，超过安全上限 {max_rows:,}。"
                f"请缩短回测区间、或取消部分板块（主板/创业板/科创板/北交所）以缩小股票池"
            )
        if on_progress:
            on_progress(3, f"预估加载 {est:,} 行（上限 {max_rows:,}）")

    if on_progress and (start or end):
        on_progress(
            5,
            f"按区间加载 {load_start or '…'} ~ {end or '…'}（含因子预热）…",
        )

    dtypes = {
        "open": np.float32,
        "high": np.float32,
        "low": np.float32,
        "close": np.float32,
        "volume": np.float32,
        "vwap": np.float32,
    }
    # 分块读取，压低 pandas/SQLite 中间峰值
    chunks: list[pd.DataFrame] = []
    reader = pd.read_sql(
        text(sql),
        con=db.get_bind(),
        params=params or None,
        dtype=dtypes,
        chunksize=250_000,
    )
    n_read = 0
    for chunk in reader:
        chunk["trade_date"] = pd.to_datetime(chunk["trade_date"])
        chunks.append(chunk)
        n_read += len(chunk)
        if on_progress:
            on_progress(min(75, 10 + n_read // 40_000), f"已读取 {n_read:,} 行…")
    if not chunks:
        empty = pd.DataFrame(columns=_PANEL_COLS)
        empty.attrs["panel_key"] = cache_key
        empty.attrs["panel_cache_hit"] = False
        return empty
    if on_progress:
        on_progress(85, f"合并 {n_read:,} 行并压缩类型…")
    df = pd.concat(chunks, ignore_index=True)
    del chunks
    # category 大幅降低重复代码字符串开销
    df["symbol"] = df["symbol"].astype("category")
    df.attrs["panel_key"] = cache_key
    df.attrs["panel_cache_hit"] = False
    if cache_path is not None:
        _write_panel_cache(cache_path, df)
    if on_progress:
        on_progress(100, f"面板就绪：{df['symbol'].nunique()} 只 / {len(df):,} 条")
    return df


def stats(db: Session) -> dict:
    """数据概览。带 TTL 缓存：同步时前端每 8s 轮询也不会反复 count 千万行。"""
    global _stats_cache, _stats_cache_at
    now = time.monotonic()
    with _stats_lock:
        if _stats_cache is not None and (now - _stats_cache_at) < max(1.0, settings.stats_cache_ttl):
            return dict(_stats_cache)

    from ..models import FactorDef

    # kinds 一次分组查询，替代三次全表 count
    kind_rows = db.execute(
        text("SELECT COALESCE(NULLIF(kind, ''), 'stock') AS k, COUNT(*) FROM instruments GROUP BY k")
    ).all()
    kind_counts = {str(k): int(c) for k, c in kind_rows}
    n_inst = sum(kind_counts.values())
    n_stock = kind_counts.get("stock", 0)
    n_index = kind_counts.get("index", 0)
    n_bars = db.scalar(select(func.count()).select_from(DailyBar)) or 0
    n_factors = db.scalar(select(func.count()).select_from(FactorDef)) or 0
    # 全表 group by 在千万行上要数秒；用近 45 天窗口反映「当前主用数据源」，
    # 走 (trade_date, symbol) 索引，成本约几十毫秒。
    recent_start = (now_cn() - timedelta(days=45)).strftime("%Y-%m-%d")
    try:
        source_rows = db.execute(
            text("SELECT source, COUNT(*) FROM daily_bars WHERE trade_date >= :d GROUP BY source"),
            {"d": recent_start},
        ).all()
        sources = {str(s or ""): int(c) for s, c in source_rows}
    except Exception:
        sources = {}
    if not sources:
        src = db.execute(select(DailyBar.source).limit(1)).scalar()
        sources = {src or "": int(n_bars)}
    date_min, date_max = _bar_date_range(db)
    sample_rows = db.execute(
        select(Instrument.symbol, Instrument.name, Instrument.market, Instrument.kind)
        .where((Instrument.kind == "stock") | (Instrument.kind.is_(None)) | (Instrument.kind == ""))
        .order_by(Instrument.symbol)
        .limit(30)
    ).all()
    instruments = [
        {
            "symbol": r[0],
            "name": (r[1] or "").replace(" ", "") or r[0],
            "market": r[2],
            "kind": r[3] or "stock",
        }
        for r in sample_rows
    ]
    index_rows = db.execute(
        select(Instrument.symbol, Instrument.name, Instrument.market)
        .where(Instrument.kind == "index")
        .order_by(Instrument.symbol)
    ).all()
    indices = [
        {
            "symbol": r[0],
            "name": (r[1] or "").replace(" ", "") or r[0],
            "market": r[2],
            "kind": "index",
        }
        for r in index_rows
    ]
    out = {
        "instruments": int(n_inst),
        "stocks": int(n_stock),
        "indices": int(n_index),
        "bars": int(n_bars),
        "factors": int(n_factors),
        "sources": sources,
        "date_min": date_min,
        "date_max": date_max,
        "sync_start_date": _sync_start_date(),
        "sync_running": bool(runtime_guard.active_snapshot().get("sync")),
        "instruments_sample": instruments,
        "indices_list": indices,
        "symbols": [r["symbol"] for r in instruments],
        "symbols_truncated": int(n_stock) > 30,
    }
    with _stats_lock:
        _stats_cache = out
        _stats_cache_at = now
    return dict(out)


def _instrument_search_filter(q: str):
    raw = (q or "").strip()
    if not raw:
        return None
    patterns = search_patterns_for_query(raw)
    if patterns:
        return or_(*[Instrument.symbol.like(p) for p in patterns])
    # 纯数字/代码前缀：优先前缀匹配，避免 688 命中 000688 却挤掉科创板
    code = raw.split(".")[0]
    if code.isdigit() or (len(code) <= 6 and code.isalnum()):
        return or_(Instrument.symbol.like(f"{code}%"), Instrument.name.like(f"%{raw}%"))
    like = f"%{raw}%"
    return or_(Instrument.symbol.like(like), Instrument.name.like(like))


def list_instruments(
    db: Session,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    kind: str | None = None,
) -> dict:
    filters = []
    q_filter = _instrument_search_filter(q or "")
    if q_filter is not None:
        filters.append(q_filter)
    if kind == "index":
        filters.append(Instrument.kind == "index")
    elif kind == "stock":
        filters.append(
            (Instrument.kind == "stock") | (Instrument.kind.is_(None)) | (Instrument.kind == "")
        )
    count_stmt = select(func.count()).select_from(Instrument)
    stmt = select(Instrument.symbol, Instrument.name, Instrument.market, Instrument.kind)
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)
    total = db.scalar(count_stmt) or 0
    rows = db.execute(stmt.order_by(Instrument.symbol).offset(offset).limit(limit)).all()
    return {
        "total": int(total),
        "items": [
            {
                "symbol": r[0],
                "name": (r[1] or "").replace(" ", "") or r[0],
                "market": r[2],
                "kind": r[3] or "stock",
            }
            for r in rows
        ],
    }


def instrument_name_map(db: Session, symbols: list[str] | None = None) -> dict[str, str]:
    stmt = select(Instrument.symbol, Instrument.name)
    if symbols:
        stmt = stmt.where(Instrument.symbol.in_(symbols))
    rows = db.execute(stmt).all()
    return {s: (n or "").replace(" ", "") or s for s, n in rows}


def job_to_dict(job: SyncJob) -> dict:
    return {
        "id": job.id,
        "status": job.status,
        "detail": json.loads(job.detail_json or "{}"),
        "created_at": job.created_at,
        "finished_at": job.finished_at,
    }
