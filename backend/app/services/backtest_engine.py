"""策略选股与日频 TopK 回测引擎。"""

from __future__ import annotations

import gc
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..models import BacktestRun, FactorDef, Instrument, StrategyDef
from . import polars_engine
from .data_hub import load_panel
from .factor_cache import factor_cache
from .universe import resolve_boards

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, str, str], None]

# 因子最大窗口约 60 交易日；日历预热留足余量
FACTOR_LOOKBACK_DAYS = 180


@dataclass
class Metrics:
    total_return: float
    annual_return: float
    max_drawdown: float
    sharpe: float
    win_rate: float
    turnover: float
    trade_count: int = 0


def _noop_progress(percent: int, stage: str, message: str) -> None:
    return None


def resolve_backtest_window(
    db: Session,
    start: str | None,
    end: str | None,
) -> tuple[str, str]:
    """钳制回测区间：缺省用最近 N 年；跨度超过上限则截断起点。"""
    row = db.execute(text("SELECT min(trade_date), max(trade_date) FROM daily_bars")).one()
    db_min = str(row[0])[:10] if row and row[0] is not None else None
    db_max = str(row[1])[:10] if row and row[1] is not None else None
    if not db_max:
        raise ValueError("库内无行情，请先同步数据")

    end_ts = pd.Timestamp(end[:10] if end else db_max)
    if end_ts > pd.Timestamp(db_max):
        end_ts = pd.Timestamp(db_max)

    if start:
        start_ts = pd.Timestamp(start[:10])
    else:
        start_ts = end_ts - pd.DateOffset(years=int(settings.backtest_default_years))

    if db_min and start_ts < pd.Timestamp(db_min):
        start_ts = pd.Timestamp(db_min)

    max_days = max(int(settings.backtest_max_calendar_days), 60)
    if (end_ts - start_ts).days > max_days:
        start_ts = end_ts - pd.Timedelta(days=max_days)
        if db_min and start_ts < pd.Timestamp(db_min):
            start_ts = pd.Timestamp(db_min)

    if start_ts >= end_ts:
        raise ValueError("回测区间无效：开始日期必须早于结束日期")

    return start_ts.strftime("%Y-%m-%d"), end_ts.strftime("%Y-%m-%d")


def _cross_contrib(part: pd.DataFrame, col: str, weight: float) -> pd.DataFrame:
    """单因子截面 z-score 贡献（与历史语义一致）。"""
    g = part.groupby("trade_date", sort=False)[col]
    mu = g.transform("mean")
    sd = g.transform("std")
    x = part[col]
    valid_sd = sd.notna() & (sd > 0)
    z = (x - mu) / sd
    fallback = x.fillna(0.0)
    contrib = z.where(valid_sd, fallback)
    contrib = contrib.mask(valid_sd & x.isna(), np.nan)
    return pd.DataFrame(
        {
            "symbol": part["symbol"].astype(str).to_numpy(),
            "trade_date": part["trade_date"].to_numpy(copy=False),
            "score": (contrib * float(weight)).astype(np.float32).to_numpy(),
        }
    )


def _cross_contrib_arrays(
    values: np.ndarray,
    date_positions: list[np.ndarray],
    weight: float,
) -> np.ndarray:
    """与旧 `_cross_contrib` 逐值对齐的截面 z-score（numpy，按日期分组）。"""
    out = np.empty(values.shape[0], dtype=np.float32)
    w = float(weight)
    for idx in date_positions:
        v = values[idx]
        nanmask = np.isnan(v)
        k = int(v.size - int(nanmask.sum()))
        mu = np.float32(np.nanmean(v)) if k >= 1 else np.float32(np.nan)
        sd = np.float32(np.nanstd(v, ddof=1)) if k >= 2 else np.float32(np.nan)
        if np.isfinite(sd) and sd > 0:
            c = (v - mu) / sd
            c = np.where(nanmask, np.nan, c)
        else:
            # 截面不足 2 个样本 / 方差为 0：退化为原值（缺失记 0），与 pandas 语义一致
            c = np.where(nanmask, 0.0, v)
        out[idx] = (c * w).astype(np.float32)
    return out


