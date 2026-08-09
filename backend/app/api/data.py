from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import DailyBar, SyncJob
from ..services import data_hub
from ..services.indices import MAJOR_INDICES

router = APIRouter(prefix="/api/data", tags=["data"])


class SyncRequest(BaseModel):
    """symbols 为空则默认同步全部 A 股 + 主要指数。"""

    symbols: list[str] | None = None
    include_indices: bool = True


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)):
    return data_hub.stats(db)


@router.post("/sync")
def sync_data(body: SyncRequest, db: Session = Depends(get_db)):
    try:
        return data_hub.start_sync(db, body.symbols, include_indices=body.include_indices)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/sync-indices")
def sync_indices(db: Session = Depends(get_db)):
    """仅同步主要宽基指数。"""
    try:
        return data_hub.start_sync_indices(db)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db), limit: int = 20):
    rows = db.query(SyncJob).order_by(SyncJob.id.desc()).limit(limit).all()
    return [data_hub.job_to_dict(r) for r in rows]


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(SyncJob, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return data_hub.job_to_dict(job)


@router.get("/instruments")
def list_instruments(
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    kind: str | None = None,
    db: Session = Depends(get_db),
):
    return data_hub.list_instruments(
        db, q=q, limit=min(limit, 200), offset=offset, kind=kind
    )


@router.get("/indices")
def list_indices(db: Session = Depends(get_db)):
    """已入库指数 + 预定义清单。"""
    stored = data_hub.list_instruments(db, kind="index", limit=100)
    return {
        "defined": MAJOR_INDICES,
        "total": stored["total"],
        "items": stored["items"],
    }


@router.get("/universe")
def get_universe():
    rows = data_hub.resolve_universe(None)[0]
    return {"total": len(rows), "sample": rows[:20]}


@router.get("/bars/{symbol}")
def get_bars(
    symbol: str,
    db: Session = Depends(get_db),
    limit: int = 800,
    start: str | None = None,
    end: str | None = None,
):
    """按标的取日线；可传 start/end（YYYY-MM-DD）限定区间。"""
    stmt = select(DailyBar).where(DailyBar.symbol == symbol)
    if start:
        stmt = stmt.where(DailyBar.trade_date >= start[:10])
    if end:
        stmt = stmt.where(DailyBar.trade_date <= end[:10])
    stmt = stmt.order_by(DailyBar.trade_date.desc()).limit(min(max(limit, 1), 2500))
    rows = db.execute(stmt).scalars().all()
    if not rows:
        raise HTTPException(404, f"无数据: {symbol}")
    rows = list(reversed(rows))
    return [
        {
            "trade_date": r.trade_date,
            "open": r.open,
            "high": r.high,
            "low": r.low,
            "close": r.close,
            "volume": r.volume,
            "source": r.source,
        }
        for r in rows
    ]
