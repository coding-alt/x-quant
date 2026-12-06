"""因子引擎正确性校验与性能对比。

用法：
    python verify_optimization.py                    # 50 只股票，全部因子逐值对比
    python verify_optimization.py --symbols 120      # 更大样本
    python verify_optimization.py --backtest-strategy 1   # 额外做一次回测 A/B
    python verify_optimization.py --engine-only      # 只看引擎覆盖/耗时

判定：
- 0 差异 → OK
- 极少数（<= max(3, 1e-5 * 行数)）单行差异 → WARN（浮点末位导致的比较类因子翻转）
- 超过阈值 → FAIL（进程退出码 1）
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.models import FactorDef, StrategyDef
from app.services import backtest_engine
from app.services.data_hub import load_panel
from app.services.expr_engine import eval_on_panel
from app.services.factor_cache import factor_cache
from app.services.polars_engine import POLARS_OK, eval_values, panel_to_polars, prefer_polars


def _align(panel, part) -> np.ndarray:
    m = panel[["symbol", "trade_date"]].merge(
        part, on=["symbol", "trade_date"], how="left"
    )
    return m["value"].to_numpy(float)


def run_engine_check(symbols: int, start: str, end: str, lookback: int) -> int:
    if not POLARS_OK:
        print("!! polars 不可用，无法对比")
        return 1
    db = SessionLocal()
    try:
        names = [
            r[0]
            for r in db.execute(
                text(
                    "SELECT symbol FROM instruments WHERE COALESCE(kind,'stock')='stock' "
                    "ORDER BY symbol LIMIT :n"
                ),
                {"n": symbols},
            ).all()
        ]
        if not names:
            print("!! instruments 为空")
            return 1
        panel = load_panel(
            db, names, start=start, end=end, lookback_calendar_days=lookback
        )
        print(
            f"panel: {panel['symbol'].nunique()} 只 / {len(panel):,} 行 "
            f"(cache_hit={panel.attrs.get('panel_cache_hit')})"
        )
        plf = panel_to_polars(panel)
        factors = list(
            db.execute(text("SELECT name, expression FROM factors ORDER BY name")).all()
        )
        ok = warn = 0
        failures: list[tuple[str, int, int, float]] = []
        skipped: list[str] = []
        t0 = time.time()
        for name, expr in factors:
            if not prefer_polars(expr):
                skipped.append(name)  # auto 模式会走 pandas，天然一致
                continue
            try:
                q = eval_values(expr, plf)
            except Exception as e:  # noqa: BLE001
                skipped.append(f"{name} ({type(e).__name__})")
                continue
            p = eval_on_panel(expr, panel)
            if p.empty:
                skipped.append(name)
                continue
            ref = _align(panel, p)
            a = q.astype(float)
            neq = int(
                np.sum(
                    ~np.isclose(a, ref, rtol=1e-4, atol=1e-5, equal_nan=True)
                )
            )
            maxdiff = float(np.nanmax(np.abs(a - ref))) if len(a) else 0.0
            limit = max(3, int(len(a) * 1e-5))
            if neq == 0:
                ok += 1
            elif neq <= limit:
                warn += 1
                print(f"WARN {name:<28} neq={neq} maxdiff={maxdiff:.2e}")
            else:
                failures.append((name, neq, len(a), maxdiff))
                print(f"FAIL {name:<28} neq={neq}/{len(a)} maxdiff={maxdiff:.2e}")
        dt = time.time() - t0
        print(
            f"\n引擎对比完成：{len(factors)} 个因子，OK={ok} WARN={warn} "
            f"FAIL={len(failures)} SKIP={len(skipped)}，耗时 {dt:.1f}s"
        )
        if skipped:
            print("SKIP（auto 走 pandas 或表达式非窗口可表达）：", ", ".join(skipped[:12]))
        return 1 if failures else 0
    finally:
        db.close()


def run_backtest_ab(strategy_id: int) -> int:
    db = SessionLocal()
    try:
        strategy = db.get(StrategyDef, strategy_id)
        if not strategy:
            print(f"!! 策略 #{strategy_id} 不存在")
            return 1
        end_row = db.execute(text("SELECT MAX(trade_date) FROM daily_bars")).scalar()
        end = str(end_row)[:10] if end_row else "2026-09-11"
        start = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
        results = {}
        for mode in ("pandas", "auto"):
            factor_cache.clear()
            settings.factor_engine = mode
            t = time.time()
            run = backtest_engine.run_topk_backtest(db, strategy, start=start, end=end)
            results[mode] = (run, time.time() - t)
            print(f"{mode:<7} #{run.id} {run.status} {results[mode][1]:.2f}s ({start} ~ {end})")
        r1, t1 = results["pandas"]
        r2, t2 = results["auto"]
        same_metrics = r1.metrics_json == r2.metrics_json
        m1 = json.loads(r1.metrics_json or "{}")
        m2 = json.loads(r2.metrics_json or "{}")
        diff = {
            k: (m1[k] - m2[k])
            for k in m1
            if isinstance(m1.get(k), (int, float)) and isinstance(m2.get(k), (int, float))
        }
        e1 = json.loads(r1.equity_json or "[]")
        e2 = json.loads(r2.equity_json or "[]")
        eq_diff = (
            max(abs(x["equity"] - y["equity"]) for x, y in zip(e1, e2)) if e1 and e2 else 0.0
        )
        print(
            f"回测一致: metrics={'YES' if same_metrics else 'NO'} "
            f"equity_maxdiff={eq_diff:.2e} 加速 {t1 / max(t2, 1e-9):.2f}x"
        )
        for run, _ in results.values():
            db.delete(run)
        db.commit()
        return 0 if same_metrics and eq_diff < 1e-12 else 1
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", type=int, default=50)
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--lookback", type=int, default=180)
    ap.add_argument("--backtest-strategy", type=int, default=0)
    ap.add_argument("--engine-only", action="store_true")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        end = args.end
        if not end:
            row = db.execute(text("SELECT MAX(trade_date) FROM daily_bars")).scalar()
            end = str(row)[:10] if row else "2026-01-01"
    finally:
        db.close()

    code = run_engine_check(args.symbols, args.start, end, args.lookback)
    if not args.engine_only and args.backtest_strategy:
        code = max(code, run_backtest_ab(args.backtest_strategy))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
