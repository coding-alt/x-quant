"""重计算任务互斥，避免回测 / 同步 / 选股内存峰值叠加。"""

from __future__ import annotations

import logging
import threading
from typing import Literal

logger = logging.getLogger(__name__)

HeavyKind = Literal["backtest", "screen", "sync"]

_lock = threading.Lock()
_active: dict[str, int] = {}

# 互斥组：同组不可并行
_MUTEX_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"backtest", "sync"}),
    frozenset({"backtest", "screen"}),
    frozenset({"screen", "sync"}),
)

_KIND_LABEL = {"backtest": "回测", "screen": "选股", "sync": "同步"}


def _block_reason(kind: HeavyKind) -> str | None:
    if kind in _active:
        return f"已有{_KIND_LABEL.get(kind, kind)}任务进行中（#{_active[kind]}）"
    for group in _MUTEX_GROUPS:
        if kind not in group:
            continue
        for other in group:
            if other != kind and other in _active:
                return (
                    f"当前有{_KIND_LABEL.get(other, other)}任务 #{_active[other]} 运行中，"
                    f"为控制系统内存占用请待其完成后再试"
                )
    return None


def try_acquire(kind: HeavyKind, job_id: int) -> str | None:
    """成功返回 None；失败返回原因（且不占用）。"""
    with _lock:
        reason = _block_reason(kind)
        if reason:
            return reason
        _active[kind] = job_id
        logger.info("runtime acquire %s job=%s active=%s", kind, job_id, dict(_active))
        return None


def release(kind: HeavyKind, job_id: int | None = None) -> None:
    with _lock:
        cur = _active.get(kind)
        if cur is None:
            return
        if job_id is not None and cur != job_id:
            return
        _active.pop(kind, None)
        logger.info("runtime release %s job=%s active=%s", kind, job_id, dict(_active))


def active_snapshot() -> dict[str, int]:
    with _lock:
        return dict(_active)
