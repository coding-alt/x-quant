/** 因子展示：分组 / 中文名 / 方向（对齐 QuantDesk 因子库视觉） */

export type FactorLike = {
  name: string;
  expression: string;
  source: string;
  category?: string;
  description?: string;
};

const CN: Record<string, string> = {
  KMID: "实体涨幅",
  KLEN: "实体长度",
  KMID2: "实体占比",
  KUP: "上影强度",
  KUP2: "上影占比",
  KLOW: "下影强度",
  KLOW2: "下影占比",
  KSFT: "收盘偏置",
  KSFT2: "收盘偏置2",
  OPEN0: "开盘相对价",
  HIGH0: "最高相对价",
  LOW0: "最低相对价",
  VWAP0: "均价相对价",
  TDX_ER30: "效率系数ER30",
  TDX_CQ2: "自适应CQ2",
  TDX_MXIONG: "自适应牛熊线",
  TDX_MXIONG_MOM: "牛熊线斜率",
  TDX_BULL_GAP: "牛熊偏离",
  TDX_BULL_ZONE: "牛区信号",
  TDX_BEAR_ZONE: "熊区信号",
  TDX_MAIN_FORCE: "主力入场",
  TDX_MAIN_FORCE_STRONG: "主力强势入场",
  TDX_NEAR_LIMIT_UP: "触板强度",
  TDX_RETAIL_COST_PROXY: "散户成本代理",
  TDX_PRICE_VS_RETAIL: "相对散户溢价",
  TDX_BUY_LINE: "买线",
  TDX_SELL_LINE: "卖线",
  TDX_BS_SPREAD: "买卖线价差",
  TDX_BS_SPREAD_PCT: "买卖线价差比",
  TDX_BS_BULL: "买卖线多头",
  TDX_BS_CROSS_UP: "买线金叉",
  TDX_BS_CROSS_DN: "卖线死叉",
  TDX_BS_CROSS_EVENT: "交叉事件",
};

/** 静态因子语义说明（对齐 QuantDesk 可读文案风格） */
const DESC: Record<string, string> = {
  KMID: "当日实体相对开盘价的涨跌幅，刻画 K 线实体强弱。",
  KLEN: "当日振幅相对开盘价，刻画波动区间大小。",
  KMID2: "实体占当日高低区间的比例。",
  KUP: "上影线相对开盘价，过长常代表上方抛压。",
  KUP2: "上影占当日高低区间的比例。",
  KLOW: "下影线相对开盘价，过长常代表下方支撑。",
  KLOW2: "下影占当日高低区间的比例。",
  KSFT: "收盘相对高低中枢的偏置（相对开盘归一）。",
  KSFT2: "收盘在当日区间中的相对位置。",
  OPEN0: "开盘价相对收盘价。",
  HIGH0: "最高价相对收盘价。",
  LOW0: "最低价相对收盘价。",
  VWAP0: "均价相对收盘价。",
};

function familyLabel(prefix: string, n: string): string | null {
  const m = n.match(new RegExp(`^${prefix}(\\d+)$`));
  if (!m) return null;
  const map: Record<string, string> = {
    ROC: "日收益率",
    MA: "日均线相对",
    STD: "日波动",
    BETA: "日斜率",
    RSQR: "日拟合R²",
    RESI: "日残差",
    MAX: "日最高相对",
    MIN: "日最低相对",
    QTLU: "日高分位",
    QTLD: "日低分位",
    RANK: "日价格分位",
    RSV: "日RSV",
    IMAX: "日最高距今",
    IMIN: "日最低距今",
    IMXD: "日高低时间差",
    CORR: "日价量相关",
    CORD: "日价量变动相关",
    CNTP: "日上涨占比",
    CNTN: "日下跌占比",
    CNTD: "日涨跌差",
    SUMP: "日涨幅占比",
    SUMN: "日跌幅占比",
    SUMD: "日涨跌比差",
    VMA: "日量均相对",
    VSTD: "日量波动",
    WVMA: "日量价波动",
    VSUMP: "日放量占比",
    VSUMN: "日缩量占比",
    VSUMD: "日量能差",
  };
  return map[prefix] ? `${m[1]}${map[prefix]}` : null;
}

