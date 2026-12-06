"""进程内因子值 LRU 缓存。

同一份面板（相同的标的集、区间、预热、数据版本）上重复回测/选股时，
因子值可以直接复用，避免 Alpha158 这类因子被反复计算。

- 键：(panel_key, expression)
- 值：与面板行序对齐的 float32 ndarray
- 容量按字节控制，超限淘汰最久未使用项
"""

from __future__ import annotations

import threading
from collections import OrderedDict

import numpy as np


class FactorCache:
    def __init__(self, max_bytes: int = 512 * 1024 * 1024) -> None:
        self.max_bytes = max(0, int(max_bytes))
        self._lock = threading.Lock()
        self._data: "OrderedDict[tuple[str, str], np.ndarray]" = OrderedDict()
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get(self, key: tuple[str, str]) -> np.ndarray | None:
        with self._lock:
            arr = self._data.get(key)
            if arr is None:
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return arr

    def put(self, key: tuple[str, str], arr: np.ndarray) -> None:
        if self.max_bytes <= 0 or arr is None:
            return
        nbytes = int(arr.nbytes)
        if nbytes > self.max_bytes:
            return
        with self._lock:
            old = self._data.pop(key, None)
            if old is not None:
                self._bytes -= int(old.nbytes)
            self._data[key] = arr
            self._bytes += nbytes
            while self._bytes > self.max_bytes and self._data:
                _, evicted = self._data.popitem(last=False)
                self._bytes -= int(evicted.nbytes)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._bytes = 0

    def stats(self) -> dict:
        with self._lock:
            return {
                "entries": len(self._data),
                "bytes": self._bytes,
                "hits": self.hits,
                "misses": self.misses,
            }


factor_cache = FactorCache()
try:  # 允许通过 XQUANT_FACTOR_CACHE_MB 调整
    from ..config import settings as _settings

    factor_cache = FactorCache(int(_settings.factor_cache_mb) * 1024 * 1024)
except Exception:  # pragma: no cover
    pass
