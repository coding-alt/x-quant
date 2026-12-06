"""x-quant 性能/连通性自检。

用法：
    python bench.py                 # 只测数据源与只读路径，不写库
    python bench.py --sync 20       # 抽 20 只标的真实同步，统计吞吐（会写库）
    python bench.py --backtest      # 用默认策略跑一段短回测（会写入一条回测记录）
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timedelta

from sqlalchemy import text

from app.db import SessionLocal
from app.models import StrategyDef, SyncJob
from app.services import ak_client, backtest_engine, data_hub
from app.services.http_source import http_client
from app.services.tdx_client import tdx_client


def _timeit(label: str, fn):
    t = time.perf_counter()
    try:
        out = fn()
        dt = time.perf_counter() - t
        size = len(out) if hasattr(out, "__len__") else out
        print(f"  {label:<24} {dt * 1000:8.1f} ms   -> {size}")
        return out
    except Exception as e:  # noqa: BLE001
        dt = time.perf_counter() - t
        print(f"  {label:<24} {dt * 1000:8.1f} ms   !! {e}")
        return None


def bench_sources() -> None:
    print("== 数据源连通性（600519 近 30 天）==")
    _timeit("tencent.kline", lambda: http_client.fetch_tencent_kline("600519", start_date="2026-01-01"))
    _timeit("sina.kline", lambda: http_client.fetch_sina_kline("600519", start_date="2026-01-01"))
    _timeit("eastmoney.kline", lambda: http_client.fetch_eastmoney_kline("600519", start_date="2026-01-01"))
    _timeit("akshare.kline", lambda: ak_client.fetch_kline("600519", start_date="2026-01-01"))
    if tdx_client.available():
        _timeit("tdx.kline", lambda: tdx_client.get_kline("600519", start_date="2026-01-01"))
    else:
        print(f"  tdx.kline                skipped（{tdx_client.status()}）")


def bench_read() -> None:
    print("== 只读路径 ==")
    db = SessionLocal()
    try:
        print("  bars:", db.execute(text("select count(*) from daily_bars")).scalar())
        _timeit("stats(cold)", lambda: data_hub.stats(db))
        _timeit("stats(warm)", lambda: data_hub.stats(db))
        _timeit("estimate_panel", lambda: data_hub.estimate_panel_rows(db, start="2026-01-01", lookback_calendar_days=180))
        panel = _timeit("load_panel(1y)", lambda: data_hub.load_panel(db, start="2026-01-01", lookback_calendar_days=180))
        if panel is not None and hasattr(panel, "empty") and not panel.empty:
            print(f"  panel rows={len(panel):,} symbols={panel['symbol'].nunique()}")
    finally:
        db.close()


def bench_sync(n: int) -> None:
    print(f"== 真实同步 {n} 只 ==")
    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                "select symbol from instruments where COALESCE(kind,'stock')='stock' "
                "order by symbol limit :n"
            ),
            {"n": n},
        ).all()
        symbols = [r[0] for r in rows]
        if not symbols:
            print("  instruments 为空，先跑一次全量同步")
            return
        t = time.perf_counter()
        res = data_hub.start_sync(db, symbols, include_indices=True)
        job_id = res["job_id"]
        while True:
            db.expire_all()
            job = db.get(SyncJob, job_id)
            detail = json.loads(job.detail_json or "{}")
            print(
                f"  {job.status:<8} {detail.get('done', 0)}/{detail.get('total', 0)} "
                f"rows={detail.get('rows', 0)} {detail.get('speed', '')} 只/s"
            )
            if job.status != "running":
                break
            time.sleep(1)
        dt = time.perf_counter() - t
        print(f"  总耗时 {dt:.2f}s，吞吐 {len(symbols) / max(dt, 1e-9):.1f} 只/s，写入 {detail.get('rows', 0):,} 行")
    finally:
        db.close()


def bench_backtest() -> None:
    print("== 短回测（近 3 个月）==")
    db = SessionLocal()
    try:
        strategy = db.query(StrategyDef).first()
        if not strategy:
            print("  无策略")
            return
        _timeit(
            "run_topk_backtest",
            lambda: backtest_engine.run_topk_backtest(
                db, strategy, start="2026-06-01", end="2026-09-11"
            ),
        )
    finally:
        db.close()


def bench_factors() -> None:
    print("== 因子引擎 A/B（近 1 年面板 · 6 因子）==")
    from app.config import settings
    from app.services.factor_cache import factor_cache

    db = SessionLocal()
    try:
        end_row = db.execute(text("SELECT MAX(trade_date) FROM daily_bars")).scalar()
        if not end_row:
            print("  无行情数据")
            return
        end = str(end_row)[:10]
        start = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
        panel = data_hub.load_panel(
            db, start=start, end=end, lookback_calendar_days=180
        )
        print(
            f"  panel {len(panel):,} 行 / {panel['symbol'].nunique()} 只 "
            f"(cache_hit={panel.attrs.get('panel_cache_hit')})"
        )
        available = {r[0] for r in db.execute(text("SELECT name FROM factors")).all()}
        wanted = ("MA20", "ROC20", "STD20", "CORR20", "BETA20", "RANK20")
        names = [n for n in wanted if n in available]
        if not names:
            print("  因子库为空")
            return
        for mode in ("pandas", "auto"):
            factor_cache.clear()
            settings.factor_engine = mode
            t = time.perf_counter()
            out = backtest_engine._score_panel(db, names, panel=panel)
            print(f"  {mode:<7} {time.perf_counter() - t:7.2f}s  -> {len(out):,} 行")
    finally:
        db.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync", type=int, default=0, help="抽 N 只标的真实同步")
    ap.add_argument("--backtest", action="store_true", help="跑一段短回测")
    ap.add_argument("--factors", action="store_true", help="因子引擎 pandas/auto A/B")
    args = ap.parse_args()
    bench_sources()
    bench_read()
    if args.factors:
        bench_factors()
    if args.sync:
        bench_sync(args.sync)
    if args.backtest:
        bench_backtest()


if __name__ == "__main__":
    main()
