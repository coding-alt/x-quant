import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BacktestRun, ComputeJob, StrategyDef
from ..services import backtest_engine, compute_jobs

router = APIRouter(prefix="/api", tags=["strategy"])


class StrategyCreate(BaseModel):
    name: str
    kind: str = "topk"
    description: str = ""
    factors: list[str] = Field(default_factory=lambda: ["MA20"])
    weights: list[float] | None = None
    topk: int = 5
    rebalance_days: int = 5
    code: str = ""


class StrategyUpdate(BaseModel):
    name: str | None = None
    kind: str | None = None
    description: str | None = None
    factors: list[str] | None = None
    weights: list[float] | None = None
    topk: int | None = None
    rebalance_days: int | None = None
    code: str | None = None


class BacktestRequest(BaseModel):
    strategy_id: int
    start: str | None = None
    end: str | None = None
    cost_bps: float = 10.0
    # 股票池板块：main/chinext/star/bse；传 ["all"] 为全 A
    boards: list[str] | None = None


class ScreenRequest(BaseModel):
    strategy_id: int
    as_of: str | None = None
    limit: int | None = None
    boards: list[str] | None = None


def _strategy_dict(r: StrategyDef) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "kind": r.kind,
        "description": r.description,
        "config": json.loads(r.config_json or "{}"),
        "code": r.code,
    }


@router.get("/strategies")
def list_strategies(db: Session = Depends(get_db)):
    rows = db.query(StrategyDef).order_by(StrategyDef.id.desc()).all()
    return [_strategy_dict(r) for r in rows]


@router.get("/strategies/{strategy_id}")
def get_strategy(strategy_id: int, db: Session = Depends(get_db)):
    row = db.get(StrategyDef, strategy_id)
    if not row:
        raise HTTPException(404, "策略不存在")
    return _strategy_dict(row)


@router.post("/strategies")
def create_strategy(body: StrategyCreate, db: Session = Depends(get_db)):
    cfg = {
        "factors": body.factors,
        "weights": body.weights,
        "topk": body.topk,
        "rebalance_days": body.rebalance_days,
    }
    row = StrategyDef(
        name=body.name,
        kind=body.kind,
        description=body.description,
        config_json=json.dumps(cfg, ensure_ascii=False),
        code=body.code,
    )
    db.add(row)
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(400, str(e)) from e
    db.refresh(row)
    return _strategy_dict(row)


@router.put("/strategies/{strategy_id}")
def update_strategy(strategy_id: int, body: StrategyUpdate, db: Session = Depends(get_db)):
    row = db.get(StrategyDef, strategy_id)
    if not row:
        raise HTTPException(404, "策略不存在")

    cfg = json.loads(row.config_json or "{}")
    if body.name is not None:
        row.name = body.name
    if body.kind is not None:
        row.kind = body.kind
    if body.description is not None:
        row.description = body.description
    if body.code is not None:
        row.code = body.code
    if body.factors is not None:
        cfg["factors"] = body.factors
    if body.weights is not None:
        cfg["weights"] = body.weights
    if body.topk is not None:
        cfg["topk"] = body.topk
    if body.rebalance_days is not None:
        cfg["rebalance_days"] = body.rebalance_days
    row.config_json = json.dumps(cfg, ensure_ascii=False)

    try:
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(400, str(e)) from e
    db.refresh(row)
    return _strategy_dict(row)


@router.delete("/strategies/{strategy_id}")
def delete_strategy(strategy_id: int, db: Session = Depends(get_db)):
    row = db.get(StrategyDef, strategy_id)
    if not row:
        raise HTTPException(404, "策略不存在")
    db.delete(row)
    db.commit()
    return {"ok": True, "id": strategy_id}


@router.get("/universe/boards")
def universe_boards():
    from ..services.universe import list_boards

    return {"items": list_boards()}


