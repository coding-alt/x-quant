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
    sync_lookback_days: int = 800
    sync_workers: int = 8
    sync_progress_every: int = 20
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]


settings = Settings()
