from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False},
    future=True,
)


@event.listens_for(engine, "connect")
def _sqlite_pragma(dbapi_conn, _):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    # 约 64MB 页缓存，加快区间扫描；temp 进内存降低磁盘抖动
    cursor.execute("PRAGMA cache_size=-65536")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute("PRAGMA mmap_size=268435456")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema() -> None:
    """SQLite 轻量迁移：为已有表补齐新增列。"""
    with engine.begin() as conn:
        bt_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(backtest_runs)").fetchall()}
        if bt_cols and "trades_json" not in bt_cols:
            conn.exec_driver_sql("ALTER TABLE backtest_runs ADD COLUMN trades_json TEXT DEFAULT '[]'")

        inst_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(instruments)").fetchall()}
        if inst_cols and "kind" not in inst_cols:
            conn.exec_driver_sql(
                "ALTER TABLE instruments ADD COLUMN kind VARCHAR(16) DEFAULT 'stock'"
            )

        # 区间回测常见过滤：按日期扫描后再按标的；互补 (symbol, trade_date) 唯一索引
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_daily_bars_trade_date_symbol "
            "ON daily_bars (trade_date, symbol)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_instruments_kind ON instruments (kind)"
        )