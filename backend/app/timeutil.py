"""统一使用东八区（Asia/Shanghai）墙钟时间。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

TZ_CN = ZoneInfo("Asia/Shanghai")


def now_cn() -> datetime:
    """返回无 tzinfo 的东八区当前时间（入库 / 日志墙钟）。"""
    return datetime.now(TZ_CN).replace(tzinfo=None)


def today_cn() -> str:
    return now_cn().strftime("%Y-%m-%d")


def clock_cn(fmt: str = "%H:%M:%S") -> str:
    return now_cn().strftime(fmt)


def asctime_cn(timestamp: float) -> tuple[int, ...]:
    """供 logging.Formatter.converter 使用。"""
    return datetime.fromtimestamp(timestamp, TZ_CN).timetuple()
