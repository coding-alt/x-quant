from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="XQUANT_", env_file=".env", extra="ignore")

    app_name: str = "x-quant"
    host: str = "127.0.0.1"
    port: int = 8001
    db_url: str = f"sqlite:///{DATA_DIR / 'xquant.db'}"
    tdx_skill_path: str = str(Path.home() / ".skills-manager/skills/tdx-quant")
    # 日线同步起点（含）；通达信单次最多 800 根，客户端会分页补齐
    sync_start_date: str = "2010-01-01"
    # 兼容旧配置：若仍设置 lookback，则与 start_date 取更早者
    sync_lookback_days: int = 0
    # 同步网络并发度（抓取线程数）。写库由单线程批量完成，故不受 SQLite 写锁限制。
    sync_workers: int = 8
    # 单次事务批量：每 N 个标的或 N 行提交一次，减少 fsync 次数
    sync_batch_symbols: int = 40
    sync_batch_rows: int = 250_000
    # 同步进度写库频率（只数）；前 30 只仍会每只刷新
    sync_progress_every: int = 10
    # 通达信探测失败后的熔断冷却时间（秒）
    tdx_cooldown_seconds: int = 180
    # 通达信单次探测/连接超时（秒）
    tdx_probe_timeout: float = 1.5
    # HTTP 行情源超时（秒）
    http_timeout: float = 12.0
    # 腾讯日线单标的翻页上限（640 根/页；80 页足够 1990 年至今）
    http_max_pages: int = 80
    # 行情统计缓存 TTL（秒），避免前端轮询时反复 count(*) 千万级表
    stats_cache_ttl: float = 30.0
    # 因子计算引擎：auto = Polars 优先、必要时回退 pandas；pandas = 强制旧引擎（A/B 对比用）
    factor_engine: str = "auto"
    # 进程内因子值 LRU 上限（MB）
    factor_cache_mb: int = 512
    # 面板 Parquet 缓存（重复回测直接读盘，免去 SQLite 扫描 + pandas 转换）
    panel_cache_enabled: bool = True
    panel_cache_dir: str = str(DATA_DIR / "cache" / "panels")
    panel_cache_max_files: int = 12
    # 回测硬上限（自然日跨度）；超出则钳制起点，防止一次拖入全历史
    backtest_max_calendar_days: int = 365 * 5
    # 未指定区间时默认回看年数
    backtest_default_years: int = 2
    # 面板行数软上限（含因子预热）；估算超过则拒绝，避免 pandas 爆内存
    # 约覆盖「2 年 + 预热」× 主板/创业板/科创板；再大请缩小股票池
    panel_max_rows: int = 4_200_000
    # 因子预览护栏
    factor_preview_max_symbols: int = 40
    factor_preview_lookback_days: int = 180
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]


settings = Settings()