def _score_panel(
    db: Session,
    factor_names: list[str],
    weights: list[float] | None = None,
    on_progress: ProgressCb | None = None,
    progress_from: int = 10,
    progress_to: int = 75,
    panel: pd.DataFrame | None = None,
    score_start: str | None = None,
    score_end: str | None = None,
) -> pd.DataFrame:
    progress = on_progress or _noop_progress
    if panel is None:
        progress(progress_from, "load", "正在加载行情面板…")
        panel = load_panel(
            db,
            start=score_start,
            end=score_end,
            lookback_calendar_days=FACTOR_LOOKBACK_DAYS,
            enforce_max_rows=True,
            on_progress=lambda p, msg: progress(
                progress_from + int(8 * p / 100),
                "load",
                msg,
            ),
        )
    if panel.empty:
        return pd.DataFrame()

    n_sym = int(panel["symbol"].nunique())
    n_bars = len(panel)
    progress(
        progress_from + 8,
        "load",
        f"行情已加载：{n_sym} 只标的，{n_bars:,} 条 K 线",
    )

    weights = weights or [1.0] * len(factor_names)
    if len(weights) != len(factor_names):
        raise ValueError("weights 与 factor_names 长度不一致")

    # 一次查出所有因子表达式，避免逐因子查询
    defs = {
        f.name: f.expression
        for f in db.execute(select(FactorDef).where(FactorDef.name.in_(factor_names)))
        .scalars()
        .all()
    }
    for n in factor_names:
        if n not in defs:
            raise ValueError(f"因子不存在: {n}")

    # 只对评分区间做截面合成；因子仍在完整面板（含预热）上计算
    date_series = panel["trade_date"]
    mask = None
    if score_start:
        mask = date_series >= pd.to_datetime(score_start)
    if score_end:
        m2 = date_series <= pd.to_datetime(score_end)
        mask = m2 if mask is None else (mask & m2)
    pos_arr = np.arange(len(panel)) if mask is None else np.flatnonzero(mask.to_numpy())
    if pos_arr.size == 0:
        return pd.DataFrame()
    sub = panel.iloc[pos_arr]
    date_positions = [np.asarray(v) for v in sub.groupby("trade_date", sort=False).indices.values()]
    keys_out = sub[["symbol", "trade_date"]].reset_index(drop=True)
    keys_out["symbol"] = keys_out["symbol"].astype(str)

    panel_key = str(panel.attrs.get("panel_key") or "")
    engine_mode = str(getattr(settings, "factor_engine", "auto") or "auto").lower()
    plf = None
    if engine_mode != "pandas":
        try:
            plf = polars_engine.panel_to_polars(panel)
        except Exception as e:  # noqa: BLE001
            logger.warning("面板转 Polars 失败，回退 pandas: %s", e)
            engine_mode = "pandas"
            plf = None

    acc = np.zeros(pos_arr.size, dtype=np.float32)
    ok = np.ones(pos_arr.size, dtype=bool)
    span = max(progress_to - progress_from - 15, 10)
    n_factors = max(len(factor_names), 1)
    used = {"polars": 0, "pandas": 0, "cache": 0, "skipped": 0}
    factors_done = 0

    for i, (name, w) in enumerate(zip(factor_names, weights)):
        pct = progress_from + 8 + int(span * (i / n_factors))
        # 缓存键包含表达式：自定义因子改表达式后不会命中旧值
        ck = (panel_key, f"{name}\x00{defs[name]}") if panel_key else None
        values = factor_cache.get(ck) if ck else None
        from_cache = values is not None
        if from_cache:
            used["cache"] += 1
            progress(pct, "factor", f"计算因子 {name}（{i + 1}/{n_factors} · 缓存命中）…")
        else:
            progress(pct, "factor", f"计算因子 {name}（{i + 1}/{n_factors}）…")
            values, engine_used = polars_engine.eval_values_or_fallback(
                defs[name],
                panel,
                plf,
                engine=engine_mode,
                on_progress=lambda p, msg, _n=name: progress(
                    pct + int((span / n_factors) * p / 100),
                    "factor",
                    f"因子 {_n}：{msg}",
                ),
            )
            if values is not None and ck is not None and len(values) == len(panel):
                factor_cache.put(ck, values)
            used[engine_used] = used.get(engine_used, 0) + 1

        if values is None or len(values) != len(panel):
            used["skipped"] += 1
            logger.warning("因子 %s 计算为空，已跳过", name)
            continue

        contrib = _cross_contrib_arrays(values[pos_arr], date_positions, w)
        # 任一因子贡献为 NaN → 最终得分 NaN（与原 `Series.add` 语义一致）
        ok &= ~np.isnan(contrib)
        acc += np.where(np.isnan(contrib), np.float32(0.0), contrib).astype(np.float32)
        factors_done += 1

    if factors_done == 0:
        return pd.DataFrame()
    out = keys_out
    out["score"] = np.where(ok, acc, np.nan).astype(np.float32)
    progress(
        progress_to,
        "cross",
        f"因子得分合成完成（{out['trade_date'].nunique()} 个交易日 · "
        f"polars {used['polars']} / pandas {used['pandas']} / 缓存 {used['cache']}）",
    )
    return out


