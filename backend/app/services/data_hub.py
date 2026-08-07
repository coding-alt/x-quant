"""多源行情同步：TDX 优先，akshare 兜底；默认同步全 A。"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pandas as pd
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import DailyBar, Instrument, SyncJob
from . import ak_client
from .tdx_client import tdx_client

logger = logging.getLogger(__name__)

_sync_lock = threading.Lock()
_active_job_id: int | None = None
_date_range_cache: tuple[str | None, str | None] | None = None
_stats_cache: dict | None = None


def invalidate_stats_cache() -> None:
    global _date_range_cache, _stats_cache
    _date_range_cache = None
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


def fetch_bars_failover(symbol: str, lookback_days: int | None = None) -> pd.DataFrame:
    days = lookback_days or settings.sync_lookback_days
    try:
        df = tdx_client.get_kline(symbol, count=min(days, 800))
        if df is not None and not df.empty:
            return df.tail(days)
    except Exception as e:
        logger.warning("TDX failed for %s: %s", symbol, e)
    return ak_client.fetch_kline(symbol, lookback_days=days)


def upsert_bars(db: Session, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    symbol = str(df["symbol"].iloc[0])
    dates = df["trade_date"].tolist()
    db.execute(delete(DailyBar).where(DailyBar.symbol == symbol, DailyBar.trade_date.in_(dates)))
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


def ensure_instrument(db: Session, symbol: str, name: str = "", market: str = "") -> None:
    inst = db.get(Instrument, symbol)
    if inst is None:
        if not market:
            if symbol.startswith(("60", "68")):
                market = "SH"
            elif symbol.startswith(("00", "30")):
                market = "SZ"
            else:
                market = "BJ"
        db.add(Instrument(symbol=symbol, name=name or symbol, market=market))
    else:
        if name:
            inst.name = name
        inst.updated_at = datetime.utcnow()


def resolve_universe(symbols: list[str] | None = None) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """返回 (codes, names, markets)。symbols 为空则拉全 A。"""
    if symbols:
        names = ak_client.fetch_spot_names()
        markets = {}
        for s in symbols:
            if s.startswith(("60", "68")):
                markets[s] = "SH"
            elif s.startswith(("00", "30")):
                markets[s] = "SZ"
            else:
                markets[s] = "BJ"
        return symbols, names, markets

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
    return codes, names, markets


def _sync_one(symbol: str, name: str, market: str) -> dict:
    db = SessionLocal()
    try:
        df = fetch_bars_failover(symbol)
        n = upsert_bars(db, df)
        ensure_instrument(db, symbol, name=name, market=market)
        db.commit()
        return {
            "symbol": symbol,
            "rows": n,
            "source": str(df["source"].iloc[0]) if n else "",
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
        with _sync_lock:
            if _active_job_id == job_id:
                _active_job_id = None


def start_sync(db: Session, symbols: list[str] | None = None) -> dict:
    """启动同步任务（默认全 A），立即返回 job_id。"""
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

        codes, names, markets = resolve_universe(symbols)
        if not codes:
            raise ValueError("未能获取 A 股列表，请检查网络或稍后重试")

        job = SyncJob(
            status="running",
            detail_json=json.dumps({"total": len(codes), "done": 0, "ok": 0, "fail": 0, "rows": 0}, ensure_ascii=False),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        _active_job_id = job.id

    thread = threading.Thread(
        target=_run_sync_job,
        args=(job.id, codes, names, markets),
        daemon=True,
        name=f"sync-job-{job.id}",
    )
    thread.start()
    return {
        "job_id": job.id,
        "status": "running",
        "total": len(codes),
        "message": f"已启动全市场同步，共 {len(codes)} 只" if symbols is None else f"已启动同步 {len(codes)} 只",
    }


# 兼容旧调用名
def sync_symbols(db: Session, symbols: list[str] | None = None) -> dict:
    return start_sync(db, symbols)


def load_panel(
    db: Session,
    symbols: list[str] | None = None,
    on_progress=None,
) -> pd.DataFrame:
    """快速加载日线面板（pd.read_sql，避免 ORM 逐行开销）。"""
    if on_progress:
        on_progress(0, "查询 SQLite 日线…")
    sql = (
        "SELECT symbol, trade_date, open, high, low, close, volume, amount "
        "FROM daily_bars"
    )
    params: dict | list | None = None
    if symbols:
        placeholders = ",".join([f":s{i}" for i in range(len(symbols))])
        sql += f" WHERE symbol IN ({placeholders})"
        params = {f"s{i}": s for i, s in enumerate(symbols)}
    sql += " ORDER BY symbol, trade_date"
    df = pd.read_sql(sql, con=db.get_bind(), params=params)
    if df.empty:
        return df
    if on_progress:
        on_progress(80, f"已读取 {len(df):,} 行，整理字段…")
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    vol = df["volume"].replace(0, pd.NA)
    df["vwap"] = (df["amount"] / vol).fillna(df["close"])
    if on_progress:
        on_progress(100, f"面板就绪：{df['symbol'].nunique()} 只 / {len(df):,} 条")
    return df


def stats(db: Session) -> dict:
    global _stats_cache
    if _stats_cache is not None:
        return dict(_stats_cache)

    from ..models import FactorDef

    n_inst = db.scalar(select(func.count()).select_from(Instrument)) or 0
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
        select(Instrument).order_by(Instrument.symbol).limit(30)
    ).scalars().all()
    instruments = [
        {
            "symbol": r.symbol,
            "name": (r.name or "").replace(" ", "") or r.symbol,
            "market": r.market,
        }
        for r in sample_rows
    ]
    out = {
        "instruments": int(n_inst),
        "bars": int(n_bars),
        "factors": int(n_factors),
        "sources": sources,
        "date_min": date_min,
        "date_max": date_max,
        "instruments_sample": instruments,
        "symbols": [r["symbol"] for r in instruments],
        "symbols_truncated": int(n_inst) > 30,
    }
    _stats_cache = out
    return dict(out)


def list_instruments(
    db: Session,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    filters = []
    if q:
        like = f"%{q.strip()}%"
        filters.append((Instrument.symbol.like(like)) | (Instrument.name.like(like)))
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
