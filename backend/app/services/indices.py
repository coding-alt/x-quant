"""主要宽基指数定义（用于基准对比）。"""

from __future__ import annotations

# symbol 统一为 CODE.MARKET，避免与个股 000001 等冲突
MAJOR_INDICES: list[dict[str, str]] = [
    {"symbol": "000001.SH", "name": "上证指数", "market": "SH", "ak": "sh000001"},
    {"symbol": "399001.SZ", "name": "深证成指", "market": "SZ", "ak": "sz399001"},
    {"symbol": "000300.SH", "name": "沪深300指数", "market": "SH", "ak": "sh000300"},
    {"symbol": "000903.SH", "name": "中证100指数", "market": "SH", "ak": "sh000903"},
    {"symbol": "000016.SH", "name": "上证50指数", "market": "SH", "ak": "sh000016"},
    {"symbol": "000852.SH", "name": "中证1000指数", "market": "SH", "ak": "sh000852"},
    {"symbol": "000905.SH", "name": "中证500指数", "market": "SH", "ak": "sh000905"},
    {"symbol": "399330.SZ", "name": "深证100", "market": "SZ", "ak": "sz399330"},
    {"symbol": "399006.SZ", "name": "创业板指", "market": "SZ", "ak": "sz399006"},
    {"symbol": "000688.SH", "name": "科创50指数", "market": "SH", "ak": "sh000688"},
    {"symbol": "899050.BJ", "name": "北证50", "market": "BJ", "ak": "bj899050"},
]

INDEX_BY_SYMBOL = {x["symbol"]: x for x in MAJOR_INDICES}


def is_index_symbol(symbol: str) -> bool:
    s = (symbol or "").upper()
    return "." in s or s in INDEX_BY_SYMBOL


def parse_index_symbol(symbol: str) -> tuple[str, str]:
    """返回 (code6, market)。"""
    s = (symbol or "").strip().upper()
    if "." in s:
        code, market = s.split(".", 1)
        return code, market
    meta = INDEX_BY_SYMBOL.get(s)
    if meta:
        return meta["symbol"].split(".")[0], meta["market"]
    # 兜底：按号段猜市场（仅用于指数号段）
    if s.startswith("399") or s.startswith("39"):
        return s, "SZ"
    if s.startswith("899"):
        return s, "BJ"
    return s, "SH"


def to_ak_index_symbol(symbol: str) -> str:
    meta = INDEX_BY_SYMBOL.get(symbol) or INDEX_BY_SYMBOL.get(symbol.upper())
    if meta:
        return meta["ak"]
    code, market = parse_index_symbol(symbol)
    return f"{market.lower()}{code}"