@router.post("/backtest/run")
def run_backtest(body: BacktestRequest, db: Session = Depends(get_db)):
    try:
        return compute_jobs.start_backtest(
            db,
            strategy_id=body.strategy_id,
            start=body.start,
            end=body.end,
            cost_bps=body.cost_bps,
            boards=body.boards,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/jobs/{job_id}")
def get_compute_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(ComputeJob, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return compute_jobs.job_to_dict(job)


@router.get("/backtest/latest")
def latest_backtest(db: Session = Depends(get_db)):
    """最近一次成功回测（含净值曲线），供前端刷新后恢复展示。"""
    run = (
        db.query(BacktestRun)
        .filter(BacktestRun.status == "done")
        .order_by(BacktestRun.id.desc())
        .first()
    )
    if not run:
        return None
    return _backtest_dict(db, run)


def _backtest_dict(db: Session, run: BacktestRun, *, trades_limit: int | None = None) -> dict:
    holdings = json.loads(run.holdings_json or "[]")
    trades = json.loads(getattr(run, "trades_json", None) or "[]")
    if not isinstance(trades, list):
        trades = []
    trade_count = len(trades)
    if trades_limit is not None:
        trades = trades[:trades_limit]

    last_holdings_picks: list[dict] = []
    if holdings:
        last = holdings[-1] if isinstance(holdings[-1], dict) else {}
        symbols = last.get("holdings") or []
        trade_date = str(last.get("date") or "")
        if symbols:
            from ..models import Instrument

            name_map = {
                r.symbol: ((r.name or "").replace(" ", "") or r.symbol)
                for r in db.query(Instrument).filter(Instrument.symbol.in_(symbols)).all()
            }
            last_holdings_picks = [
                {
                    "symbol": s,
                    "name": name_map.get(s, s),
                    "trade_date": trade_date,
                    "score": float(len(symbols) - i),
                }
                for i, s in enumerate(symbols)
            ]

    strategy = db.get(StrategyDef, run.strategy_id)
    params = json.loads(run.params_json or "{}")
    metrics = json.loads(run.metrics_json or "{}")
    if "trade_count" not in metrics:
        metrics["trade_count"] = trade_count

    return {
        "id": run.id,
        "strategy_id": run.strategy_id,
        "strategy_name": strategy.name if strategy else f"#{run.strategy_id}",
        "status": run.status,
        "error": run.error,
        "params": params,
        "metrics": metrics,
        "equity": json.loads(run.equity_json or "[]"),
        "holdings": holdings,
        "trades": trades,
        "trade_count": trade_count,
        "last_holdings_picks": last_holdings_picks,
        "created_at": run.created_at,
    }


@router.get("/screen/latest")
def latest_screen(db: Session = Depends(get_db)):
    """最近一次成功选股结果。"""
    job = (
        db.query(ComputeJob)
        .filter(ComputeJob.kind == "screen", ComputeJob.status == "done")
        .order_by(ComputeJob.id.desc())
        .first()
    )
    if not job:
        return None
    result = json.loads(job.result_json or "{}")
    return {
        "id": job.id,
        "strategy_id": job.strategy_id,
        "status": job.status,
        "picks": result.get("picks") or [],
        "created_at": job.created_at,
        "finished_at": job.finished_at,
    }


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    """概览页一次拉取：统计 + 最近回测 + 最近选股。"""
    from ..services import data_hub

    bt_row = (
        db.query(BacktestRun)
        .filter(BacktestRun.status == "done")
        .order_by(BacktestRun.id.desc())
        .first()
    )
    screen = latest_screen(db)
    backtest = _backtest_dict(db, bt_row, trades_limit=0) if bt_row else None
    picks = (screen or {}).get("picks") if screen else None
    if not picks and backtest:
        picks = backtest.get("last_holdings_picks") or []
    return {
        "stats": data_hub.stats(db),
        "backtest": backtest,
        "screen": screen,
        "picks": picks or [],
    }


@router.get("/backtest/{run_id}")
def get_backtest(run_id: int, db: Session = Depends(get_db)):
    run = db.get(BacktestRun, run_id)
    if not run:
        raise HTTPException(404, "回测不存在")
    return _backtest_dict(db, run)


@router.delete("/backtest/{run_id}")
def delete_backtest(run_id: int, db: Session = Depends(get_db)):
    run = db.get(BacktestRun, run_id)
    if not run:
        raise HTTPException(404, "回测不存在")
    db.delete(run)
    db.commit()
    return {"ok": True, "id": run_id}


@router.get("/backtest")
def list_backtests(db: Session = Depends(get_db), limit: int = 30):
    rows = db.query(BacktestRun).order_by(BacktestRun.id.desc()).limit(limit).all()
    out = []
    for r in rows:
        strategy = db.get(StrategyDef, r.strategy_id)
        metrics = json.loads(r.metrics_json or "{}")
        params = json.loads(r.params_json or "{}")
        trades = json.loads(getattr(r, "trades_json", None) or "[]")
        if not isinstance(trades, list):
            trades = []
        out.append(
            {
                "id": r.id,
                "strategy_id": r.strategy_id,
                "strategy_name": strategy.name if strategy else f"#{r.strategy_id}",
                "status": r.status,
                "metrics": metrics,
                "params": params,
                "trade_count": int(metrics.get("trade_count") or len(trades)),
                "created_at": r.created_at,
                "error": r.error,
            }
        )
    return out


@router.post("/screen")
def screen(body: ScreenRequest, db: Session = Depends(get_db)):
    try:
        return compute_jobs.start_screen(
            db,
            strategy_id=body.strategy_id,
            as_of=body.as_of,
            limit=body.limit,
            boards=body.boards,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
