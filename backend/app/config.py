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
    # 同步并行度：过高会与回测叠峰 OOM，默认 2
    sync_workers: int = 2
    # 同步进度写库频率（只数）；前 30 只仍会每只刷新
    sync_progress_every: int = 10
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
