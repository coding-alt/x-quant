"""轻量 qlib 风格表达式引擎（基于 pandas，覆盖 Alpha158/360 常用算子）。"""

from __future__ import annotations

import ast
import re
from typing import Any

import numpy as np
import pandas as pd


class ExprError(ValueError):
    pass


def _to_bool(s: pd.Series) -> pd.Series:
    return s.astype(float)


class _Env:
    def __init__(self, frame: pd.DataFrame):
        self.frame = frame

    def feature(self, name: str) -> pd.Series:
        key = name.lstrip("$")
        if key not in self.frame.columns:
            raise ExprError(f"未知字段 ${key}")
        return self.frame[key].astype(float)

    def Ref(self, s: pd.Series, n: int) -> pd.Series:
        return s.groupby(level=0).shift(int(n)) if isinstance(s.index, pd.MultiIndex) else s.shift(int(n))

    def Mean(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).mean()

    def Std(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).std()

    def Sum(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).sum()

    def Max(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).max()

    def Min(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).min()

    def Abs(self, s: pd.Series) -> pd.Series:
        return s.abs()

    def Log(self, s: pd.Series) -> pd.Series:
        return np.log(s.clip(lower=1e-12))

    def Greater(self, a: pd.Series, b: Any) -> pd.Series:
        return pd.Series(np.maximum(a, float(b) if np.isscalar(b) else b), index=a.index)

    def Less(self, a: pd.Series, b: Any) -> pd.Series:
        return pd.Series(np.minimum(a, float(b) if np.isscalar(b) else b), index=a.index)

    def Rank(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).apply(
            lambda x: pd.Series(x).rank(pct=True).iloc[-1], raw=False
        )

    def Quantile(self, s: pd.Series, n: int, q: float) -> pd.Series:
        return s.rolling(int(n), min_periods=1).quantile(float(q))

    def Slope(self, s: pd.Series, n: int) -> pd.Series:
        def _slope(x: np.ndarray) -> float:
            if len(x) < 2:
                return np.nan
            y = np.asarray(x, dtype=float)
            t = np.arange(len(y), dtype=float)
            return float(np.polyfit(t, y, 1)[0])

        return s.rolling(int(n), min_periods=2).apply(_slope, raw=True)

    def Rsquare(self, s: pd.Series, n: int) -> pd.Series:
        def _r2(x: np.ndarray) -> float:
            if len(x) < 2:
                return np.nan
            y = np.asarray(x, dtype=float)
            t = np.arange(len(y), dtype=float)
            coef = np.polyfit(t, y, 1)
            pred = coef[0] * t + coef[1]
            ss_res = ((y - pred) ** 2).sum()
            ss_tot = ((y - y.mean()) ** 2).sum()
            return float(1 - ss_res / (ss_tot + 1e-12))

        return s.rolling(int(n), min_periods=2).apply(_r2, raw=True)

    def Resi(self, s: pd.Series, n: int) -> pd.Series:
        def _resi(x: np.ndarray) -> float:
            if len(x) < 2:
                return np.nan
            y = np.asarray(x, dtype=float)
            t = np.arange(len(y), dtype=float)
            coef = np.polyfit(t, y, 1)
            return float(y[-1] - (coef[0] * t[-1] + coef[1]))

        return s.rolling(int(n), min_periods=2).apply(_resi, raw=True)

    def IdxMax(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).apply(lambda x: float(np.argmax(x)), raw=True)

    def IdxMin(self, s: pd.Series, n: int) -> pd.Series:
        return s.rolling(int(n), min_periods=1).apply(lambda x: float(np.argmin(x)), raw=True)

    def Corr(self, a: pd.Series, b: pd.Series, n: int) -> pd.Series:
        return a.rolling(int(n), min_periods=2).corr(b)

    def If(self, cond: pd.Series, a: Any, b: Any) -> pd.Series:
        return pd.Series(np.where(_to_bool(cond) > 0, a, b), index=cond.index)

    def EMA(self, s: pd.Series, n: int) -> pd.Series:
        """通达信 EMA：等价于 ewm(span=n, adjust=False)。"""
        return s.ewm(span=max(int(n), 1), adjust=False).mean()

    def DMA(self, s: pd.Series, a: Any) -> pd.Series:
        """通达信 DMA(X,A)：Y = A*X + (1-A)*Y[-1]，A 可为常数或序列（通常落在 0~1）。"""
        x = s.astype(float).to_numpy()
        if np.isscalar(a):
            alpha = np.full(len(x), float(a), dtype=float)
        else:
            alpha = pd.Series(a, index=s.index).astype(float).to_numpy()
        alpha = np.clip(np.nan_to_num(alpha, nan=0.0), 0.0, 1.0)
        y = np.empty(len(x), dtype=float)
        y[:] = np.nan
        prev = np.nan
        for i in range(len(x)):
            xi = x[i]
            if np.isnan(xi):
                y[i] = prev
                continue
            if np.isnan(prev):
                prev = xi
            else:
                ai = alpha[i]
                prev = ai * xi + (1.0 - ai) * prev
            y[i] = prev
        return pd.Series(y, index=s.index)

    def Cross(self, a: pd.Series, b: Any) -> pd.Series:
        """A 上穿 B：当日 A>B 且昨日 A<=B。"""
        aa = a.astype(float)
        bb = pd.Series(float(b) if np.isscalar(b) else b, index=aa.index).astype(float)
        prev_a = aa.shift(1)
        prev_b = bb.shift(1)
        return ((aa > bb) & (prev_a <= prev_b)).astype(float)

    def Filter(self, cond: pd.Series, n: int) -> pd.Series:
        """通达信 FILTER：条件成立后 N 根内不再重复输出。"""
        flags = (_to_bool(cond) > 0).to_numpy()
        out = np.zeros(len(flags), dtype=float)
        cool = 0
        n = max(int(n), 0)
        for i, hit in enumerate(flags):
            if cool > 0:
                cool -= 1
                continue
            if hit:
                out[i] = 1.0
                cool = n
        return pd.Series(out, index=cond.index)

    def And(self, a: Any, b: Any) -> pd.Series:
        aa = _to_bool(pd.Series(a))
        bb = _to_bool(pd.Series(b, index=aa.index))
        return ((aa > 0) & (bb > 0)).astype(float)

    def Or(self, a: Any, b: Any) -> pd.Series:
        aa = _to_bool(pd.Series(a))
        bb = _to_bool(pd.Series(b, index=aa.index))
        return ((aa > 0) | (bb > 0)).astype(float)

    def Not(self, a: Any) -> pd.Series:
        aa = _to_bool(pd.Series(a))
        return (aa <= 0).astype(float)

    def Power(self, s: pd.Series, n: Any) -> pd.Series:
        return s.astype(float) ** float(n)


