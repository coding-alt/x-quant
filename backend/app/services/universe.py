"""A 股股票池 / 板块号段定义（用于回测、选股、搜索）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BoardDef:
    key: str
    label: str
    patterns: tuple[str, ...]
    aliases: tuple[str, ...] = ()


# 号段口径：中小板 002/003 并入主板
BOARDS: tuple[BoardDef, ...] = (
    BoardDef(
        key="main",
        label="主板",
        patterns=("600%", "601%", "603%", "605%", "000%", "001%", "002%", "003%"),
        aliases=("主板",),
    ),
    BoardDef(
        key="chinext",
        label="创业板",
        patterns=("300%", "301%"),
        aliases=("创业板", "chinext"),
    ),
    BoardDef(
        key="star",
        label="科创板",
        patterns=("688%",),
        aliases=("科创板", "科创", "kcb", "star"),
    ),
    BoardDef(
        key="bse",
        label="北交所",
        patterns=("43%", "83%", "87%", "88%", "92%"),
        aliases=("北交所", "北证", "bse"),
    ),
)

BOARD_BY_KEY: dict[str, BoardDef] = {b.key: b for b in BOARDS}
DEFAULT_BACKTEST_BOARDS: tuple[str, ...] = ("main", "chinext", "star")


def board_of(symbol: str) -> str:
    """按号段返回板块 key；指数 / 未知返回空串。"""
    s = str(symbol or "")
    if "." in s:
        return ""
    for b in BOARDS:
        for p in b.patterns:
            if s.startswith(p[:-1]):
                return b.key
    return ""


def boards_for_keys(keys: list[str] | None) -> list[str]:
    """过滤掉未知 key，保持顺序去重。"""
    if not keys:
        return []
    out: list[str] = []
    for k in keys:
        if k in BOARD_BY_KEY and k not in out:
            out.append(k)
    return out



def list_boards() -> list[dict]:
    return [{"key": b.key, "label": b.label, "patterns": list(b.patterns)} for b in BOARDS]


def _resolve_key(raw: str) -> str | None:
    k = (raw or "").strip().lower()
    if not k:
        return None
    if k in ("all", "全a", "全市场", "a股"):
        return "all"
    for b in BOARDS:
        if k == b.key or k == b.label.lower() or k in {a.lower() for a in b.aliases}:
            return b.key
    return None


def resolve_boards(
    boards: list[str] | None,
    *,
    default: tuple[str, ...] = DEFAULT_BACKTEST_BOARDS,
) -> tuple[list[str] | None, list[str]]:
    """返回 (板块 keys, 展示名)。

    keys 为 None 表示全 A（不按号段过滤）；否则为所选板块 key 列表。
    """
    if boards is None:
        keys = list(default)
        return keys, [BOARD_BY_KEY[k].label for k in keys if k in BOARD_BY_KEY]

    keys: list[str] = []
    for raw in boards:
        hit = _resolve_key(raw)
        if hit == "all":
            return None, ["全A"]
        if hit and hit not in keys:
            keys.append(hit)

    if not keys:
        keys = list(default)
    return keys, [BOARD_BY_KEY[k].label for k in keys if k in BOARD_BY_KEY]


def patterns_for_board_keys(board_keys: list[str] | None) -> list[str] | None:
    """None=不限制；[]=无匹配；否则为 LIKE 模式。"""
    if board_keys is None:
        return None
    pats: list[str] = []
    for k in board_keys:
        b = BOARD_BY_KEY.get(k)
        if not b:
            continue
        for p in b.patterns:
            if p not in pats:
                pats.append(p)
    return pats


def board_like_sql(
    column: str,
    board_keys: list[str] | None,
    params: dict,
    *,
    prefix: str = "bp",
) -> str | None:
    """生成 `(col LIKE :bp0 OR …)`；不限制返回 None；无模式返回 `1=0`。"""
    pats = patterns_for_board_keys(board_keys)
    if pats is None:
        return None
    if not pats:
        return "1=0"
    parts: list[str] = []
    for i, pat in enumerate(pats):
        key = f"{prefix}{i}"
        params[key] = pat
        parts.append(f"{column} LIKE :{key}")
    return "(" + " OR ".join(parts) + ")"


def search_patterns_for_query(q: str) -> tuple[str, ...] | None:
    """数据管理搜索：中文/别名 → 号段。"""
    hit = _resolve_key(q)
    if not hit or hit == "all":
        return None
    b = BOARD_BY_KEY.get(hit)
    return b.patterns if b else None
