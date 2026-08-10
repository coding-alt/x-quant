"""通用计算任务（回测 / 选股）进度与后台执行。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import ComputeJob, StrategyDef
from . import backtest_engine
from . import runtime_guard

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, str, str], None]

_lock = threading.Lock()
_last_progress_write: dict[int, tuple[float, int, str]] = {}


def _job_dict(job: ComputeJob) -> dict:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "strategy_id": job.strategy_id,
        "progress": json.loads(job.progress_json or "{}"),
        "result": json.loads(job.result_json or "{}"),
        "error": job.error,
        "created_at": job.created_at,
        "finished_at": job.finished_at,
    }


def get_job(db: Session, job_id: int) -> ComputeJob | None:
    return db.get(ComputeJob, job_id)


def job_to_dict(job: ComputeJob) -> dict:
    return _job_dict(job)


def _update_job(job_id: int, **fields: Any) -> None:
    db = SessionLocal()
    try:
        job = db.get(ComputeJob, job_id)
        if not job:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        db.add(job)
        db.commit()
    finally:
        db.close()


def _set_progress(job_id: int, percent: int, stage: str, message: str, log: str | None = None) -> None:
    import time

    now = time.time()
    percent = max(0, min(100, int(percent)))
    last = _last_progress_write.get(job_id)
    # 节流：同阶段同文案且进度变化 <2 且距上次 <0.6s 则跳过（完成态除外）
    if last and percent < 100:
        last_t, last_p, last_msg = last
        if message == last_msg and abs(percent - last_p) < 2 and now - last_t < 0.6:
            return
    _last_progress_write[job_id] = (now, percent, message)

    db = SessionLocal()
    try:
        job = db.get(ComputeJob, job_id)
        if not job:
            return
        prog = json.loads(job.progress_json or "{}")
        logs = list(prog.get("logs") or [])
        line = log or message
        if line and line != (logs[-1].split("] ", 1)[-1] if logs else None):
            ts = datetime.utcnow().strftime("%H:%M:%S")
            logs.append(f"[{ts}] {line}")
            logs = logs[-40:]
        prog.update(
            {
                "percent": percent,
                "stage": stage,
                "message": message,
                "logs": logs,
            }
        )
        job.progress_json = json.dumps(prog, ensure_ascii=False)
        db.add(job)
        db.commit()
    finally:
        db.close()


def _make_cb(job_id: int) -> ProgressCb:
    def cb(percent: int, stage: str, message: str) -> None:
        _set_progress(job_id, percent, stage, message)

    return cb


def start_backtest(
    db: Session,
    strategy_id: int,
    start: str | None = None,
    end: str | None = None,
    cost_bps: float = 10.0,
    boards: list[str] | None = None,
) -> dict:
    strategy = db.get(StrategyDef, strategy_id)
    if not strategy:
        raise ValueError("策略不存在")

    with _lock:
        job = ComputeJob(
            kind="backtest",
            status="running",
            strategy_id=strategy_id,
            progress_json=json.dumps(
                {"percent": 0, "stage": "queued", "message": "任务已创建", "logs": []},
                ensure_ascii=False,
            ),
            result_json="{}",
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        blocked = runtime_guard.try_acquire("backtest", job.id)
        if blocked:
            job.status = "failed"
            job.error = blocked
            job.finished_at = datetime.utcnow()
            db.add(job)
            db.commit()
            # 若仅是「已有回测」，返回运行中任务信息更友好
            snap = runtime_guard.active_snapshot()
            if "backtest" in snap:
                return {
                    "job_id": snap["backtest"],
                    "status": "running",
                    "message": blocked,
                }
            raise ValueError(blocked)

    params = {
        "start": start,
        "end": end,
        "cost_bps": cost_bps,
        "strategy_id": strategy_id,
        "boards": boards,
    }
    thread = threading.Thread(
        target=_run_backtest_job,
        args=(job.id, strategy_id, params),
        daemon=True,
        name=f"backtest-{job.id}",
    )
    thread.start()
    return {"job_id": job.id, "status": "running", "message": "回测已启动"}


def start_screen(
    db: Session,
    strategy_id: int,
    as_of: str | None = None,
    limit: int | None = None,
    boards: list[str] | None = None,
) -> dict:
    strategy = db.get(StrategyDef, strategy_id)
    if not strategy:
        raise ValueError("策略不存在")

    with _lock:
        job = ComputeJob(
            kind="screen",
            status="running",
            strategy_id=strategy_id,
            progress_json=json.dumps(
                {"percent": 0, "stage": "queued", "message": "任务已创建", "logs": []},
                ensure_ascii=False,
            ),
            result_json="{}",
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        blocked = runtime_guard.try_acquire("screen", job.id)
        if blocked:
            job.status = "failed"
            job.error = blocked
            job.finished_at = datetime.utcnow()
            db.add(job)
            db.commit()
            snap = runtime_guard.active_snapshot()
            if "screen" in snap:
                return {
                    "job_id": snap["screen"],
                    "status": "running",
                    "message": blocked,
                }
            raise ValueError(blocked)

    params = {"as_of": as_of, "limit": limit, "strategy_id": strategy_id, "boards": boards}
    thread = threading.Thread(
        target=_run_screen_job,
        args=(job.id, strategy_id, params),
        daemon=True,
        name=f"screen-{job.id}",
    )
    thread.start()
    return {"job_id": job.id, "status": "running", "message": "选股已启动"}


def _run_backtest_job(job_id: int, strategy_id: int, params: dict) -> None:
    import gc
    import traceback

    cb = _make_cb(job_id)
    db = SessionLocal()
    try:
        logger.info(
            "backtest job %s start strategy=%s start=%s end=%s",
            job_id,
            strategy_id,
            params.get("start"),
            params.get("end"),
        )
        cb(1, "init", "初始化回测任务")
        strategy = db.get(StrategyDef, strategy_id)
        if not strategy:
            raise ValueError("策略不存在")
        run = backtest_engine.run_topk_backtest(
            db,
            strategy,
            start=params.get("start"),
            end=params.get("end"),
            cost_bps=float(params.get("cost_bps") or 10.0),
            on_progress=cb,
            existing_run_id=None,
            boards=params.get("boards"),
        )
        # 瘦结果：完整 equity/trades 已在 BacktestRun，避免 job 再驻留一份大 JSON
        result = {
            "run_id": run.id,
            "status": run.status,
            "error": run.error,
            "metrics": json.loads(run.metrics_json or "{}"),
            "params": json.loads(run.params_json or "{}"),
        }
        status = "done" if run.status == "done" else "failed"
        _set_progress(
            job_id,
            100,
            "done" if status == "done" else "failed",
            "回测完成" if status == "done" else (run.error or "回测失败"),
        )
        _update_job(
            job_id,
            status=status,
            result_json=json.dumps(result, ensure_ascii=False),
            error=run.error or "",
            finished_at=datetime.utcnow(),
        )
        logger.info("backtest job %s %s run_id=%s", job_id, status, run.id)
    except MemoryError:
        logger.exception("backtest job %s OOM", job_id)
        msg = "内存不足：请缩小回测区间或减少因子数量；日志见 data/xquant.log"
        _set_progress(job_id, 100, "failed", msg)
        _update_job(job_id, status="failed", error=msg, finished_at=datetime.utcnow())
    except Exception as e:
        logger.exception("backtest job %s failed", job_id)
        tb = traceback.format_exc(limit=8)
        msg = f"{e}"
        _set_progress(job_id, 100, "failed", f"失败: {msg}")
        _update_job(
            job_id,
            status="failed",
            error=f"{msg}\n{tb}",
            finished_at=datetime.utcnow(),
        )
    finally:
        db.close()
        gc.collect()
        runtime_guard.release("backtest", job_id)


def _run_screen_job(job_id: int, strategy_id: int, params: dict) -> None:
    import gc

    cb = _make_cb(job_id)
    db = SessionLocal()
    try:
        cb(1, "init", "初始化选股任务")
        strategy = db.get(StrategyDef, strategy_id)
        if not strategy:
            raise ValueError("策略不存在")
        picks = backtest_engine.screen_stocks(
            db,
            strategy,
            as_of=params.get("as_of"),
            limit=params.get("limit"),
            on_progress=cb,
            boards=params.get("boards"),
        )
        result = {"picks": picks}
        _set_progress(job_id, 100, "done", f"选股完成，共 {len(picks)} 只")
        _update_job(
            job_id,
            status="done",
            result_json=json.dumps(result, ensure_ascii=False),
            finished_at=datetime.utcnow(),
        )
    except Exception as e:
        logger.exception("screen job %s failed", job_id)
        _set_progress(job_id, 100, "failed", f"失败: {e}")
        _update_job(
            job_id,
            status="failed",
            error=str(e),
            finished_at=datetime.utcnow(),
        )
    finally:
        db.close()
        gc.collect()
        runtime_guard.release("screen", job_id)