_FEATURE_RE = re.compile(r"\$([a-zA-Z_][a-zA-Z0-9_]*)")


def _rewrite(expr: str) -> str:
    # $close -> feature('close')
    expr = _FEATURE_RE.sub(r"feature('\1')", expr)
    # allow bare Greater/Less etc via env methods — already names
    return expr


class _SafeEval(ast.NodeVisitor):
    ALLOWED_FUNCS = {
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

    def __init__(self, env: _Env):
        self.env = env

    def visit(self, node):  # type: ignore[override]
        if isinstance(node, ast.Expression):
            return self.visit(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self.ALLOWED_FUNCS:
                return getattr(self.env, node.id)
            raise ExprError(f"不允许的名称: {node.id}")
        if isinstance(node, ast.Call):
            func = self.visit(node.func)
            args = [self.visit(a) for a in node.args]
            return func(*args)
        if isinstance(node, ast.BinOp):
            left, right = self.visit(node.left), self.visit(node.right)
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
                return left**right
            raise ExprError("不支持的二元运算")
        if isinstance(node, ast.UnaryOp):
            val = self.visit(node.operand)
            if isinstance(node.op, ast.USub):
                return -val
            if isinstance(node.op, ast.UAdd):
                return val
            raise ExprError("不支持的一元运算")
        if isinstance(node, ast.Compare):
            left = self.visit(node.left)
            results = []
            for op, comp in zip(node.ops, node.comparators):
                right = self.visit(comp)
                if isinstance(op, ast.Gt):
                    results.append(left > right)
                elif isinstance(op, ast.Lt):
                    results.append(left < right)
                elif isinstance(op, ast.GtE):
                    results.append(left >= right)
                elif isinstance(op, ast.LtE):
                    results.append(left <= right)
                elif isinstance(op, ast.Eq):
                    results.append(left == right)
                elif isinstance(op, ast.NotEq):
                    results.append(left != right)
                else:
                    raise ExprError("不支持的比较")
                left = right
            out = results[0]
            for r in results[1:]:
                out = out & r
            return out.astype(float)
        raise ExprError(f"不支持的语法: {type(node).__name__}")


def eval_expression(expr: str, df: pd.DataFrame) -> pd.Series:
    """对单标的按时间排序的 OHLCV DataFrame 计算表达式。"""
    data = df.copy()
    if "vwap" not in data.columns:
        data["vwap"] = data["close"]
    env = _Env(data)
    rewritten = _rewrite(expr)
    tree = ast.parse(rewritten, mode="eval")
    value = _SafeEval(env).visit(tree)
    if not isinstance(value, pd.Series):
        value = pd.Series(value, index=data.index)
    return value.astype(float)


def eval_on_panel(expr: str, panel: pd.DataFrame, on_progress=None) -> pd.DataFrame:
    """panel 需含 symbol, trade_date, ohlcv。返回 symbol/trade_date/value。"""
    rows = []
    groups = list(panel.groupby("symbol", sort=False))
    total = max(len(groups), 1)
    for i, (symbol, g) in enumerate(groups):
        g = g.sort_values("trade_date").reset_index(drop=True)
        try:
            s = eval_expression(expr, g)
        except Exception:
            continue
        part = pd.DataFrame(
            {
                "symbol": symbol,
                "trade_date": g["trade_date"].values,
                "value": s.values,
            }
        )
        rows.append(part)
        if on_progress and (i % max(total // 20, 1) == 0 or i + 1 == total):
            on_progress(int(100 * (i + 1) / total), f"已处理 {i + 1}/{total} 只标的")
    if not rows:
        return pd.DataFrame(columns=["symbol", "trade_date", "value"])
    return pd.concat(rows, ignore_index=True)
