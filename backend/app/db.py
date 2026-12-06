from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False, "timeout": 30},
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
    # 多线程抓取 + 单线程写库时，避免瞬时写锁冲突直接抛 database is locked
    cursor.execute("PRAGMA busy_timeout=30000")
    # 控制在 8MB WAL 左右做 checkpoint，避免 WAL 无限膨胀后拖慢读
    cursor.execute("PRAGMA wal_autocheckpoint=2000")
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


def _columns(conn, table: str) -> set[str]:
    try:
        return {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def ensure_schema() -> None:
    """SQLite 轻量迁移：补列、建索引、清理冗余索引。"""
    with engine.begin() as conn:
        bt_cols = _columns(conn, "backtest_runs")
        if bt_cols and "trades_json" not in bt_cols:
            conn.exec_driver_sql("ALTER TABLE backtest_runs ADD COLUMN trades_json TEXT DEFAULT '[]'")

        inst_cols = _columns(conn, "instruments")
        if inst_cols and "kind" not in inst_cols:
            conn.exec_driver_sql(
                "ALTER TABLE instruments ADD COLUMN kind VARCHAR(16) DEFAULT 'stock'"
            )
        if inst_cols and "board" not in inst_cols:
            conn.exec_driver_sql("ALTER TABLE instruments ADD COLUMN board VARCHAR(16) DEFAULT ''")
        if inst_cols:
            # 历史数据回填板块；只在空值上执行，避免每次启动全表更新
            try:
                from .services.universe import BOARDS

                for b in BOARDS:
                    like = " OR ".join(f"symbol LIKE '{p}'" for p in b.patterns)
                    conn.exec_driver_sql(
                        f"UPDATE instruments SET board = '{b.key}' "
                        f"WHERE (board IS NULL OR board = '') AND ({like})"
                    )
            except Exception:
                pass

        # 区间回测常见过滤：按日期扫描后再按标的；互补 (symbol, trade_date) 唯一索引
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_daily_bars_trade_date_symbol "
            "ON daily_bars (trade_date, symbol)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_instruments_kind ON instruments (kind)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_instruments_board ON instruments (board)"
        )

        # 冗余索引（分别是 uq_bar / ix_daily_bars_trade_date_symbol 的前缀）：
        # 删掉可显著降低插入成本与库体积。create_all 已不再声明它们。
        for name in ("ix_daily_bars_symbol", "ix_daily_bars_trade_date"):
            conn.exec_driver_sql(f"DROP INDEX IF EXISTS {name}")


def optimize_db() -> None:
    """同步结束后的轻量维护：更新统计信息并截断 WAL。"""
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA optimize")
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass
