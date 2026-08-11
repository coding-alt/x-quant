"""统一日志：控制台 + 文件，东八区时间，便于排查回测/同步崩溃。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import DATA_DIR
from .timeutil import asctime_cn

_LOG_READY = False


def setup_logging(level: int = logging.INFO) -> None:
    global _LOG_READY
    if _LOG_READY:
        return
    _LOG_READY = True

    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fmt.converter = asctime_cn  # type: ignore[method-assign]

    # 避免重复 handler
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)

    log_path = DATA_DIR / "xquant.log"
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        fh = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)

    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
    logging.getLogger(__name__).info("logging ready → %s (Asia/Shanghai)", log_path)
