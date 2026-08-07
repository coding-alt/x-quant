"""策略选股与日频 TopK 回测引擎。"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from ..models import BacktestRun, FactorDef, Instrument, StrategyDef
from .data_hub import load_panel
from .expr_engine import eval_on_panel

ProgressCb = Callable[[int, str, str], None]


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


def _score_panel(
    db: Session,
    factor_names: list[str],
    weights: list[float] | None = None,
    on_progress: ProgressCb | None = None,
    progress_from: int = 10,
    progress_to: int = 75,
    panel: pd.DataFrame | None = None,
) -> pd.DataFrame:
    progress = on_progress or _noop_progress
    if panel is None:
        progress(progress_from, "load", "正在加载行情面板…")
        panel = load_panel(
            db,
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

    score = None
    span = max(progress_to - progress_from - 15, 10)
    for i, (name, w) in enumerate(zip(factor_names, weights)):
        fac = db.query(FactorDef).filter(FactorDef.name == name).one_or_none()
        if fac is None:
            raise ValueError(f"因子不存在: {name}")
        pct = progress_from + 8 + int(span * (i / max(len(factor_names), 1)))
        progress(pct, "factor", f"计算因子 {name}（{i + 1}/{len(factor_names)}）…")
        part = eval_on_panel(fac.expression, panel, on_progress=lambda p, msg, _n=name: progress(
            pct + int((span / max(len(factor_names), 1)) * p / 100),
            "factor",
            f"因子 {_n}：{msg}",
        ))
        part = part.rename(columns={"value": name})
        if score is None:
            score = part[["symbol", "trade_date", name]]
            score[name] = score[name] * float(w)
        else:
            score = score.merge(part[["symbol", "trade_date", name]], on=["symbol", "trade_date"], how="outer")
            score[name] = score[name] * float(w)

    assert score is not None
    cols = [c for c in score.columns if c not in ("symbol", "trade_date")]
    progress(progress_to - 5, "cross", "截面标准化并合成得分…")
    out_rows = []
    dates = list(score.groupby("trade_date"))
    for j, (dt, g) in enumerate(dates):
        if j % max(len(dates) // 10, 1) == 0:
            progress(
                progress_to - 5 + int(5 * j / max(len(dates), 1)),
                "cross",
                f"截面处理 {j + 1}/{len(dates)} 个交易日…",
            )
        g = g.copy()
        s = pd.Series(0.0, index=g.index)
        for c in cols:
            x = g[c]
            mu, sd = x.mean(), x.std()
            if sd and not np.isnan(sd) and sd > 0:
                s = s + (x - mu) / sd
            else:
                s = s + x.fillna(0)
        g["score"] = s
        out_rows.append(g[["symbol", "trade_date", "score"]])
    progress(progress_to, "cross", "因子得分合成完成")
    return pd.concat(out_rows, ignore_index=True)


def run_topk_backtest(
    db: Session,
    strategy: StrategyDef,
    start: str | None = None,
    end: str | None = None,
    cost_bps: float = 10.0,
    on_progress: ProgressCb | None = None,
    existing_run_id: int | None = None,
) -> BacktestRun:
    progress = on_progress or _noop_progress
    cfg = json.loads(strategy.config_json or "{}")
    factor_names = cfg.get("factors") or ["MA20"]
    weights = cfg.get("weights")
    topk = int(cfg.get("topk", 5))
    rebalance_days = int(cfg.get("rebalance_days", 5))

    progress(2, "init", f"策略「{strategy.name}」· 因子 {', '.join(factor_names)}")
    progress(3, "load", "正在加载行情面板…")
    panel = load_panel(
        db,
        on_progress=lambda p, msg: progress(3 + int(12 * p / 100), "load", msg),
    )
    scores = _score_panel(
        db,
        factor_names,
        weights,
        on_progress=progress,
        progress_from=15,
        progress_to=70,
        panel=panel,
    )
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

    prices = panel.pivot(index="trade_date", columns="symbol", values="close").sort_index()
    score_wide = scores.pivot(index="trade_date", columns="symbol", values="score").reindex(prices.index)

    if start:
        prices = prices.loc[pd.to_datetime(start) :]
        score_wide = score_wide.loc[prices.index]
    if end:
        prices = prices.loc[: pd.to_datetime(end)]
        score_wide = score_wide.loc[prices.index]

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
    # symbol -> {buy_date, buy_price}
    open_pos: dict[str, dict] = {}
    prev_weights = pd.Series(dtype=float)
    rets = []
    turnovers = []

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
            picks = row.nlargest(topk).index.tolist()
            w = pd.Series(1.0 / max(len(picks), 1), index=picks)
            turnover = (
                w.reindex(prev_weights.index.union(w.index)).fillna(0)
                - prev_weights.reindex(w.index.union(prev_weights.index)).fillna(0)
            ).abs().sum() / 2
            cost = turnover * (cost_bps / 10000.0)

            # 调仓日：卖出不再持有的标的（以当日收盘价结算）
            new_set = set(picks)
            for sym in list(open_pos.keys()):
                if sym not in new_set:
                    px = prices.at[dt, sym] if sym in prices.columns else np.nan
                    if pd.notna(px):
                        _close_trade(sym, dt, float(px))
                    else:
                        open_pos.pop(sym, None)

            # 买入新增标的（以次日开盘近似：用次日收盘，与净值路径一致）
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
            turnovers.append(turnover)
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
                day_ret = float((r * prev_weights[valid] / prev_weights[valid].sum()).sum()) - cost
            else:
                day_ret = -cost
        capital *= 1 + day_ret
        rets.append(day_ret)
        equity.append({"date": str(dates[i + 1].date()), "equity": capital})

    # 期末平仓
    last_dt = dates[-1]
    for sym in list(open_pos.keys()):
        px = prices.at[last_dt, sym] if sym in prices.columns else np.nan
        if pd.notna(px):
            _close_trade(sym, last_dt, float(px))

    # 补名称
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
        params_json=json.dumps({"start": start, "end": end, "cost_bps": cost_bps, **cfg}, ensure_ascii=False),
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
) -> list[dict]:
    progress = on_progress or _noop_progress
    cfg = json.loads(strategy.config_json or "{}")
    factor_names = cfg.get("factors") or ["MA20"]
    weights = cfg.get("weights")
    topk = int(limit or cfg.get("topk", 10))

    progress(2, "init", f"策略「{strategy.name}」· 选股 Top{topk}")
    progress(3, "load", "正在加载行情面板…")
    panel = load_panel(
        db,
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
    )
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