export function factorDisplayName(f: FactorLike): string {
  if (CN[f.name]) return CN[f.name];
  const bare = f.name.replace(/^A360_/, "");
  if (CN[bare]) return CN[bare];
  for (const p of [
    "ROC",
    "MA",
    "STD",
    "BETA",
    "RSQR",
    "RESI",
    "MAX",
    "MIN",
    "QTLU",
    "QTLD",
    "RANK",
    "RSV",
    "IMAX",
    "IMIN",
    "IMXD",
    "CORR",
    "CORD",
    "CNTP",
    "CNTN",
    "CNTD",
    "SUMP",
    "SUMN",
    "SUMD",
    "VMA",
    "VSTD",
    "WVMA",
    "VSUMP",
    "VSUMN",
    "VSUMD",
  ]) {
    const lab = familyLabel(p, bare);
    if (lab) return lab;
  }
  if (bare.startsWith("CLOSE")) return `收盘窗${bare.slice(5)}`;
  if (bare.startsWith("OPEN")) return `开盘窗${bare.slice(4)}`;
  if (bare.startsWith("HIGH")) return `最高窗${bare.slice(4)}`;
  if (bare.startsWith("LOW")) return `最低窗${bare.slice(3)}`;
  if (bare.startsWith("VWAP")) return `均价窗${bare.slice(4)}`;
  if (bare.startsWith("VOLUME")) return `成交量窗${bare.slice(6)}`;
  if (f.description) {
    const head = f.description.split(/[：:，,。]/)[0];
    if (head && head.length <= 12) return head;
  }
  return f.name;
}

export function factorGroup(f: FactorLike): string {
  if (f.source === "custom") {
    if (f.category === "tdx" || f.name.startsWith("TDX_")) return "通达信衍生";
    return "自定义表达式";
  }
  const n = f.name.replace(/^A360_/, "");
  if (/^(KMID|KLEN|KUP|KLOW|KSFT|OPEN0|HIGH0|LOW0|VWAP0)/.test(n)) return "价格形态";
  if (/^(ROC|MA(?!X)|BETA|RSQR|RESI)\d/.test(n)) return "动量趋势";
  if (/^(STD|MAX|MIN|QTLU|QTLD|RANK|RSV)\d/.test(n)) return "波动位置";
  if (/^(IMAX|IMIN|IMXD)\d/.test(n)) return "时间结构";
  if (/^(CORR|CORD|CNTP|CNTN|CNTD|SUMP|SUMN|SUMD)\d/.test(n)) return "量价统计";
  if (/^(VMA|VSTD|WVMA|VSUMP|VSUMN|VSUMD|VOLUME)/.test(n)) return "成交量";
  if (/^(CLOSE|OPEN|HIGH|LOW|VWAP)/.test(n)) return "Alpha360 价量窗";
  return "其他";
}

export function factorDirection(f: FactorLike): "up" | "down" | "neu" {
  const n = f.name.toUpperCase();
  if (/BEAR|CROSS_DN|STD|VSTD|KUP|SUMN|VSUMN|QTLD/.test(n)) return "down";
  if (/BULL|CROSS_UP|MAIN_FORCE|ROC|BUY|SUMP|KMID|KLOW|RANK|RSV|CNTP|VSUMP|MA\d/.test(n)) return "up";
  if (/ZONE|SPREAD|GAP|MOM|ER30|CQ2|MXIONG|SELL_LINE|BUY_LINE/.test(n)) return "up";
  return "neu";
}

