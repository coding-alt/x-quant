"""多源行情同步：TDX 优先，akshare 兜底；默认同步全 A。"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import DailyBar, Instrument, SyncJob
from . import ak_client
from . import runtime_guard
from .indices import MAJOR_INDICES, is_index_symbol
from .tdx_client import tdx_client
from .universe import board_like_sql, search_patterns_for_query

logger = logging.getLogger(__name__)

_sync_lock = threading.Lock()
_active_job_id: int | None = None
_date_range_cache: tuple[str | None, str | None] | None = None
_stats_cache: dict | None = None


def invalidate_stats_cache() -> None:
    global _date_range_cache, _stats_cache
    _date_range_cache = None
    _stats_cache = None


def invalidate_date_range_cache() -> None:
    """同步进行中只刷新日期区间，避免 stats 整包失效过慢。"""
    global _date_range_cache, _stats_cache
    _date_range_cache = None
    if _stats_cache is not None:
        # 强制下次 stats 重算区间
        _stats_cache = None


def _bar_date_range(db: Session) -> tuple[str | None, str | None]:
    global _date_range_cache
    if _date_range_cache is not None:
        return _date_range_cache
    date_row = db.execute(select(func.min(DailyBar.trade_date), func.max(DailyBar.trade_date))).one()
    date_min = str(date_row[0]) if date_row and date_row[0] is not None else None
    date_max = str(date_row[1]) if date_row and date_row[1] is not None else None
    _date_range_cache = (date_min, date_max)
    return _date_range_cache


def _sync_start_date() -> str:
    """有效同步起点：默认 2010-01-01；若配置了 lookback 则取更早者。"""
    start = (settings.sync_start_date or "2010-01-01")[:10]
    if settings.sync_lookback_days and settings.sync_lookback_days > 0:
        from datetime import datetime, timedelta

        by_lb = (datetime.now() - timedelta(days=int(settings.sync_lookback_days * 1.6))).strftime("%Y-%m-%d")
        return min(start, by_lb)
    return start


def fetch_bars_failover(symbol: str, lookback_days: int | None = None) -> pd.DataFrame:
    if lookback_days and lookback_days > 0:
        from datetime import datetime, timedelta

        start = (datetime.now() - timedelta(days=int(lookback_days * 1.6))).strftime("%Y-%m-%d")
    else:
        start = _sync_start_date()

    if is_index_symbol(symbol):
        try:
            df = tdx_client.get_index_kline(symbol, start_date=start)
            if df is not None and not df.empty:
                return df
        except Exception as e:
            logger.warning("TDX index failed for %s: %s", symbol, e)
        return ak_client.fetch_index_kline(symbol, start_date=start)

    try:
        df = tdx_client.get_kline(symbol, start_date=start)
        if df is not None and not df.empty:
            return df
    except Exception as e:
        logger.warning("TDX failed for %s: %s", symbol, e)
    return ak_client.fetch_kline(symbol, start_date=start)


def upsert_bars(db: Session, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    symbol = str(df["symbol"].iloc[0])
    dmin = str(df["trade_date"].min())
    dmax = str(df["trade_date"].max())
    # 按区间删除，避免长历史 IN 列表触发 SQLite 变量上限
    db.execute(
        delete(DailyBar).where(
            DailyBar.symbol == symbol,
            DailyBar.trade_date >= dmin,
            DailyBar.trade_date <= dmax,
        )
    )
    rows = [
        DailyBar(
            symbol=r.symbol,
            trade_date=r.trade_date,
            open=float(r.open),
            high=float(r.high),
            low=float(r.low),
            close=float(r.close),
            volume=float(r.volume),
            amount=float(r.amount or 0),
            source=str(r.source),
        )
        for r in df.itertuples(index=False)
    ]
    db.add_all(rows)
    return len(rows)


def ensure_instrument(
    db: Session,
    symbol: str,
    name: str = "",
    market: str = "",
    kind: str = "stock",
) -> None:
    inst = db.get(Instrument, symbol)
    if inst is None:
        if not market:
            if "." in symbol:
                market = symbol.rsplit(".", 1)[-1].upper()
            elif symbol.startswith(("60", "68")):
                market = "SH"
            elif symbol.startswith(("00", "30")):
                market = "SZ"
            else:
                market = "BJ"
        db.add(
            Instrument(
                symbol=symbol,
                name=name or symbol,
                market=market,
                kind=kind or ("index" if is_index_symbol(symbol) else "stock"),
            )
        )
    else:
        if name:
            inst.name = name
        if kind:
            inst.kind = kind
        inst.updated_at = datetime.utcnow()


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
    stock_codes = [c for c in codes if c not in set(idx_codes)]
    if prepend:
        # 去重后：指数在前
        out = list(idx_codes) + stock_codes
    else:
        seen = set(codes)
        out = list(codes)
        for s in idx_codes:
            if s not in seen:
                out.append(s)
                seen.add(s)
    return out, names, markets


def resolve_universe(
    symbols: list[str] | None = None,
    *,
    include_indices: bool = True,
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """返回 (codes, names, markets)。symbols 为空则拉全 A；默认附带主要指数。"""
    if symbols:
        names = ak_client.fetch_spot_names()
        markets: dict[str, str] = {}
        for s in symbols:
            if is_index_symbol(s):
                markets[s] = s.rsplit(".", 1)[-1].upper() if "." in s else "SH"
            elif s.startswith(("60", "68")):
                markets[s] = "SH"
            elif s.startswith(("00", "30")):
                markets[s] = "SZ"
            else:
                markets[s] = "BJ"
        codes = list(symbols)
        if include_indices:
            codes, names, markets = _append_major_indices(codes, names, markets)
        return codes, names, markets

    universe = ak_client.list_a_share_universe()
    if not universe:
        # 通达信名录兜底（有限分页）
        try:
            universe = tdx_client.list_stocks(limit=5000)
        except Exception as e:
            logger.warning("tdx list fallback failed: %s", e)
            universe = []
    codes = [u["symbol"] for u in universe]
    names = {u["symbol"]: u.get("name", "") for u in universe}
    markets = {u["symbol"]: u.get("market", "") for u in universe}
    if include_indices:
        codes, names, markets = _append_major_indices(codes, names, markets)
    return codes, names, markets


def _sync_one(symbol: str, name: str, market: str) -> dict:
    db = SessionLocal()
    kind = "index" if is_index_symbol(symbol) else "stock"
    try:
        df = fetch_bars_failover(symbol)
        n = upsert_bars(db, df)
        ensure_instrument(db, symbol, name=name, market=market, kind=kind)
        db.commit()
        return {
            "symbol": symbol,
            "rows": n,
            "source": str(df["source"].iloc[0]) if n else "",
            "kind": kind,
            "ok": True,
        }
    except Exception as e:
        db.rollback()
        logger.exception("sync %s", symbol)
        return {"symbol": symbol, "error": str(e), "ok": False}
    finally:
        db.close()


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
    finally:
        db.close()


def _run_sync_job(job_id: int, symbols: list[str], names: dict[str, str], markets: dict[str, str]) -> None:
    global _active_job_id
    total = len(symbols)
    ok_n = 0
    fail_n = 0
    rows_n = 0
    fails: list[dict] = []
    done = 0

    detail = {
        "total": total,
        "done": 0,
        "ok": 0,
        "fail": 0,
        "rows": 0,
        "fails": [],
        "mode": "all_a" if total > 100 else "custom",
    }
    _update_job(job_id, detail_json=json.dumps(detail, ensure_ascii=False))

    try:
        with ThreadPoolExecutor(max_workers=max(1, settings.sync_workers)) as pool:
            futs = {
                pool.submit(_sync_one, s, names.get(s, ""), markets.get(s, "")): s for s in symbols
            }
            for fut in as_completed(futs):
                result = fut.result()
                done += 1
                if result.get("ok"):
                    ok_n += 1
                    rows_n += int(result.get("rows") or 0)
                else:
                    fail_n += 1
                    if len(fails) < 100:
                        fails.append({"symbol": result.get("symbol"), "error": result.get("error")})

                if done % settings.sync_progress_every == 0 or done == total:
                    detail = {
                        "total": total,
                        "done": done,
                        "ok": ok_n,
                        "fail": fail_n,
                        "rows": rows_n,
                        "fails": fails,
                        "mode": "all_a" if total > 100 else "custom",
                    }
                    _update_job(job_id, detail_json=json.dumps(detail, ensure_ascii=False))
                    # 同步中刷新可用日期，便于回测区间立刻选到更早起点
                    if done % max(settings.sync_progress_every * 5, 100) == 0 or done == total:
                        invalidate_date_range_cache()

        status = "done" if fail_n == 0 else ("partial" if ok_n else "failed")
        detail = {
            "total": total,
            "done": done,
            "ok": ok_n,
            "fail": fail_n,
            "rows": rows_n,
            "fails": fails,
            "mode": "all_a" if total > 100 else "custom",
        }
        _update_job(
            job_id,
            status=status,
            detail_json=json.dumps(detail, ensure_ascii=False),
            finished_at=datetime.utcnow(),
        )
        invalidate_stats_cache()
    except Exception as e:
        logger.exception("sync job %s crashed", job_id)
        _update_job(
            job_id,
            status="failed",
            detail_json=json.dumps({"error": str(e), "total": total, "done": done}, ensure_ascii=False),
            finished_at=datetime.utcnow(),
        )
    finally:
        runtime_guard.release("sync", job_id)
        with _sync_lock:
            if _active_job_id == job_id:
                _active_job_id = None


def start_sync(
    db: Session,
    symbols: list[str] | None = None,
    *,
    include_indices: bool = True,
) -> dict:
    """启动同步任务（默认全 A + 主要指数），立即返回 job_id。"""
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

        codes, names, markets = resolve_universe(symbols, include_indices=include_indices)
        if not codes:
            raise ValueError("未能获取 A 股列表，请检查网络或稍后重试")

        n_idx = sum(1 for s in codes if is_index_symbol(s))
        n_stk = len(codes) - n_idx
        job = SyncJob(
            status="running",
            detail_json=json.dumps(
                {
                    "total": len(codes),
                    "done": 0,
                    "ok": 0,
                    "fail": 0,
                    "rows": 0,
                    "stocks": n_stk,
                    "indices": n_idx,
                },
                ensure_ascii=False,
            ),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        blocked = runtime_guard.try_acquire("sync", job.id)
        if blocked:
            job.status = "failed"
            job.detail_json = json.dumps({"error": blocked}, ensure_ascii=False)
            db.add(job)
            db.commit()
            raise ValueError(blocked)
        _active_job_id = job.id

    thread = threading.Thread(
        target=_run_sync_job,
        args=(job.id, codes, names, markets),
        daemon=True,
        name=f"sync-job-{job.id}",
    )
    thread.start()
    if symbols is None:
        msg = f"已启动全市场同步：{n_stk} 只股票 + {n_idx} 个指数"
    else:
        msg = f"已启动同步 {len(codes)} 只（含 {n_idx} 个指数）"
    return {
        "job_id": job.id,
        "status": "running",
        "total": len(codes),
        "stocks": n_stk,
        "indices": n_idx,
        "message": msg,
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
        blocked = runtime_guard.try_acquire("sync", job.id)
        if blocked:
            job.status = "failed"
            job.detail_json = json.dumps({"error": blocked}, ensure_ascii=False)
            db.add(job)
            db.commit()
            raise ValueError(blocked)
        _active_job_id = job.id

    thread = threading.Thread(
        target=_run_sync_job,
        args=(job.id, codes, names, markets),
        daemon=True,
        name=f"sync-indices-{job.id}",
    )
    thread.start()
    return {
        "job_id": job.id,
        "status": "running",
        "total": len(codes),
        "stocks": 0,
        "indices": len(codes),
        "message": f"已启动主要指数同步，共 {len(codes)} 个",
    }


# 兼容旧调用名
def sync_symbols(db: Session, symbols: list[str] | None = None) -> dict:
    return start_sync(db, symbols)


def _panel_load_start(start: str | None, lookback_calendar_days: int) -> str | None:
    if not start:
        return None
    return (
        pd.Timestamp(start) - pd.Timedelta(days=max(0, int(lookback_calendar_days)))
    ).strftime("%Y-%m-%d")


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
    """估算 load_panel 将读取的行数（用于回测前护栏）。

    board_keys=None 表示不按板块过滤；传入列表则按号段限制。
    """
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
        board_sql = board_like_sql("b.symbol", board_keys, params)
        if board_sql:
            where.append(board_sql)
        sql = (
            "SELECT COUNT(*) FROM daily_bars b "
            "LEFT JOIN instruments i ON i.symbol = b.symbol "
            f"WHERE {' AND '.join(where)}"
        )
    n = db.execute(text(sql), params).scalar()
    return int(n or 0)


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

    params: dict = {}
    load_start = _panel_load_start(start, lookback_calendar_days)
    # SQL 内计算 vwap，避免再载 amount 列（约少 1/8 内存）
    vwap_expr = "CASE WHEN volume > 0 THEN amount * 1.0 / volume ELSE close END AS vwap"
    vwap_expr_b = "CASE WHEN b.volume > 0 THEN b.amount * 1.0 / b.volume ELSE b.close END AS vwap"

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
            f"SELECT symbol, trade_date, open, high, low, close, volume, {vwap_expr} "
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
            f"SELECT symbol, trade_date, open, high, low, close, volume, {vwap_expr} "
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
        board_sql = board_like_sql("b.symbol", board_keys, params)
        if board_sql:
            stock_where.append(board_sql)
        sql = (
            "SELECT b.symbol, b.trade_date, b.open, b.high, b.low, b.close, b.volume, "
            f"{vwap_expr_b} "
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
        return pd.DataFrame(
            columns=["symbol", "trade_date", "open", "high", "low", "close", "volume", "vwap"]
        )
    if on_progress:
        on_progress(85, f"合并 {n_read:,} 行并压缩类型…")
    df = pd.concat(chunks, ignore_index=True)
    del chunks
    # category 大幅降低重复代码字符串开销
    df["symbol"] = df["symbol"].astype("category")
    if on_progress:
        on_progress(100, f"面板就绪：{df['symbol'].nunique()} 只 / {len(df):,} 条")
    return df


def stats(db: Session) -> dict:
    global _stats_cache
    if _stats_cache is not None:
        return dict(_stats_cache)

    from ..models import FactorDef

    n_inst = db.scalar(select(func.count()).select_from(Instrument)) or 0
    n_stock = (
        db.scalar(
            select(func.count()).select_from(Instrument).where(
                (Instrument.kind == "stock") | (Instrument.kind.is_(None)) | (Instrument.kind == "")
            )
        )
        or 0
    )
    n_index = (
        db.scalar(select(func.count()).select_from(Instrument).where(Instrument.kind == "index"))
        or 0
    )
    n_bars = db.scalar(select(func.count()).select_from(DailyBar)) or 0
    n_factors = db.scalar(select(func.count()).select_from(FactorDef)) or 0
    # 大体量时跳过全表 group by（约 400 万行过慢）
    if n_bars >= 50_000:
        src = db.execute(select(DailyBar.source).limit(1)).scalar()
        sources = {src or "tdx": int(n_bars)}
    else:
        source_rows = db.execute(select(DailyBar.source, func.count()).group_by(DailyBar.source)).all()
        sources = {s or "": int(c) for s, c in source_rows}
    date_min, date_max = _bar_date_range(db)
    sample_rows = db.execute(
        select(Instrument)
        .where((Instrument.kind == "stock") | (Instrument.kind.is_(None)) | (Instrument.kind == ""))
        .order_by(Instrument.symbol)
        .limit(30)
    ).scalars().all()
    instruments = [
        {
            "symbol": r.symbol,
            "name": (r.name or "").replace(" ", "") or r.symbol,
            "market": r.market,
            "kind": getattr(r, "kind", None) or "stock",
        }
        for r in sample_rows
    ]
    index_rows = (
        db.execute(select(Instrument).where(Instrument.kind == "index").order_by(Instrument.symbol))
        .scalars()
        .all()
    )
    indices = [
        {
            "symbol": r.symbol,
            "name": (r.name or "").replace(" ", "") or r.symbol,
            "market": r.market,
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
        "instruments_sample": instruments,
        "indices_list": indices,
        "symbols": [r["symbol"] for r in instruments],
        "symbols_truncated": int(n_stock) > 30,
    }
    _stats_cache = out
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
    stmt = select(Instrument)
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)
    total = db.scalar(count_stmt) or 0
    rows = db.execute(stmt.order_by(Instrument.symbol).offset(offset).limit(limit)).scalars().all()
    return {
        "total": int(total),
        "items": [
            {
                "symbol": r.symbol,
                "name": (r.name or "").replace(" ", "") or r.symbol,
                "market": r.market,
                "kind": getattr(r, "kind", None) or "stock",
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
