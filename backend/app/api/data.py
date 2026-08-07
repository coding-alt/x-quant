from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import DailyBar, SyncJob
from ..services import data_hub

router = APIRouter(prefix="/api/data", tags=["data"])


class SyncRequest(BaseModel):
    """symbols 为空则默认同步全部 A 股。"""

    symbols: list[str] | None = None


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)):
    return data_hub.stats(db)


@router.post("/sync")
def sync_data(body: SyncRequest, db: Session = Depends(get_db)):
    try:
        return data_hub.start_sync(db, body.symbols)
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
    db: Session = Depends(get_db),
):
    return data_hub.list_instruments(db, q=q, limit=min(limit, 200), offset=offset)


@router.get("/universe")
def get_universe():
    rows = data_hub.resolve_universe(None)[0]
    return {"total": len(rows), "sample": rows[:20]}


@router.get("/bars/{symbol}")
def get_bars(symbol: str, db: Session = Depends(get_db), limit: int = 120):
    rows = (
        db.execute(
            select(DailyBar)
            .where(DailyBar.symbol == symbol)
            .order_by(DailyBar.trade_date.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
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
