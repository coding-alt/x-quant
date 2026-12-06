"""Polars（Rust/Arrow）因子表达式引擎：pandas 引擎的加速路径。

设计原则：
- 结果与 `expr_engine` 的 pandas 实现逐值对齐（NaN/窗口/分位数/回归口径一致）；
- 只覆盖能用窗口表达式表达的算子；DMA / Filter 等有状态算子自动回退 pandas；
- 输入/输出仍以 pandas 为边界，不改变现有调用方契约。
"""

from __future__ import annotations

import ast
import logging
from typing import Any

import numpy as np
import pandas as pd

try:  # pragma: no cover - 依赖缺失时自动回退
    import polars as pl

    POLARS_OK = True
except Exception:  # pragma: no cover
    pl = None  # type: ignore[assignment]
    POLARS_OK = False

logger = logging.getLogger(__name__)

_POS = "__xq_pos"
_ONE = "__xq_one"

# 有状态/无法用窗口表达式表达的算子（后续用 map_batches 实现）
_UNSUPPORTED: set[str] = set()
# DMA / Filter 是逐行有状态算子，Polars 的 map_batches 版本反而比 pandas 慢，
# auto 模式下直接交给 pandas（仍可被强制调用）。
_SLOW_OPS = {"DMA", "Filter"}
_PREFER_CACHE: dict[str, bool] = {}


def prefer_polars(expr: str) -> bool:
    v = _PREFER_CACHE.get(expr)
    if v is not None:
        return v
    from .expr_engine import _parse_expression

    try:
        tree = _parse_expression(expr)
        slow = any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in _SLOW_OPS
            for n in ast.walk(tree)
        )
        out = not slow
    except Exception:
        out = True
    _PREFER_CACHE[expr] = out
    return out