export function factorDescription(f: FactorLike): string {
  const raw = (f.description || "").trim();
  // 自定义因子：优先用库里的真实说明
  if (f.source === "custom") {
    if (raw && !/^Imported from /i.test(raw)) return raw;
    if (f.name.startsWith("TDX_") || f.category === "tdx") return "通达信风格衍生因子";
    return "自定义因子表达式";
  }
  // qlib：忽略 "Imported from …"，按因子语义生成可读说明
  if (raw && !/^Imported from /i.test(raw) && !/^Qlib /i.test(raw)) return raw;

  const bare = f.name.replace(/^A360_/, "");
  if (DESC[bare]) return DESC[bare];

  const win = (prefix: string) => {
    const m = bare.match(new RegExp(`^${prefix}(\\d+)$`));
    return m ? Number(m[1]) : null;
  };
  const templates: [string, (d: number) => string][] = [
    ["ROC", (d) => `近 ${d} 日收盘相对现价比值（Alpha158 动量，数值越小动量越强）。`],
    ["MA", (d) => `收盘价相对 ${d} 日均线比值；偏离均线的程度。`],
    ["STD", (d) => `近 ${d} 日收盘波动（标准差/现价），波动越大风险越高。`],
    ["BETA", (d) => `近 ${d} 日收盘线性回归斜率相对现价，刻画趋势强度。`],
    ["RSQR", (d) => `近 ${d} 日收盘线性拟合 R²，趋势越顺滑数值越高。`],
    ["RESI", (d) => `近 ${d} 日收盘相对线性趋势的残差/现价。`],
    ["MAX", (d) => `近 ${d} 日最高价相对现价，衡量距区间高点距离。`],
    ["MIN", (d) => `近 ${d} 日最低价相对现价，衡量距区间低点距离。`],
    ["QTLU", (d) => `近 ${d} 日收盘 80% 分位相对现价，刻画上沿位置。`],
    ["QTLD", (d) => `近 ${d} 日收盘 20% 分位相对现价，刻画下沿位置。`],
    ["RANK", (d) => `现价在近 ${d} 日收盘中的分位排名，越高越靠近区间高点。`],
    ["RSV", (d) => `近 ${d} 日未成熟随机值 RSV，KDJ 核心输入，取值约 [0,1]。`],
    ["IMAX", (d) => `近 ${d} 日最高价出现位置归一化，越小表示高点越近。`],
    ["IMIN", (d) => `近 ${d} 日最低价出现位置归一化，越小表示低点越近。`],
    ["IMXD", (d) => `近 ${d} 日最高与最低出现时点差，刻画高低点先后关系。`],
    ["CORR", (d) => `近 ${d} 日价量相关系数，量价齐升为正。`],
    ["CORD", (d) => `近 ${d} 日收益与成交量变动的相关系数。`],
    ["CNTP", (d) => `近 ${d} 日上涨日占比。`],
    ["CNTN", (d) => `近 ${d} 日下跌日占比。`],
    ["CNTD", (d) => `近 ${d} 日上涨占比减下跌占比。`],
    ["SUMP", (d) => `近 ${d} 日上涨幅度占绝对波动的比例。`],
    ["SUMN", (d) => `近 ${d} 日下跌幅度占绝对波动的比例。`],
    ["SUMD", (d) => `近 ${d} 日涨跌幅度差相对绝对波动。`],
    ["VMA", (d) => `成交量相对 ${d} 日均量比值。`],
    ["VSTD", (d) => `近 ${d} 日成交量波动相对现量。`],
    ["WVMA", (d) => `近 ${d} 日量价加权波动强度。`],
    ["VSUMP", (d) => `近 ${d} 日放量涨幅占量能绝对变动比例。`],
    ["VSUMN", (d) => `近 ${d} 日缩量跌幅占量能绝对变动比例。`],
    ["VSUMD", (d) => `近 ${d} 日量能涨跌差相对绝对变动。`],
  ];
  for (const [p, fn] of templates) {
    // MA 避免匹配 MAX
    if (p === "MA" && /^MAX/.test(bare)) continue;
    const d = win(p);
    if (d != null) return fn(d);
  }

  const a360 = bare.match(/^(CLOSE|OPEN|HIGH|LOW|VWAP|VOLUME)(\d+)$/);
  if (a360) {
    const label: Record<string, string> = {
      CLOSE: "收盘价",
      OPEN: "开盘价",
      HIGH: "最高价",
      LOW: "最低价",
      VWAP: "均价",
      VOLUME: "成交量",
    };
    const k = a360[1];
    const d = a360[2];
    if (d === "0") return `当日${label[k]}相对收盘价（Alpha360 窗口 0）。`;
    return `${d} 日前${label[k]}相对现价收盘（Alpha360 滞后窗）。`;
  }

  return `${factorDisplayName(f)}：${f.expression}`;
}

export function directionLabel(d: "up" | "down" | "neu") {
  return d === "up" ? "看多" : d === "down" ? "看空" : "中性";
}

const GROUP_ORDER = [
  "价格形态",
  "动量趋势",
  "波动位置",
  "时间结构",
  "量价统计",
  "成交量",
  "Alpha360 价量窗",
  "通达信衍生",
  "自定义表达式",
  "其他",
];

export function groupFactors<T extends FactorLike>(list: T[]): { group: string; items: T[] }[] {
  const map = new Map<string, T[]>();
  for (const f of list) {
    const g = factorGroup(f);
    if (!map.has(g)) map.set(g, []);
    map.get(g)!.push(f);
  }
  return GROUP_ORDER.filter((g) => map.has(g)).map((g) => ({
    group: g,
    items: map.get(g)!,
  }));
}
