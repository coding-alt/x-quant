"""通达信公式 → 可回测/选股的数值因子包。

来源公式：
1) 牛熊自适应均线 / 主力入场（Kaufman ER + DMA）
2) 买卖线交叉（EMA2 vs 回归投影 EMA42）

说明：
- COST/CAPITAL/画线类指令无法无成本复现，已转为等价可计算信号。
- 因子均为日频截面可用的连续值或 0/1 信号。
"""

from __future__ import annotations

# Kaufman ER30 → CS → CQ
_ER30 = "Abs($close-Ref($close,30))/(Sum(Abs($close-Ref($close,1)),30)+1e-12)"
_CS2 = f"({_ER30})*(0.8-2.0/24.0)+2.0/24.0"
_CQ2 = f"Power({_CS2},2)"
# M熊 := EMA(DMA(CLOSE,CQ2),2)
_MXIONG = f"EMA(DMA($close,{_CQ2}),2)"
# 买线 / 卖线
_BUY_LINE = "EMA($close,2)"
_SELL_LINE = "EMA(Slope($close,21)*21+$close,42)"

TDX_CUSTOM_FACTORS: list[dict[str, str]] = [
    # —— 公式1：自适应牛熊 / 主力 ——
    {
        "name": "TDX_ER30",
        "expression": _ER30,
        "description": "Kaufman效率系数ER(30)：趋势路程/波动路程，越大越趋势",
    },
    {
        "name": "TDX_CQ2",
        "expression": _CQ2,
        "description": "自适应平滑系数CQ2=CS^2，通达信牛熊DMA权重",
    },
    {
        "name": "TDX_MXIONG",
        "expression": _MXIONG,
        "description": "M熊：EMA(DMA(C,CQ2),2)，自适应牛熊中枢线",
    },
    {
        "name": "TDX_MXIONG_MOM",
        "expression": f"{_MXIONG}/Ref({_MXIONG},1)-1",
        "description": "M熊斜率：>0.1%近似牛段，< -0.3%近似熊段",
    },
    {
        "name": "TDX_BULL_GAP",
        "expression": f"$close/({_MXIONG}+1e-12)-1",
        "description": "价格相对M熊偏离；正值偏牛区，负值偏熊区",
    },
    {
        "name": "TDX_BULL_ZONE",
        "expression": f"($close>{_MXIONG})*({_MXIONG}>Ref({_MXIONG},1))",
        "description": "【处于牛区】：价在M熊上方且M熊上行（0/1）",
    },
    {
        "name": "TDX_BEAR_ZONE",
        "expression": f"($close<{_MXIONG})*({_MXIONG}<=Ref({_MXIONG},1))",
        "description": "【处于熊区】：价在M熊下方且M熊走平/下行（0/1）",
    },
    {
        "name": "TDX_MAIN_FORCE",
        "expression": f"Filter($close/Ref($close,1)>1.05,34)*($close>{_MXIONG})",
        "description": "主力入场：34日内首根>5%阳，且收盘站上M熊（0/1）",
    },
    {
        "name": "TDX_MAIN_FORCE_STRONG",
        "expression": (
            f"Filter($close/Ref($close,1)>1.05,34)"
            f"*($close>{_MXIONG})"
            f"*($close/Ref($close,1)>1.092)"
            f"*($close==$high)"
        ),
        "description": "主力强势入场：入场日涨幅>9.2%且收最高（0/1）",
    },
    {
        "name": "TDX_NEAR_LIMIT_UP",
        "expression": "$high/Ref($close,1)-1",
        "description": "当日最高相对昨收涨幅，接近0.1可视作触板强度",
    },
    {
        "name": "TDX_RETAIL_COST_PROXY",
        "expression": "Mean(($high+$low+$close)/3,40)",
        "description": "散户成本近似：40日典型价均线（替代COST簇，无筹码分布时的稳健代理）",
    },
    {
        "name": "TDX_PRICE_VS_RETAIL",
        "expression": "$close/(Mean(($high+$low+$close)/3,40)+1e-12)-1",
        "description": "现价相对散户成本代理的溢价率",
    },
    # —— 公式2：买卖线 ——
    {
        "name": "TDX_BUY_LINE",
        "expression": _BUY_LINE,
        "description": "买线：EMA(C,2)",
    },
    {
        "name": "TDX_SELL_LINE",
        "expression": _SELL_LINE,
        "description": "卖线：EMA(SLOPE(C,21)*21+C,42)",
    },
    {
        "name": "TDX_BS_SPREAD",
        "expression": f"({_BUY_LINE})-({_SELL_LINE})",
        "description": "买卖线价差；>0 多头排列，<0 空头排列",
    },
    {
        "name": "TDX_BS_SPREAD_PCT",
        "expression": f"(({_BUY_LINE})-({_SELL_LINE}))/($close+1e-12)",
        "description": "买卖线价差占收盘价比，便于截面比较",
    },
    {
        "name": "TDX_BS_BULL",
        "expression": f"({_BUY_LINE})>=({_SELL_LINE})",
        "description": "买线>=卖线 多头状态（0/1）",
    },
    {
        "name": "TDX_BS_CROSS_UP",
        "expression": f"Cross({_BUY_LINE},{_SELL_LINE})",
        "description": "买线金叉卖线（B点，0/1）",
    },
    {
        "name": "TDX_BS_CROSS_DN",
        "expression": f"Cross({_SELL_LINE},{_BUY_LINE})",
        "description": "卖线死叉买线（S点，0/1）",
    },
    {
        "name": "TDX_BS_CROSS_EVENT",
        "expression": f"Cross({_BUY_LINE},{_SELL_LINE})-Cross({_SELL_LINE},{_BUY_LINE})",
        "description": "交叉事件：+1金叉 / -1死叉 / 0无交叉",
    },
]