def _dma_numpy(x: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """通达信 DMA：Y = A*X + (1-A)*Y[-1]（与 pandas 逐行实现一致）。"""
    out = np.empty(len(x), dtype=np.float64)
    prev = np.nan
    for i in range(len(x)):
        xi = x[i]
        if np.isnan(xi):
            out[i] = prev
            continue
        ai = alpha[i]
        if np.isnan(ai):
            ai = 0.0
        elif ai < 0.0:
            ai = 0.0
        elif ai > 1.0:
            ai = 1.0
        if np.isnan(prev):
            prev = xi
        else:
            prev = ai * xi + (1.0 - ai) * prev
        out[i] = prev
    return out


def _dma(s, a):
    x = _as_expr(s).fill_nan(None).cast(pl.Float64)
    if isinstance(a, pl.Expr):
        alpha = _as_expr(a).fill_nan(None).cast(pl.Float64)
        combo = pl.struct([x.alias("x"), alpha.alias("a")])

        def _apply_struct(ss: pl.Series) -> pl.Series:
            xs = ss.struct.field("x").fill_null(float("nan")).to_numpy()
            als = ss.struct.field("a").fill_null(float("nan")).to_numpy()
            return pl.Series(_dma_numpy(xs, als), dtype=pl.Float32)

        return combo.map_batches(_apply_struct, return_dtype=pl.Float32).over("symbol")

    av = float(a)

    def _apply(series: pl.Series) -> pl.Series:
        xs = series.fill_null(float("nan")).to_numpy()
        return pl.Series(_dma_numpy(xs, np.full(len(xs), av)), dtype=pl.Float32)

    return x.map_batches(_apply, return_dtype=pl.Float32).over("symbol")


def _filter(cond, n: int):
    """通达信 FILTER：条件成立后 N 根内不再输出（逐标的）。"""
    n = int(n)
    c = _as_expr(cond).fill_nan(False).cast(pl.Boolean).fill_null(False)

    def _apply(series: pl.Series) -> pl.Series:
        flags = series.to_numpy()
        out = np.zeros(len(flags), dtype=np.float32)
        last = -(10**9)
        for h in np.flatnonzero(flags):
            if h - last > n:
                out[h] = 1.0
                last = int(h)
        return pl.Series(out, dtype=pl.Float32)

    return c.map_batches(_apply, return_dtype=pl.Float32).over("symbol")


class UnsupportedExpr(ValueError):
    """该表达式无法由 Polars 引擎表达，调用方应回退 pandas。"""


def _as_expr(v: Any):
    if isinstance(v, pl.Expr):
        return v
    return pl.lit(v)


def _num(v: Any) -> float:
    return float(v)


def _f32(e):
    return _as_expr(e).cast(pl.Float32)


def _f64(e):
    return _as_expr(e).cast(pl.Float64)


def _bool(e):
    """比较结果统一成 0/1 浮点，null 视为 False（与 pandas NaN 比较语义一致）。"""
    return _as_expr(e).cast(pl.Boolean).fill_null(False).cast(pl.Float32)


def _roll(e, method: str, n: int, *, min_samples: int = 1):
    fn = getattr(_as_expr(e), method)
    return fn(int(n), min_samples=min_samples).over("symbol")


def _count_non_null(e, n: int):
    return (
        _as_expr(e)
        .is_not_null()
        .cast(pl.Int64)
        .rolling_sum(int(n), min_samples=1)
        .over("symbol")
    )


def _count_null(e, n: int):
    return (
        _as_expr(e)
        .is_null()
        .cast(pl.Int64)
        .rolling_sum(int(n), min_samples=1)
        .over("symbol")
    )


def _rolling_regression(s, n: int, kind: str):
    """Slope / Rsquare / Resi，等价于 pandas rolling.apply(np.polyfit)。

    x 取窗口内 0..k-1；用滚动和计算 OLS，避免逐窗口 Python 调用。
    含缺失值的窗口 pandas 结果为 NaN，这里同样返回 null。
    """
    n = int(n)
    x = _as_expr(s).fill_nan(None).cast(pl.Float64)
    pos = pl.col(_POS).cast(pl.Int64)
    cnt = _count_non_null(x, n)
    nulls = _count_null(x, n)

    sy = _roll(x, "rolling_sum", n)
    sy2 = _roll(x * x, "rolling_sum", n)
    start = pl.max_horizontal(pos - (n - 1), pl.lit(0, dtype=pl.Int64))
    sxy = _roll(x * pos, "rolling_sum", n) - start.cast(pl.Float64) * sy

    k = cnt.cast(pl.Float64)
    sx = k * (k - 1.0) / 2.0
    sxx = k * (k - 1.0) * (2.0 * k - 1.0) / 6.0
    den = k * sxx - sx * sx
    slope = (k * sxy - sx * sy) / den
    intercept = (sy - slope * sx) / k
    valid = (cnt >= 2) & (nulls == 0)

    if kind == "slope":
        out = slope
    elif kind == "rsquare":
        ss_res = sy2 - intercept * sy - slope * sxy
        ss_tot = sy2 - sy * sy / k
        out = 1.0 - ss_res / (ss_tot + 1e-12)
    elif kind == "resi":
        out = x - (slope * (k - 1.0) + intercept)
    else:  # pragma: no cover
        raise ValueError(kind)
    return pl.when(valid).then(out).otherwise(None).cast(pl.Float32)


def _rolling_corr(a, b, n: int):
    """与 pandas rolling(n, min_periods=2).corr 对齐（成对剔除缺失值）。"""
    n = int(n)
    x = _as_expr(a).fill_nan(None).cast(pl.Float64)
    y = _as_expr(b).fill_nan(None).cast(pl.Float64)
    both = x.is_not_null() & y.is_not_null()
    xz = pl.when(both).then(x).otherwise(0.0)
    yz = pl.when(both).then(y).otherwise(0.0)
    k = (
        both.cast(pl.Int64)
        .rolling_sum(n, min_samples=1)
        .over("symbol")
        .cast(pl.Float64)
    )
    sx = _roll(xz, "rolling_sum", n)
    sy = _roll(yz, "rolling_sum", n)
    sxx = _roll(xz * xz, "rolling_sum", n)
    syy = _roll(yz * yz, "rolling_sum", n)
    sxy = _roll(xz * yz, "rolling_sum", n)
    vx = (sxx - sx * sx / k) / (k - 1.0)
    vy = (syy - sy * sy / k) / (k - 1.0)
    cov = (sxy - sx * sy / k) / (k - 1.0)
    corr = cov / (vx * vy).sqrt()
    valid = (k >= 2) & (vx > 0) & (vy > 0)
    return pl.when(valid).then(corr).otherwise(None).cast(pl.Float32)


def _rolling_rank(s, n: int):
    n = int(n)
    x = _as_expr(s).fill_nan(None).cast(pl.Float64)
    try:
        rank = x.rolling_rank(n, min_samples=1).over("symbol")
    except Exception as e:  # pragma: no cover
        raise UnsupportedExpr(f"rolling_rank 不可用: {e}") from e
    k = _count_non_null(x, n).cast(pl.Float64)
    out = rank / k
    return pl.when(x.is_null()).then(None).otherwise(out).cast(pl.Float32)


def _rolling_arg(s, n: int, mode: str):
    """IdxMax / IdxMin：numpy 滑窗 + 每个标的一次向量化调用。"""
    n = int(n)

    def _apply(series: pl.Series) -> pl.Series:
        arr = series.fill_null(float("nan")).to_numpy().astype(np.float64, copy=False)
        m = len(arr)
        out = np.full(m, np.nan, dtype=np.float64)
        if m >= n:
            from numpy.lib.stride_tricks import sliding_window_view

            w = sliding_window_view(arr, n)
            out[n - 1 :] = (
                np.argmax(w, axis=1) if mode == "max" else np.argmin(w, axis=1)
            )
        for i in range(min(n - 1, m)):
            out[i] = float(np.argmax(arr[: i + 1]) if mode == "max" else np.argmin(arr[: i + 1]))
        return pl.Series(out, dtype=pl.Float32)

    try:
        return (
            _as_expr(s)
            .cast(pl.Float64)
            .map_batches(_apply, return_dtype=pl.Float32)
            .over("symbol")
        )
    except Exception as e:  # pragma: no cover
        raise UnsupportedExpr(f"map_batches 不可用: {e}") from e


def _quantile(s, n: int, q: float):
    n = int(n)
    x = _as_expr(s).fill_nan(None).cast(pl.Float64)
    try:
        return x.rolling_quantile(
            float(q), interpolation="linear", window_size=n, min_samples=1
        ).over("symbol").cast(pl.Float32)
    except Exception as e:  # pragma: no cover
        raise UnsupportedExpr(f"rolling_quantile 不可用: {e}") from e


class _PlEnv:
    def __init__(self, df: "pl.DataFrame"):
        self.df = df
        self.cols = set(df.columns)
        self._n_tmp = 0

    def materialize(self, e):
        """把会被多次引用的子表达式落成一列，避免 Polars 重复计算。"""
        if not isinstance(e, pl.Expr):
            return e
        name = f"__xq_m{self._n_tmp}"
        self._n_tmp += 1
        self.df = self.df.with_columns(e.cast(pl.Float32).alias(name))
        return pl.col(name)

    def feature(self, name: str):
        key = name.lstrip("$")
        if key not in self.cols:
            raise UnsupportedExpr(f"未知字段 ${key}")
        return pl.col(key).cast(pl.Float32)

    def Ref(self, s, n):
        return _as_expr(s).shift(int(n)).over("symbol")

    def Mean(self, s, n):
        # pandas float32 滚动均值内部用 float64 累加后落回 float32；
        # 这里保持一致，否则末位差会让 Cross/比较类因子在“相等”处翻转。
        return _roll(_f64(s).fill_nan(None), "rolling_mean", n).cast(pl.Float32)

    def Std(self, s, n):
        return _roll(_f64(s).fill_nan(None), "rolling_std", n).cast(pl.Float32)

    def Sum(self, s, n):
        return _roll(_f64(s).fill_nan(None), "rolling_sum", n).cast(pl.Float32)

    def Max(self, s, n):
        return _roll(_as_expr(s).fill_nan(None), "rolling_max", n).cast(pl.Float32)

    def Min(self, s, n):
        return _roll(_as_expr(s).fill_nan(None), "rolling_min", n).cast(pl.Float32)

    def Abs(self, s):
        return _as_expr(s).abs()

    def Log(self, s):
        return _as_expr(s).clip(lower_bound=1e-12).log()

    def Greater(self, a, b):
        return pl.max_horizontal(_as_expr(a), _as_expr(b))

    def Less(self, a, b):
        return pl.min_horizontal(_as_expr(a), _as_expr(b))

    def Rank(self, s, n):
        return _rolling_rank(self.materialize(s), n)

    def Quantile(self, s, n, q):
        return _quantile(s, n, q)

    def Slope(self, s, n):
        return _rolling_regression(self.materialize(s), n, "slope")

    def Rsquare(self, s, n):
        return _rolling_regression(self.materialize(s), n, "rsquare")

    def Resi(self, s, n):
        return _rolling_regression(self.materialize(s), n, "resi")

    def IdxMax(self, s, n):
        return _rolling_arg(s, n, "max")

    def IdxMin(self, s, n):
        return _rolling_arg(s, n, "min")

    def Corr(self, a, b, n):
        return _rolling_corr(self.materialize(a), self.materialize(b), n)

    def If(self, cond, a, b):
        c = _as_expr(cond).cast(pl.Float32).fill_null(0.0) > 0
        return pl.when(c).then(_as_expr(a)).otherwise(_as_expr(b))

    def EMA(self, s, n):
        x = _as_expr(s).fill_nan(None).cast(pl.Float64)
        return (
            x.ewm_mean(span=max(int(n), 1), adjust=False, min_samples=1)
            .over("symbol")
            .cast(pl.Float32)
        )

    def Cross(self, a, b):
        aa = _as_expr(self.materialize(a)).cast(pl.Float32)
        bb = _as_expr(self.materialize(b)).cast(pl.Float32)
        prev_a = aa.shift(1).over("symbol")
        prev_b = bb.shift(1).over("symbol")
        out = (aa > bb) & (prev_a <= prev_b)
        return _bool(out)

    def And(self, a, b):
        aa = _as_expr(a).cast(pl.Float32).fill_null(0.0) > 0
        bb = _as_expr(b).cast(pl.Float32).fill_null(0.0) > 0
        return _bool(aa & bb)

    def Or(self, a, b):
        aa = _as_expr(a).cast(pl.Float32).fill_null(0.0) > 0
        bb = _as_expr(b).cast(pl.Float32).fill_null(0.0) > 0
        return _bool(aa | bb)

    def Not(self, a):
        return _bool(_as_expr(a).cast(pl.Float32).fill_null(0.0) <= 0)

    def Power(self, s, n):
        return _as_expr(s) ** float(n)

    def DMA(self, s, a):
        return _dma(s, a)

    def Filter(self, cond, n):
        return _filter(cond, n)


class _PlSafeEval(ast.NodeVisitor):
    ALLOWED = {
        "feature",
        "Ref",
        "Mean",
        "Std",
        "Sum",
        "Max",
        "Min",
        "Abs",
        "Log",
        "Greater",
        "Less",
        "Rank",
        "Quantile",
        "Slope",
        "Rsquare",
        "Resi",
        "IdxMax",
        "IdxMin",
        "Corr",
        "If",
        "EMA",
        "DMA",
        "Cross",
        "Filter",
        "And",
        "Or",
        "Not",
        "Power",
    }

    def __init__(self, env: _PlEnv):
        self.env = env

    def visit(self, node):  # type: ignore[override]
        from .expr_engine import ExprError

        if isinstance(node, ast.Expression):
            return self.visit(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self.ALLOWED:
                return getattr(self.env, node.id)
            raise ExprError(f"不允许的名称: {node.id}")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _UNSUPPORTED:
                raise UnsupportedExpr(f"{node.func.id} 需要回退 pandas")
            func = self.visit(node.func)
            args = [self.visit(a) for a in node.args]
            return func(*args)
        if isinstance(node, ast.BinOp):
            left = self.visit(node.left)
            right = self.visit(node.right)
            if not isinstance(left, pl.Expr) and not isinstance(right, pl.Expr):
                return self._scalar_bin(node.op, left, right)
            left = _as_expr(left)
            right = _as_expr(right)
            op = node.op
            if isinstance(op, ast.Add):
                return left + right
            if isinstance(op, ast.Sub):
                return left - right
            if isinstance(op, ast.Mult):
                return left * right
            if isinstance(op, ast.Div):
                return left / right
            if isinstance(op, ast.Pow):
                return left.pow(right)
            raise ExprError("不支持的二元运算")
        if isinstance(node, ast.UnaryOp):
            val = self.visit(node.operand)
            if isinstance(node.op, ast.USub):
                return -_as_expr(val)
            if isinstance(node.op, ast.UAdd):
                return _as_expr(val)
            raise ExprError("不支持的一元运算")
        if isinstance(node, ast.Compare):
            left = self.visit(node.left)
            results = []
            for op, comp in zip(node.ops, node.comparators):
                right = self.visit(comp)
                if not isinstance(left, pl.Expr) and not isinstance(right, pl.Expr):
                    results.append(self._scalar_cmp(op, left, right))
                else:
                    l = _as_expr(left)
                    r = _as_expr(right)
                    if isinstance(op, ast.Gt):
                        results.append(_bool(l > r))
                    elif isinstance(op, ast.Lt):
                        results.append(_bool(l < r))
                    elif isinstance(op, ast.GtE):
                        results.append(_bool(l >= r))
                    elif isinstance(op, ast.LtE):
                        results.append(_bool(l <= r))
                    elif isinstance(op, ast.Eq):
                        results.append(_bool(l == r))
                    elif isinstance(op, ast.NotEq):
                        results.append(_bool(l != r))
                    else:
                        raise ExprError("不支持的比较")
                left = right
            out = results[0]
            for r in results[1:]:
                if isinstance(out, pl.Expr) or isinstance(r, pl.Expr):
                    out = _bool((_as_expr(out) > 0) & (_as_expr(r) > 0))
                else:
                    out = bool(out) and bool(r)
            return out
        raise ExprError(f"不支持的语法: {type(node).__name__}")

    @staticmethod
    def _scalar_bin(op, left, right):
        from .expr_engine import ExprError

        if isinstance(op, ast.Add):
            return left + right
        if isinstance(op, ast.Sub):
            return left - right
        if isinstance(op, ast.Mult):
            return left * right
        if isinstance(op, ast.Div):
            return left / right
        if isinstance(op, ast.Pow):
            return left**right
        raise ExprError("不支持的二元运算")

    @staticmethod
    def _scalar_cmp(op, left, right):
        from .expr_engine import ExprError

        if isinstance(op, ast.Gt):
            return left > right
        if isinstance(op, ast.Lt):
            return left < right
        if isinstance(op, ast.GtE):
            return left >= right
        if isinstance(op, ast.LtE):
            return left <= right
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        raise ExprError("不支持的比较")


def prepare_panel(df: "pl.DataFrame") -> "pl.DataFrame":
    """补齐 vwap / 组内 0-based 位置列。"""
    out = df
    if "vwap" not in out.columns:
        out = out.with_columns(pl.col("close").alias("vwap"))
    if _POS not in out.columns:
        out = out.with_columns(pl.lit(1, dtype=pl.Int64).alias(_ONE))
        out = out.with_columns(
            (pl.col(_ONE).cum_sum().over("symbol") - 1).alias(_POS)
        )
    return out


def eval_on_panel_pl(expr: str, df: "pl.DataFrame") -> "pl.DataFrame":
    """在已 prepare 的 Polars 面板上求值，返回 symbol/trade_date/value。"""
    if not POLARS_OK:
        raise UnsupportedExpr("polars 不可用")
    from .expr_engine import _parse_expression

    env = _PlEnv(df)
    tree = _parse_expression(expr)
    value = _PlSafeEval(env).visit(tree)
    if not isinstance(value, pl.Expr):
        value = pl.lit(value)
    return env.df.select(
        [
            pl.col("symbol"),
            pl.col("trade_date"),
            value.cast(pl.Float32).alias("value"),
        ]
    )


def panel_to_polars(panel: pd.DataFrame) -> "pl.DataFrame":
    if not POLARS_OK:
        raise UnsupportedExpr("polars 不可用")
    df = pl.from_pandas(panel, include_index=False)
    df = df.with_columns(pl.col("symbol").cast(pl.Utf8))
    return prepare_panel(df)


def eval_values(expr: str, df: "pl.DataFrame") -> np.ndarray:
    """返回与面板行序对齐的 float32 数组（缺失为 NaN）。"""
    out = eval_on_panel_pl(expr, df)
    s = out.get_column("value").fill_null(float("nan"))
    return s.to_numpy().astype(np.float32, copy=False)


def eval_values_or_fallback(
    expr: str,
    panel: pd.DataFrame,
    pl_panel=None,
    *,
    engine: str = "auto",
    on_progress=None,
) -> tuple[np.ndarray | None, str]:
    """Polars 优先；无法表达或报错时回退 pandas。

    返回 (与 panel 行序对齐的 float32 ndarray 或 None, 实际引擎名)。
    None 表示该因子在所有标的上都失败（旧实现会直接跳过）。
    """
    from .expr_engine import eval_on_panel

    if POLARS_OK and engine != "pandas" and prefer_polars(expr):
        try:
            plf = pl_panel if pl_panel is not None else panel_to_polars(panel)
            return eval_values(expr, plf), "polars"
        except UnsupportedExpr:
            pass
        except Exception as e:  # noqa: BLE001
            logger.warning("polars 因子计算失败，回退 pandas: %s: %s", expr[:80], e)

    part = eval_on_panel(expr, panel, on_progress=on_progress)
    if part is None or part.empty:
        return None, "pandas"
    if len(part) == len(panel) and part["value"].dtype == np.float32:
        # 常见快路径：行序一致（load_panel 与 eval_on_panel 都按 symbol/date）。
        # 直接比较 category codes，避免 2M 行字符串比较 / MultiIndex reindex。
        same = False
        ps, pp = part["symbol"], panel["symbol"]
        if (
            isinstance(ps.dtype, pd.CategoricalDtype)
            and isinstance(pp.dtype, pd.CategoricalDtype)
            and ps.cat.categories.equals(pp.cat.categories)
        ):
            same = np.array_equal(ps.cat.codes.to_numpy(), pp.cat.codes.to_numpy())
        else:
            same = np.array_equal(ps.to_numpy(), pp.to_numpy())
        if same and np.array_equal(
            part["trade_date"].to_numpy(), panel["trade_date"].to_numpy()
        ):
            return part["value"].to_numpy(dtype=np.float32, copy=False), "pandas"

    keys = pd.MultiIndex.from_frame(panel[["symbol", "trade_date"]])
    pkeys = pd.MultiIndex.from_frame(part[["symbol", "trade_date"]])
    s = pd.Series(part["value"].to_numpy(dtype=np.float32, copy=False), index=pkeys)
    s = s[~s.index.duplicated(keep="last")]
    vals = s.reindex(keys).to_numpy(dtype=np.float32)
    return vals, "pandas"
