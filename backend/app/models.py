from datetime import datetime

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .timeutil import now_cn


class Instrument(Base):
    __tablename__ = "instruments"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    market: Mapped[str] = mapped_column(String(8), default="SZ")
    kind: Mapped[str] = mapped_column(String(16), default="stock", index=True)  # stock / index
    board: Mapped[str] = mapped_column(String(16), default="", index=True)  # main/chinext/star/bse
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)


class DailyBar(Base):
    __tablename__ = "daily_bars"
    # 只保留两个真正有用的索引：
    # - uq_bar(symbol, trade_date)：覆盖按标的取区间，也是 symbol 单列前缀
    # - (trade_date, symbol)：覆盖按日期扫描，也是 trade_date 单列前缀
    # 原来的 ix_symbol / ix_trade_date 完全冗余，只会拖慢写入、放大库体积。
    __table_args__ = (
        UniqueConstraint("symbol", "trade_date", name="uq_bar"),
        Index("ix_daily_bars_trade_date_symbol", "trade_date", "symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[str] = mapped_column(String(10))
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(16), default="")


class FactorDef(Base):
    __tablename__ = "factors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expression: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(32), default="custom")
    source: Mapped[str] = mapped_column(String(32), default="custom")  # qlib_alpha158 / qlib_alpha360 / custom
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)


class StrategyDef(Base):
    __tablename__ = "strategies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(32), default="topk")  # topk / expression / python
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    code: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    equity_json: Mapped[str] = mapped_column(Text, default="[]")
    holdings_json: Mapped[str] = mapped_column(Text, default="[]")
    trades_json: Mapped[str] = mapped_column(Text, default="[]")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)


class SyncJob(Base):
    __tablename__ = "sync_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ComputeJob(Base):
    """回测 / 选股等长任务。"""

    __tablename__ = "compute_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # backtest | screen
    status: Mapped[str] = mapped_column(String(16), default="pending")
    strategy_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    progress_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_cn)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)