def run_topk_backtest(
    db: Session,
    strategy: StrategyDef,
    start: str | None = None,
    end: str | None = None,
    cost_bps: float = 10.0,
    on_progress: ProgressCb | None = None,
    existing_run_id: int | None = None,
    boards: list[str] | None = None,
) -> BacktestRun:
    progress = on_progress or _noop_progress
    cfg = json.loads(strategy.config_json or "{}")
    factor_names = cfg.get("factors") or ["MA20"]
    weights = cfg.get("weights")
    topk = int(cfg.get("topk", 5))
    rebalance_days = int(cfg.get("rebalance_days", 5))
    board_keys, board_labels = resolve_boards(boards)

    try:
        start, end = resolve_backtest_window(db, start, end)
    except ValueError as e:
        run = BacktestRun(
            strategy_id=strategy.id,
            status="failed",
            error=str(e),
            params_json=json.dumps(
                {
                    "start": start,
                    "end": end,
                    "cost_bps": cost_bps,
                    "boards": board_keys,
                    "board_labels": board_labels,
                    **cfg,
                },
                ensure_ascii=False,
            ),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    pool_desc = "、".join(board_labels) if board_labels else "全A"
    progress(2, "init", f"策略「{strategy.name}」· 股票池 {pool_desc} · 因子 {', '.join(factor_names)}")
    progress(3, "load", f"按区间加载行情 {start} ~ {end}（{pool_desc}）…")
    panel_symbols = 0
    panel_bars = 0
    try:
        panel = load_panel(
            db,
            start=start,
            end=end,
            lookback_calendar_days=FACTOR_LOOKBACK_DAYS,
            enforce_max_rows=True,
            board_keys=board_keys,
            on_progress=lambda p, msg: progress(3 + int(12 * p / 100), "load", msg),
        )
        panel_symbols = int(panel["symbol"].nunique()) if not panel.empty else 0
        panel_bars = int(len(panel))
        scores = _score_panel(
            db,
            factor_names,
            weights,
            on_progress=progress,
            progress_from=15,
            progress_to=70,
            panel=panel,
            score_start=start,
            score_end=end,
        )
    except MemoryError as e:
        logger.exception("backtest OOM")
        run = BacktestRun(
            strategy_id=strategy.id,
            status="failed",
            error=str(e) or "内存不足：请缩小回测区间或减少因子数量后重试",
            params_json=json.dumps({"start": start, "end": end, "cost_bps": cost_bps, **cfg}, ensure_ascii=False),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    progress(72, "panel", "准备价格矩阵…")
    if scores.empty or panel.empty:
        run = BacktestRun(
            strategy_id=strategy.id,
            status="failed",
            error="无行情或因子数据，请先同步数据并确认因子存在",
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    # 只保留交易区间收盘价，立刻释放完整 panel（含因子预热段）
    start_ts = pd.to_datetime(start)
    end_ts = pd.to_datetime(end)
    close_long = panel.loc[
        (panel["trade_date"] >= start_ts) & (panel["trade_date"] <= end_ts),
        ["symbol", "trade_date", "close"],
    ].copy()
    del panel
    gc.collect()

    prices = (
        close_long.pivot(index="trade_date", columns="symbol", values="close")
        .sort_index()
        .astype(np.float32)
    )
    del close_long
    score_wide = (
        scores.pivot(index="trade_date", columns="symbol", values="score")
        .reindex(prices.index)
        .astype(np.float32)
    )
    del scores
    gc.collect()

    dates = list(prices.index)
    if len(dates) < rebalance_days + 2:
        run = BacktestRun(strategy_id=strategy.id, status="failed", error="样本过短")
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    progress(78, "sim", f"开始模拟交易，共 {len(dates)} 个交易日…")
    capital = 1.0
    equity = []
    holdings_log = []
    trades: list[dict] = []
    open_pos: dict[str, dict] = {}
    prev_weights = pd.Series(dtype=np.float32)
    rets = []
    turnovers = []

    def _limit_up_pct(sym: str) -> float:
        s = str(sym)
        if s.startswith(("300", "301", "688")):
            return 0.20
        if s.startswith(("8", "4", "9")) and len(s) == 6 and s[0] in "489":
            # 北交所等宽松；保守按 30%
            if s.startswith(("43", "83", "87", "88", "92")):
                return 0.30
        return 0.10

    # 每标的首个有效交易日（用于过滤次新；连板幻觉的主要来源）
    first_pos: dict[str, int] = {}
    for sym in prices.columns:
        col = prices[sym]
        valid = col.notna() & (col > 0)
        if valid.any():
            first_pos[sym] = int(np.argmax(valid.to_numpy()))

    def _close_trade(sym: str, sell_date, sell_price: float) -> None:
        pos = open_pos.pop(sym, None)
        if not pos:
            return
        buy_px = float(pos["buy_price"])
        if buy_px <= 0 or not np.isfinite(sell_price) or sell_price <= 0:
            ret = 0.0
        else:
            ret = float(sell_price / buy_px - 1.0)
        trades.append(
            {
                "symbol": sym,
                "buy_date": pos["buy_date"],
                "sell_date": str(pd.Timestamp(sell_date).date()),
                "buy_price": buy_px,
                "sell_price": float(sell_price),
                "return": ret,
            }
        )

    def _can_enter(sym: str, entry_i: int, signal_i: int) -> bool:
        """过滤次新，并避免信号日已涨停导致次日无法买入。"""
        fp = first_pos.get(sym)
        if fp is None or entry_i - fp < 60:
            return False
        if sym not in prices.columns:
            return False
        px_sig = prices.iat[signal_i, prices.columns.get_loc(sym)]
        px_prev = prices.iat[signal_i - 1, prices.columns.get_loc(sym)] if signal_i > 0 else np.nan
        if not np.isfinite(px_sig) or not np.isfinite(px_prev) or px_prev <= 0:
            return False
        lim = _limit_up_pct(sym)
        # 信号日接近涨停：次日大概率买不进
        if px_sig / px_prev - 1.0 >= lim * 0.97:
            return False
        return True

    total_steps = max(len(dates) - 1, 1)
    for i, dt in enumerate(dates[:-1]):
        if i % max(total_steps // 20, 1) == 0:
            progress(
                78 + int(15 * i / total_steps),
                "sim",
                f"回测进度 {i + 1}/{total_steps} · 净值 {capital:.4f}",
            )
        if i % rebalance_days == 0:
            row = score_wide.loc[dt].dropna()
            if row.empty:
                picks = []
            else:
                ranked = row.sort_values(ascending=False)
                tmp = ranked.reset_index()
                tmp.columns = ["symbol", "score"]
                tmp = tmp.sort_values(["score", "symbol"], ascending=[False, True], kind="mergesort")
                # 多取候选，过滤次新/涨停后再截断到 topk
                cand = tmp["symbol"].tolist()
                picks = []
                entry_i = i + 1
                for sym in cand:
                    if len(picks) >= topk:
                        break
                    if _can_enter(sym, entry_i, i):
                        picks.append(sym)
            w = pd.Series(np.float32(1.0 / max(len(picks), 1)), index=picks, dtype=np.float32)
            turnover = (
                w.reindex(prev_weights.index.union(w.index)).fillna(0)
                - prev_weights.reindex(w.index.union(prev_weights.index)).fillna(0)
            ).abs().sum() / 2
            cost = float(turnover) * (cost_bps / 10000.0)

            new_set = set(picks)
            for sym in list(open_pos.keys()):
                if sym not in new_set:
                    px = prices.at[dt, sym] if sym in prices.columns else np.nan
                    if pd.notna(px):
                        _close_trade(sym, dt, float(px))
                    else:
                        open_pos.pop(sym, None)

            entry_dt = dates[i + 1]
            entry_date = str(pd.Timestamp(entry_dt).date())
            for sym in picks:
                if sym in open_pos:
                    continue
                px = prices.at[entry_dt, sym] if sym in prices.columns else np.nan
                if pd.isna(px) or float(px) <= 0:
                    continue
                open_pos[sym] = {"buy_date": entry_date, "buy_price": float(px)}

            prev_weights = w
            turnovers.append(float(turnover))
            holdings_log.append({"date": str(pd.Timestamp(dt).date()), "holdings": picks})
        else:
            cost = 0.0
            turnovers.append(0.0)

        if prev_weights.empty:
            day_ret = 0.0
        else:
            px0 = prices.loc[dt, prev_weights.index]
            px1 = prices.loc[dates[i + 1], prev_weights.index]
            valid = px0.notna() & px1.notna() & (px0 > 0)
            if valid.any():
                r = px1[valid] / px0[valid] - 1.0
                # 涨跌停近似：单日收益裁剪，抑制连板复利幻觉
                lim = pd.Series(
                    [_limit_up_pct(s) for s in r.index],
                    index=r.index,
                    dtype=np.float64,
                )
                r = r.clip(lower=-lim - 0.012, upper=lim + 0.012)
                day_ret = float((r * prev_weights[valid] / prev_weights[valid].sum()).sum()) - cost
            else:
                day_ret = -cost
        capital *= 1 + day_ret
        rets.append(day_ret)
        equity.append({"date": str(dates[i + 1].date()), "equity": capital})

    last_dt = dates[-1]
    for sym in list(open_pos.keys()):
        px = prices.at[last_dt, sym] if sym in prices.columns else np.nan
        if pd.notna(px):
            _close_trade(sym, last_dt, float(px))

    del prices, score_wide
    gc.collect()

    syms = list({t["symbol"] for t in trades})
    name_map = {}
    if syms:
        name_map = {
            r.symbol: ((r.name or "").replace(" ", "") or r.symbol)
            for r in db.query(Instrument).filter(Instrument.symbol.in_(syms)).all()
        }
    for t in trades:
        t["name"] = name_map.get(t["symbol"], t["symbol"])

    progress(95, "metrics", "汇总绩效指标…")
    rets_arr = np.asarray(rets, dtype=float)
    eq = np.asarray([e["equity"] for e in equity], dtype=float)
    peak = np.maximum.accumulate(eq)
    dd = (eq / peak - 1).min() if len(eq) else 0.0
    ann = float(eq[-1] ** (252 / max(len(eq), 1)) - 1) if len(eq) else 0.0
    vol = float(rets_arr.std() * np.sqrt(252)) if len(rets_arr) > 1 else 0.0
    sharpe = float((rets_arr.mean() * 252) / (vol + 1e-12)) if vol else 0.0
    metrics = Metrics(
        total_return=float(eq[-1] - 1) if len(eq) else 0.0,
        annual_return=ann,
        max_drawdown=float(dd),
        sharpe=sharpe,
        win_rate=float((rets_arr > 0).mean()) if len(rets_arr) else 0.0,
        turnover=float(np.mean(turnovers)) if turnovers else 0.0,
        trade_count=len(trades),
    )

    run = BacktestRun(
        strategy_id=strategy.id,
        status="done",
        params_json=json.dumps(
            {
                "start": start,
                "end": end,
                "cost_bps": cost_bps,
                "boards": board_keys,
                "board_labels": board_labels,
                **cfg,
                "panel_symbols": panel_symbols,
                "panel_bars": panel_bars,
                "engine": "topk_v4_limit",
            },
            ensure_ascii=False,
        ),
        metrics_json=json.dumps(asdict(metrics), ensure_ascii=False),
        equity_json=json.dumps(equity, ensure_ascii=False),
        holdings_json=json.dumps(holdings_log[-80:], ensure_ascii=False),
        trades_json=json.dumps(trades, ensure_ascii=False),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    progress(99, "save", f"结果已保存 · 年化 {ann:.2%} · 回撤 {dd:.2%} · 交易 {len(trades)} 笔")
    return run


def screen_stocks(
    db: Session,
    strategy: StrategyDef,
    as_of: str | None = None,
    limit: int | None = None,
    on_progress: ProgressCb | None = None,
    boards: list[str] | None = None,
) -> list[dict]:
    progress = on_progress or _noop_progress
    cfg = json.loads(strategy.config_json or "{}")
    factor_names = cfg.get("factors") or ["MA20"]
    weights = cfg.get("weights")
    # limit 显式传入时优先；否则用策略 config.topk（与回测持仓数一致）
    topk = int(limit) if limit is not None else int(cfg.get("topk", 5))
    topk = max(1, topk)
    board_keys, board_labels = resolve_boards(boards)
    pool_desc = "、".join(board_labels) if board_labels else "全A"

    progress(2, "init", f"策略「{strategy.name}」· 股票池 {pool_desc} · 选股 Top{topk}")
    end = as_of or None
    if end:
        start = (pd.Timestamp(end) - pd.Timedelta(days=FACTOR_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    else:
        end_row = db.execute(text("SELECT max(trade_date) FROM daily_bars")).scalar()
        end = str(end_row) if end_row else None
        start = (
            (pd.Timestamp(end) - pd.Timedelta(days=FACTOR_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
            if end
            else None
        )
    progress(3, "load", f"加载选股窗口 {start or '…'} ~ {end or '…'}（{pool_desc}）…")
    panel = load_panel(
        db,
        start=start,
        end=end,
        lookback_calendar_days=0,
        enforce_max_rows=True,
        board_keys=board_keys,
        on_progress=lambda p, msg: progress(3 + int(12 * p / 100), "load", msg),
    )
    scores = _score_panel(
        db,
        factor_names,
        weights,
        on_progress=progress,
        progress_from=15,
        progress_to=85,
        panel=panel,
        score_start=None,
        score_end=end,
    )
    del panel
    gc.collect()
    if scores.empty:
        return []

    progress(88, "rank", "按最新交易日排序…")
    if as_of:
        dt = pd.to_datetime(as_of)
        day = scores[scores["trade_date"] == dt]
    else:
        latest = scores["trade_date"].max()
        day = scores[scores["trade_date"] == latest]
    day = day.sort_values("score", ascending=False).head(topk)

    progress(94, "meta", "匹配股票名称…")
    names = {}
    if not day.empty:
        names = {
            i.symbol: (i.name or "").replace(" ", "") or i.symbol
            for i in db.query(Instrument).filter(Instrument.symbol.in_(day["symbol"].tolist())).all()
        }
    picks = [
        {
            "symbol": r.symbol,
            "name": names.get(r.symbol, r.symbol),
            "trade_date": str(pd.Timestamp(r.trade_date).date()),
            "score": float(r.score),
        }
        for r in day.itertuples(index=False)
    ]
    progress(99, "done", f"选出 {len(picks)} 只候选")
    return picks


def ensure_default_strategy(db: Session) -> StrategyDef:
    row = db.query(StrategyDef).filter(StrategyDef.name == "默认动量TopK").one_or_none()
    if row:
        return row
    names = {f.name for f in db.query(FactorDef).all()}
    factors = [n for n in ("MA20", "ROC20", "STD20") if n in names] or (["KMID"] if "KMID" in names else [])
    if not factors and names:
        factors = [sorted(names)[0]]
    row = StrategyDef(
        name="默认动量TopK",
        kind="topk",
        config_json=json.dumps({"factors": factors or ["MA20"], "topk": 5, "rebalance_days": 5}, ensure_ascii=False),
        description="基于 qlib 风格动量/波动因子的等权 TopK",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
