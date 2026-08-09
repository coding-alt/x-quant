"""启动入口：端口等配置来自 XQUANT_* 环境变量 / Settings。"""

import uvicorn

from app.config import settings
from app.logging_setup import setup_logging


def main() -> None:
    setup_logging()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
