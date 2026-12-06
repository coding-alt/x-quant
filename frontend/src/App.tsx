import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
  Legend,
} from "recharts";
import { App as AntApp, DatePicker, Drawer, Select, Spin } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { api, type BacktestListItem, type BacktestRun, type BacktestTrade, type ComputeJob, type DataStats, type Factor, type Metrics, type OverviewData, type Strategy, type SyncJob } from "./api";
import { useThemeMode } from "./theme";
import { Icon, type IconName } from "./components/Icon";
import { LogoMark } from "./components/Logo";
import { QuoteKlineChart } from "./QuoteKlineChart";
import {
  directionLabel,
  factorDescription,
  factorDirection,
  factorDisplayName,
  groupFactors,
} from "./factorMeta";

type Page = "overview" | "screen" | "backtest" | "strategies" | "factors" | "data";

const DEFAULT_BENCHMARK = "000300.SH";
const HIST_PAGE_SIZE = 8;
const STOCK_PAGE_SIZE = 50;

const UNIVERSE_BOARDS: { key: string; label: string }[] = [
  { key: "main", label: "主板" },
  { key: "chinext", label: "创业板" },
  { key: "star", label: "科创板" },
  { key: "bse", label: "北交所" },
];
const DEFAULT_BT_BOARDS = ["main", "chinext", "star"];

type QuoteBar = {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  source?: string;
};

type QuoteTarget = { symbol: string; name: string; market?: string; kind?: string };
type QuoteRangeKey = "1y" | "2y" | "5y" | "all";

const QUOTE_RANGES: { key: QuoteRangeKey; label: string }[] = [
  { key: "1y", label: "近1年" },
  { key: "2y", label: "近2年" },
  { key: "5y", label: "近5年" },
  { key: "all", label: "全部" },
];

const NAV: { key: Page; label: string; icon: IconName }[] = [
  { key: "overview", label: "概览", icon: "layout" },
  { key: "screen", label: "策略选股", icon: "target" },
  { key: "backtest", label: "回测分析", icon: "chart-line" },
  { key: "strategies", label: "策略工坊", icon: "sliders" },
  { key: "factors", label: "因子管理", icon: "sigma" },
  { key: "data", label: "数据管理", icon: "database" },
];

const PAGE_META: Record<Page, { title: string; sub: string }> = {
  overview: { title: "概览", sub: "平台运行状态与最新策略信号" },
  screen: { title: "策略选股", sub: "基于策略因子截面打分输出候选" },
  backtest: { title: "回测分析", sub: "TopK 日频回测 · 次日开盘口径简化" },
  strategies: { title: "策略工坊", sub: "创建与管理多因子 TopK 策略" },
  factors: { title: "因子管理", sub: "统一因子库与选股因子配置" },
  data: { title: "数据管理", sub: "通达信优先 · akshare 兜底 · 全 A + 主要指数" },
};

function pct(v?: number) {
  if (v == null || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

function num(v?: number, digits = 3) {
  if (v == null || Number.isNaN(v)) return "—";
  return v.toFixed(digits);
}

function fmtInt(v?: number) {
  if (v == null) return "0";
  return v.toLocaleString("zh-CN");
}

function cssVar(name: string, fallback: string) {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export default function App() {
  const { message, modal } = AntApp.useApp();
  const { mode, toggle } = useThemeMode();
  const [page, setPage] = useState<Page>("overview");
  const [stats, setStats] = useState<DataStats | null>(null);
  const [instruments, setInstruments] = useState<{ symbol: string; name: string; market?: string; kind?: string }[]>([]);
  const [instrumentQ, setInstrumentQ] = useState("");
  const [instrumentTotal, setInstrumentTotal] = useState(0);
  const [stockPage, setStockPage] = useState(1);
  const [indices, setIndices] = useState<{ symbol: string; name: string; market?: string }[]>([]);
  const [indexTotal, setIndexTotal] = useState(0);
  const [benchmarkSymbol, setBenchmarkSymbol] = useState(DEFAULT_BENCHMARK);
  const [indexCloses, setIndexCloses] = useState<Record<string, number>>({});
  const [histPage, setHistPage] = useState(1);
  const [quoteOpen, setQuoteOpen] = useState(false);
  const [quoteTarget, setQuoteTarget] = useState<QuoteTarget | null>(null);
  const [quoteBars, setQuoteBars] = useState<QuoteBar[]>([]);
  const [quoteLoading, setQuoteLoading] = useState(false);
  const [quoteRange, setQuoteRange] = useState<QuoteRangeKey>("2y");
  const [quoteError, setQuoteError] = useState("");
  const [factorCatalog, setFactorCatalog] = useState<Factor[]>([]);
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [loading, setLoading] = useState(false);
  const [equity, setEquity] = useState<{ date: string; equity: number }[]>([]);
  const [metrics, setMetrics] = useState<Metrics>({});
  const [lastBacktest, setLastBacktest] = useState<BacktestRun | null>(null);
  const [backtestHistory, setBacktestHistory] = useState<BacktestListItem[]>([]);
  const [trades, setTrades] = useState<BacktestTrade[]>([]);
  const [btRange, setBtRange] = useState<[Dayjs, Dayjs] | null>(null);
  const [btBoards, setBtBoards] = useState<string[]>(DEFAULT_BT_BOARDS);
  const [picks, setPicks] = useState<{ symbol: string; name?: string; trade_date: string; score: number }[]>([]);
  const [factorQ, setFactorQ] = useState("");
  const [selectedStrategy, setSelectedStrategy] = useState<number | undefined>();
  const [syncJob, setSyncJob] = useState<SyncJob | null>(null);
  const [syncProgressCollapsed, setSyncProgressCollapsed] = useState(false);
  const [computeJob, setComputeJob] = useState<ComputeJob | null>(null);
  const [taskKind, setTaskKind] = useState<"backtest" | "screen" | null>(null);
  const [progressCollapsed, setProgressCollapsed] = useState(false);
  const [editingStrategyId, setEditingStrategyId] = useState<number | null>(null);
  const [strategyForm, setStrategyForm] = useState({
    name: "",
    factors: ["MA20", "ROC20"] as string[],
    topk: 5,
    rebalance_days: 5,
    description: "",
  });
  const [factorPickerQ, setFactorPickerQ] = useState("");
  const [factorPickerSource, setFactorPickerSource] = useState<string>("");
  const [factorTab, setFactorTab] = useState<"default" | "custom">("default");
  const [editingFactorId, setEditingFactorId] = useState<number | null>(null);
  const [factorForm, setFactorForm] = useState({ name: "", expression: "", description: "" });

  const meta = PAGE_META[page];
  const sourceLabel = useMemo(() => {
    const keys = Object.keys(stats?.sources || {});
    return keys.length ? keys.join("+") : "—";
  }, [stats]);

  const maxScore = useMemo(() => Math.max(...picks.map((p) => Math.abs(p.score) || 0), 1), [picks]);

  /** 回测可选起点：取实际数据下限与同步配置起点中更早者（补齐过程中也可从 2010 选） */
  const btSelectableMin = useMemo(() => {
    const syncStart = dayjs(stats?.sync_start_date || "2010-01-01");
    if (!stats?.date_min) return syncStart;
    const dataMin = dayjs(stats.date_min);
    return dataMin.isBefore(syncStart) ? dataMin : syncStart;
  }, [stats?.date_min, stats?.sync_start_date]);

  const btSelectableMax = useMemo(() => {
    return stats?.date_max ? dayjs(stats.date_max) : dayjs();
  }, [stats?.date_max]);

  const chartColors = useMemo(
    () => ({
      grid: cssVar("--chart-grid", "#eef1f5"),
      axis: cssVar("--chart-axis", "#8b95a7"),
      line: cssVar("--accent", "#0052d9"),
      bench: cssVar("--accent3", "#e39a00"),
      tipBg: cssVar("--tooltip-bg", "#ffffff"),
      tipBorder: cssVar("--border", "#e2e6ee"),
      tipText: cssVar("--text", "#1a1f2b"),
      up: cssVar("--up", "#e34d59"),
      down: cssVar("--down", "#00a870"),
    }),
    [mode],
  );

  const returnSeries = useMemo(() => {
    if (!equity.length) return [];
    const baseEq = equity[0].equity;
    let baseIdx: number | null = null;
    for (const p of equity) {
      const c = indexCloses[p.date];
      if (c != null && c > 0) {
        baseIdx = c;
        break;
      }
    }
    return equity.map((p) => {
      const strategy = baseEq > 0 ? p.equity / baseEq - 1 : 0;
      const c = indexCloses[p.date];
      const benchmark =
        baseIdx != null && c != null && baseIdx > 0 ? c / baseIdx - 1 : undefined;
      return { date: p.date, strategy, benchmark };
    });
  }, [equity, indexCloses]);

  const histTotalPages = Math.max(1, Math.ceil(backtestHistory.length / HIST_PAGE_SIZE));
  const histPageItems = useMemo(() => {
    const page = Math.min(histPage, histTotalPages);
    const start = (page - 1) * HIST_PAGE_SIZE;
    return backtestHistory.slice(start, start + HIST_PAGE_SIZE);
  }, [backtestHistory, histPage, histTotalPages]);
  const stockTotalPages = Math.max(1, Math.ceil(instrumentTotal / STOCK_PAGE_SIZE));
  const stockPageSafe = Math.min(stockPage, stockTotalPages);

  const benchmarkName = useMemo(() => {
    const hit = indices.find((x) => x.symbol === benchmarkSymbol);
    return hit?.name || benchmarkSymbol;
  }, [indices, benchmarkSymbol]);

  const openQuote = (target: QuoteTarget) => {
    setQuoteTarget(target);
    setQuoteRange("2y");
    setQuoteError("");
    setQuoteBars([]);
    setQuoteOpen(true);
  };

  useEffect(() => {
    if (!quoteOpen || !quoteTarget) return;
    let cancelled = false;
    setQuoteLoading(true);
    setQuoteError("");
    const end = dayjs().format("YYYY-MM-DD");
    let start = "2010-01-01";
    let limit = 2500;
    if (quoteRange === "1y") {
      start = dayjs().subtract(1, "year").format("YYYY-MM-DD");
      limit = 320;
    } else if (quoteRange === "2y") {
      start = dayjs().subtract(2, "year").format("YYYY-MM-DD");
      limit = 600;
    } else if (quoteRange === "5y") {
      start = dayjs().subtract(5, "year").format("YYYY-MM-DD");
      limit = 1400;
    }
    api
      .get<QuoteBar[]>(`/data/bars/${encodeURIComponent(quoteTarget.symbol)}`, {
        params: { start, end, limit },
      })
      .then(({ data }) => {
        if (cancelled) return;
        setQuoteBars(data || []);
      })
      .catch((e: any) => {
        if (cancelled) return;
        setQuoteBars([]);
        setQuoteError(e?.response?.data?.detail || "暂无行情数据");
      })
      .finally(() => {
        if (!cancelled) setQuoteLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [quoteOpen, quoteTarget, quoteRange]);

  const quoteSeries = useMemo(
    () =>
      quoteBars.map((b) => ({
        date: String(b.trade_date).slice(0, 10),
        close: b.close,
        open: b.open,
        high: b.high,
        low: b.low,
        volume: b.volume,
      })),
    [quoteBars],
  );

  const quoteStats = useMemo(() => {
    if (!quoteBars.length) return null;
    const first = quoteBars[0];
    const last = quoteBars[quoteBars.length - 1];
    const prev = quoteBars.length > 1 ? quoteBars[quoteBars.length - 2] : first;
    const chg = prev.close > 0 ? last.close / prev.close - 1 : 0;
    const rangeRet = first.close > 0 ? last.close / first.close - 1 : 0;
    const hi = Math.max(...quoteBars.map((b) => b.high));
    const lo = Math.min(...quoteBars.map((b) => b.low));
    return {
      lastClose: last.close,
      chg,
      rangeRet,
      hi,
      lo,
      bars: quoteBars.length,
      from: String(first.trade_date).slice(0, 10),
      to: String(last.trade_date).slice(0, 10),
      source: last.source || "—",
    };
  }, [quoteBars]);

  useEffect(() => {
    if (!equity.length || !benchmarkSymbol) {
      setIndexCloses({});
      return;
    }
    let cancelled = false;
    const start = equity[0].date;
    const end = equity[equity.length - 1].date;
    api
      .get<{ trade_date: string; close: number }[]>(`/data/bars/${encodeURIComponent(benchmarkSymbol)}`, {
        params: { start, end, limit: 2000 },
      })
      .then(({ data }) => {
        if (cancelled) return;
        const map: Record<string, number> = {};
        for (const r of data || []) map[String(r.trade_date).slice(0, 10)] = Number(r.close);
        setIndexCloses(map);
      })
      .catch(() => {
        if (!cancelled) setIndexCloses({});
      });
    return () => {
      cancelled = true;
    };
  }, [equity, benchmarkSymbol]);

  useEffect(() => {
    setHistPage(1);
  }, [backtestHistory.length]);

  const renderReturnChart = (emptyText: string, opts?: { showBenchmark?: boolean }) => {
    if (!returnSeries.length) return <div className="empty">{emptyText}</div>;
    const tipStyle = {
      background: chartColors.tipBg,
      border: `1px solid ${chartColors.tipBorder}`,
      borderRadius: 10,
      color: chartColors.tipText,
    };
    const showBench = !!opts?.showBenchmark;
    const first = returnSeries[0]?.date;
    const last = returnSeries[returnSeries.length - 1]?.date;
    const spanDays =
      first && last ? Math.max(0, dayjs(last).diff(dayjs(first), "day")) : 0;
    const formatAxisDate = (v: string | number) => {
      const d = String(v).slice(0, 10);
      if (d.length < 10) return d;
      // 长区间用年-月；中等用年-月-日缩写；短区间用月-日
      if (spanDays > 730) return d.slice(0, 7);
      if (spanDays > 120) return `${d.slice(2, 4)}-${d.slice(5, 7)}-${d.slice(8, 10)}`;
      return d.slice(5);
    };
    return (
      <div className="equity-charts">
        <div className="chart-box">
          <ResponsiveContainer>
            <LineChart
              data={returnSeries}
              margin={{ top: showBench ? 8 : 8, right: 16, left: 4, bottom: 8 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke={chartColors.grid} />
              <XAxis
                dataKey="date"
                stroke={chartColors.axis}
                fontSize={11}
                height={36}
                minTickGap={64}
                interval="preserveStartEnd"
                tickMargin={10}
                padding={{ left: 8, right: 8 }}
                tickFormatter={formatAxisDate}
              />
              <YAxis
                domain={["auto", "auto"]}
                stroke={chartColors.axis}
                fontSize={11}
                width={56}
                tickFormatter={(v) => `${(Number(v) * 100).toFixed(0)}%`}
              />
              <Tooltip
                contentStyle={tipStyle}
                formatter={(v, name) => [
                  `${(Number(v) * 100).toFixed(2)}%`,
                  name === "benchmark" ? benchmarkName : "策略",
                ]}
                labelFormatter={(l) => String(l).slice(0, 10)}
              />
              {showBench ? (
                <Legend
                  verticalAlign="top"
                  align="right"
                  formatter={(value) => (value === "benchmark" ? benchmarkName : "策略")}
                  wrapperStyle={{ fontSize: 12, color: chartColors.axis, paddingBottom: 4 }}
                />
              ) : null}
              <Line
                type="monotone"
                dataKey="strategy"
                name="strategy"
                stroke={chartColors.line}
                dot={false}
                strokeWidth={2}
              />
              {showBench ? (
                <Line
                  type="monotone"
                  dataKey="benchmark"
                  name="benchmark"
                  stroke={chartColors.bench}
                  dot={false}
                  strokeWidth={1.6}
                  connectNulls={false}
                />
              ) : null}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    );
  };

  const resolveFactorLabel = (name: string) => {
    const f = factorCatalog.find((x) => x.name === name);
    return f ? factorDisplayName(f) : name;
  };

  const renderFactorTags = (names: string[], opts?: { showCode?: boolean; compact?: boolean }) => {
    if (!names.length) return <span className="muted2">—</span>;
    const showCode = opts?.showCode !== false;
    return (
      <div className={`factor-tags${opts?.compact ? " compact" : ""}`}>
        {names.map((name) => {
          const cn = resolveFactorLabel(name);
          return (
            <span className="ftag" key={name} title={name}>
              <span className="ftag-cn">{cn}</span>
              {showCode && cn !== name ? <span className="ftag-code">{name}</span> : null}
            </span>
          );
        })}
      </div>
    );
  };

  const factorSelectOptions = useMemo(() => {
    const q = factorPickerQ.trim().toLowerCase();
    const filtered = factorCatalog
      .filter(
        (f) =>
          (!factorPickerSource || f.source === factorPickerSource) &&
          (!q ||
            f.name.toLowerCase().includes(q) ||
            f.expression.toLowerCase().includes(q) ||
            factorDisplayName(f).toLowerCase().includes(q)),
      )
      .slice(0, 400)
      .map((f) => ({
        value: f.name,
        label: factorDisplayName(f),
        code: f.name,
      }));
    const have = new Set(filtered.map((o) => o.value));
    const extras = strategyForm.factors
      .filter((name) => !have.has(name))
      .map((name) => {
        const f = factorCatalog.find((x) => x.name === name);
        return {
          value: name,
          label: f ? factorDisplayName(f) : name,
          code: name,
        };
      });
    return [...extras, ...filtered];
  }, [factorCatalog, factorPickerQ, factorPickerSource, strategyForm.factors]);

  const factorLibStats = useMemo(() => {
    return {
      qlib: factorCatalog.filter((f) => f.source.startsWith("qlib_")).length,
      custom: factorCatalog.filter((f) => f.source === "custom").length,
    };
  }, [factorCatalog]);

  const factorListView = useMemo(() => {
    const base =
      factorTab === "custom"
        ? factorCatalog.filter((f) => f.source === "custom")
        : factorCatalog.filter((f) => f.source.startsWith("qlib_"));
    const q = factorQ.trim().toLowerCase();
    const filtered = !q
      ? base
      : base.filter(
          (f) =>
            f.name.toLowerCase().includes(q) ||
            f.expression.toLowerCase().includes(q) ||
            (f.description || "").toLowerCase().includes(q) ||
            factorDisplayName(f).toLowerCase().includes(q),
        );
    // 无搜索时限制默认库展示量，避免 500+ 卡顿；自定义全量
    const capped =
      factorTab === "default" && !q ? filtered.slice(0, 120) : filtered.slice(0, 300);
    return {
      total: filtered.length,
      truncated: filtered.length > capped.length,
      groups: groupFactors(capped),
    };
  }, [factorCatalog, factorTab, factorQ]);

  const applyBacktestResult = (bt: BacktestRun) => {
    setLastBacktest(bt);
    setMetrics(bt.metrics || {});
    setEquity(bt.equity || []);
    setTrades(bt.trades || []);
    if (bt.strategy_id) setSelectedStrategy(bt.strategy_id);
    const p = bt.params || {};
    if (p.start && p.end) {
      setBtRange([dayjs(p.start), dayjs(p.end)]);
    }
  };

  const loadBacktestHistory = async () => {
    const { data } = await api.get<BacktestListItem[]>("/backtest", { params: { limit: 100 } });
    setBacktestHistory(data || []);
  };

  const viewBacktest = async (id: number, opts?: { silent?: boolean }) => {
    try {
      const { data } = await api.get<BacktestRun>(`/backtest/${id}`);
      applyBacktestResult(data);
      if (!opts?.silent) message.success(`已加载回测 #${id}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const deleteBacktest = (id: number) => {
    modal.confirm({
      title: "删除回测记录",
      content: (
        <div className="confirm-body">
          <p>
            确认删除回测 <span className="mono">#{id}</span>？
          </p>
          <p className="muted2">删除后不可恢复，走势与交易明细将一并移除。</p>
        </div>
      ),
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      centered: true,
      className: "xq-confirm",
      onOk: async () => {
        try {
          await api.delete(`/backtest/${id}`);
          message.success(`已删除 #${id}`);
          const nextList = backtestHistory.filter((h) => h.id !== id);
          setBacktestHistory(nextList);
          if (lastBacktest?.id === id) {
            if (nextList.length) {
              await viewBacktest(nextList[0].id, { silent: true });
            } else {
              setLastBacktest(null);
              setEquity([]);
              setMetrics({});
              setTrades([]);
            }
          }
        } catch (e: any) {
          message.error(e?.response?.data?.detail || String(e));
          throw e;
        }
      },
    });
  };

  const loadStockInstruments = async (page = stockPage, q = instrumentQ) => {
    const { data } = await api.get<{
      total: number;
      items: { symbol: string; name: string; market?: string; kind?: string }[];
    }>("/data/instruments", {
      params: {
        limit: STOCK_PAGE_SIZE,
        offset: (Math.max(1, page) - 1) * STOCK_PAGE_SIZE,
        q: q.trim() || undefined,
        kind: "stock",
      },
    });
    setInstruments(data.items || []);
    setInstrumentTotal(data.total || 0);
  };

  const searchStocks = async () => {
    setStockPage(1);
    await loadStockInstruments(1, instrumentQ);
  };

  const goStockPage = async (page: number) => {
    const next = Math.max(1, page);
    setStockPage(next);
    await loadStockInstruments(next, instrumentQ);
  };

  const refresh = async () => {
    const [ov, st, , idx, catalog, hist] = await Promise.all([
      api.get<OverviewData>("/overview"),
      api.get<Strategy[]>("/strategies"),
      loadStockInstruments(stockPage, instrumentQ),
      api.get<{ total: number; items: { symbol: string; name: string; market?: string }[] }>("/data/instruments", {
        params: { limit: 50, kind: "index" },
      }),
      api.get<Factor[]>("/factors", { params: { limit: 2000 } }),
      api.get<BacktestListItem[]>("/backtest", { params: { limit: 100 } }).catch(() => ({ data: [] as BacktestListItem[] })),
    ]);
    const overview = ov.data;
    setStats(overview.stats);
    setFactorCatalog(catalog.data || []);
    setStrategies(st.data);
    setIndices(idx.data.items || []);
    setIndexTotal(idx.data.total || 0);
    setBacktestHistory(hist.data || []);

    // 回测区间默认：数据末日往前 2 年（夹在可用区间内）
    if (overview.stats?.date_min && overview.stats?.date_max) {
      setBtRange((prev) => {
        if (prev) return prev;
        const min = dayjs(overview.stats.date_min);
        const max = dayjs(overview.stats.date_max);
        const start = max.subtract(2, "year").isAfter(min) ? max.subtract(2, "year") : min;
        return [start, max];
      });
    }

    const bt = overview.backtest;
    if (bt && bt.status === "done") {
      // overview 可能不含 trades，再拉详情
      try {
        const { data: full } = await api.get<BacktestRun>(`/backtest/${bt.id}`);
        applyBacktestResult(full);
      } catch {
        applyBacktestResult(bt);
      }
    } else if (!selectedStrategy && st.data.length) {
      setSelectedStrategy(st.data[0].id);
    }
    if (overview.picks?.length) {
      setPicks(overview.picks);
    }
  };

  useEffect(() => {
    refresh().catch((e) => message.error(String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 行情区间会随长历史补齐变化；页面停留时定期刷新，避免一直显示旧的 2022 起点
  useEffect(() => {
    let cancelled = false;
    const pullStats = async () => {
      try {
        const { data } = await api.get<DataStats>("/data/stats");
        if (!cancelled) setStats(data);
      } catch {
        /* ignore */
      }
    };
    pullStats();
    const ms = syncJob?.status === "running" ? 8000 : 45000;
    const timer = window.setInterval(pullStats, ms);
    const onFocus = () => pullStats();
    window.addEventListener("focus", onFocus);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [syncJob?.status]);

  // 刷新后若仍有同步任务在跑，接上进度
  useEffect(() => {
    api
      .get<SyncJob[]>("/data/jobs", { params: { limit: 1 } })
      .then(({ data }) => {
        const j = data?.[0];
        if (j?.status === "running" && j.id) {
          setSyncJob(j);
          setLoading(true);
          pollSyncJob(j.id);
        }
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pollSyncJob = async (jobId: number) => {
    const tick = async () => {
      const { data } = await api.get<SyncJob>(`/data/jobs/${jobId}`);
      setSyncJob(data);
      if (data.status === "running") {
        // 同步进度约 1s 刷新，前端体感更连续
        setTimeout(tick, 1000);
        return;
      }
      setLoading(false);
      const d = data.detail || {};
      if (data.status === "done") message.success(`同步完成：${d.ok || 0}/${d.total || 0} · ${fmtInt(d.rows)} 条`);
      else if (data.status === "partial") message.warning(`部分完成：成功 ${d.ok || 0}，失败 ${d.fail || 0}`);
      else message.error(d.error || "同步失败");
      await refresh();
    };
    await tick();
  };

  const syncBusy = syncJob?.status === "running";

  const syncData = async () => {
    if (syncBusy) return;
    setLoading(true);
    setSyncProgressCollapsed(false);
    // 立即反馈，避免等接口时按钮像「没点上」
    setSyncJob({
      id: 0,
      status: "running",
      detail: {
        total: 0,
        done: 0,
        ok: 0,
        fail: 0,
        rows: 0,
        percent: 0,
        message: "正在启动同步…",
        logs: ["正在请求服务器…"],
      },
    });
    try {
      const { data } = await api.post<{
        job_id: number;
        message?: string;
        total?: number;
        stocks?: number;
        indices?: number;
      }>("/data/sync", {});
      message.info(data.message || `已启动同步 #${data.job_id}`);
      if (data.job_id) {
        setSyncJob({
          id: data.job_id,
          status: "running",
          detail: {
            total: data.total,
            done: 0,
            ok: 0,
            fail: 0,
            rows: 0,
            percent: 0,
            message: data.message || "同步任务已启动…",
            logs: [data.message || "同步任务已启动…"],
            stocks: data.stocks,
            indices: data.indices,
          },
        });
        await pollSyncJob(data.job_id);
      } else setLoading(false);
    } catch (e: any) {
      setLoading(false);
      setSyncJob((prev) =>
        prev?.status === "running" && !prev.id
          ? { ...prev, status: "failed", detail: { ...prev.detail, error: e?.response?.data?.detail || String(e), message: "启动失败" } }
          : prev,
      );
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const syncIndices = async () => {
    if (syncBusy) return;
    setLoading(true);
    setSyncProgressCollapsed(false);
    setSyncJob({
      id: 0,
      status: "running",
      detail: {
        total: 0,
        done: 0,
        ok: 0,
        fail: 0,
        rows: 0,
        percent: 0,
        message: "正在启动指数同步…",
        logs: ["正在请求服务器…"],
      },
    });
    try {
      const { data } = await api.post<{
        job_id: number;
        message?: string;
        total?: number;
        stocks?: number;
        indices?: number;
      }>("/data/sync-indices", {});
      message.info(data.message || `已启动指数同步 #${data.job_id}`);
      if (data.job_id) {
        setSyncJob({
          id: data.job_id,
          status: "running",
          detail: {
            total: data.total,
            done: 0,
            ok: 0,
            fail: 0,
            rows: 0,
            percent: 0,
            message: data.message || "指数同步已启动…",
            logs: [data.message || "指数同步已启动…"],
            stocks: data.stocks,
            indices: data.indices,
          },
        });
        await pollSyncJob(data.job_id);
      } else setLoading(false);
    } catch (e: any) {
      setLoading(false);
      setSyncJob((prev) =>
        prev?.status === "running" && !prev.id
          ? { ...prev, status: "failed", detail: { ...prev.detail, error: e?.response?.data?.detail || String(e), message: "启动失败" } }
          : prev,
      );
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const seedFactors = async () => {
    setLoading(true);
    try {
      const { data } = await api.post("/factors/seed");
      message.success(`因子库 Alpha158=${data.alpha158} Alpha360=${data.alpha360}`);
      await refresh();
    } catch (e: any) {
      message.error(String(e));
    } finally {
      setLoading(false);
    }
  };

  const resetFactorForm = () => {
    setEditingFactorId(null);
    setFactorForm({ name: "", expression: "", description: "" });
  };

  const startEditFactor = (f: Factor) => {
    if (f.source !== "custom") {
      message.warning("内置因子不可修改");
      return;
    }
    setFactorTab("custom");
    setEditingFactorId(f.id);
    setFactorForm({
      name: f.name,
      expression: f.expression,
      description: f.description || "",
    });
    // 滚到编辑表单
    requestAnimationFrame(() => {
      document.getElementById("factor-editor")?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  };

  const saveFactor = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const payload = {
      name: factorForm.name.trim(),
      expression: factorForm.expression.trim(),
      description: factorForm.description.trim(),
    };
    if (!payload.name || !payload.expression) {
      return message.warning("请填写名称和表达式");
    }
    try {
      if (editingFactorId) {
        const old = factorCatalog.find((x) => x.id === editingFactorId);
        await api.put(`/factors/${editingFactorId}`, payload);
        message.success("自定义因子已更新");
        if (old && old.name !== payload.name) {
          setStrategyForm((prev) => ({
            ...prev,
            factors: prev.factors.map((n) => (n === old.name ? payload.name : n)),
          }));
        }
      } else {
        await api.post("/factors", payload);
        message.success("自定义因子已创建");
      }
      resetFactorForm();
      await refresh();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || String(err));
    }
  };

  const deleteFactor = async (f: Factor) => {
    if (f.source !== "custom") {
      message.warning("内置因子不可删除");
      return;
    }
    modal.confirm({
      title: "删除自定义因子",
      content: (
        <div className="confirm-body">
          <p>
            确认删除因子 <span className="mono">{f.name}</span>？
          </p>
          <p className="muted2">删除后不可恢复；已引用该因子的策略需手动调整。</p>
        </div>
      ),
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      centered: true,
      className: "xq-confirm",
      onOk: async () => {
        try {
          await api.delete(`/factors/${f.id}`);
          message.success(`已删除 ${f.name}`);
          setFactorCatalog((prev) => prev.filter((x) => x.id !== f.id));
          setStrategyForm((prev) => ({
            ...prev,
            factors: prev.factors.filter((n) => n !== f.name),
          }));
          if (editingFactorId === f.id) resetFactorForm();
          await refresh();
        } catch (err: any) {
          message.error(String(err?.response?.data?.detail || err));
          throw err;
        }
      },
    });
  };

  const resetStrategyForm = () => {
    setEditingStrategyId(null);
    setStrategyForm({
      name: "",
      factors: ["MA20", "ROC20"],
      topk: 5,
      rebalance_days: 5,
      description: "",
    });
  };

  const startEditStrategy = (s: Strategy) => {
    setEditingStrategyId(s.id);
    setStrategyForm({
      name: s.name,
      factors: [...(s.config?.factors || [])],
      topk: s.config?.topk ?? 5,
      rebalance_days: s.config?.rebalance_days ?? 5,
      description: s.description || "",
    });
  };

  const saveStrategy = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const payload = {
      name: strategyForm.name.trim(),
      description: strategyForm.description,
      factors: strategyForm.factors,
      topk: Number(strategyForm.topk || 5),
      rebalance_days: Number(strategyForm.rebalance_days || 5),
    };
    if (!payload.name || !payload.factors.length) {
      return message.warning("请填写名称并至少选择一个因子");
    }
    try {
      if (editingStrategyId) {
        await api.put(`/strategies/${editingStrategyId}`, payload);
        message.success("策略已更新");
      } else {
        await api.post("/strategies", payload);
        message.success("策略已创建");
      }
      resetStrategyForm();
      await refresh();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || String(err));
    }
  };

  const removeStrategy = (id: number) => {
    modal.confirm({
      title: "删除策略",
      content: (
        <div className="confirm-body">
          <p>
            确认删除策略 <span className="mono">#{id}</span>？
          </p>
          <p className="muted2">删除后不可恢复；历史回测记录仍会保留。</p>
        </div>
      ),
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      centered: true,
      className: "xq-confirm",
      onOk: async () => {
        try {
          await api.delete(`/strategies/${id}`);
          message.success("已删除");
          if (editingStrategyId === id) resetStrategyForm();
          if (selectedStrategy === id) setSelectedStrategy(undefined);
          await refresh();
        } catch (err: any) {
          message.error(err?.response?.data?.detail || String(err));
          throw err;
        }
      },
    });
  };

  const pollComputeJob = async (jobId: number, kind: "backtest" | "screen") => {
    setTaskKind(kind);
    const tick = async () => {
      const { data } = await api.get<ComputeJob>(`/jobs/${jobId}`);
      setComputeJob(data);
      if (data.status === "running") {
        setTimeout(tick, 800);
        return;
      }
      setLoading(false);
      if (data.status === "done") {
        if (kind === "backtest") {
          const runId = data.result?.run_id;
          if (runId) {
            try {
              const { data: full } = await api.get<BacktestRun>(`/backtest/${runId}`);
              applyBacktestResult(full);
            } catch {
              setMetrics(data.result?.metrics || {});
              setEquity(data.result?.equity || []);
              setTrades((data.result?.trades as BacktestTrade[]) || []);
            }
          } else {
            setMetrics(data.result?.metrics || {});
            setEquity(data.result?.equity || []);
            setTrades((data.result?.trades as BacktestTrade[]) || []);
            api.get<BacktestRun | null>("/backtest/latest").then(({ data: bt }) => {
              if (bt) applyBacktestResult(bt);
            });
          }
          await loadBacktestHistory();
          message.success("回测完成");
        } else {
          setPicks(data.result?.picks || []);
          message.success(`选出 ${data.result?.picks?.length || 0} 只`);
        }
      } else {
        message.error(data.error || data.progress?.message || "任务失败");
      }
      // 结束后收起并清空进度面板，刷新后也不会残留
      setComputeJob(null);
      setTaskKind(null);
    };
    await tick();
  };

  const runBacktest = async () => {
    if (!selectedStrategy) return message.warning("请选择策略");
    if (!btRange?.[0] || !btRange?.[1]) return message.warning("请选择回测起止日期");
    if (btRange[0].isAfter(btRange[1])) return message.warning("开始日期不能晚于结束日期");
    if (!btBoards.length) return message.warning("请至少选择一个股票池板块");
    setLoading(true);
    setComputeJob(null);
    setProgressCollapsed(false);
    try {
      const { data } = await api.post("/backtest/run", {
        strategy_id: selectedStrategy,
        start: btRange[0].format("YYYY-MM-DD"),
        end: btRange[1].format("YYYY-MM-DD"),
        boards: btBoards,
      });
      message.info(data.message || `回测任务 #${data.job_id} 已启动`);
      if (data.job_id) await pollComputeJob(data.job_id, "backtest");
      else setLoading(false);
    } catch (e: any) {
      setLoading(false);
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const runScreen = async () => {
    if (!selectedStrategy) return message.warning("请选择策略");
    if (!btBoards.length) return message.warning("请至少选择一个股票池板块");
    const st = strategies.find((s) => s.id === selectedStrategy);
    const topk = Number(st?.config?.topk || 5);
    setLoading(true);
    setComputeJob(null);
    setProgressCollapsed(false);
    try {
      const { data } = await api.post("/screen", {
        strategy_id: selectedStrategy,
        // 与策略 TopK 一致，勿写死数量
        limit: topk,
        boards: btBoards,
      });
      message.info(data.message || `选股任务 #${data.job_id} 已启动`);
      if (data.job_id) await pollComputeJob(data.job_id, "screen");
      else setLoading(false);
    } catch (e: any) {
      setLoading(false);
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const ProgressBox = ({ title }: { title: string }) => {
    if (!computeJob || !taskKind) return null;
    // 仅运行中展示；完成后已清空，刷新也不会出现
    if (computeJob.status === "done" || computeJob.status === "failed") return null;
    if (taskKind === "backtest" && page !== "backtest" && page !== "overview") return null;
    if (taskKind === "screen" && page !== "screen" && page !== "overview") return null;
    const p = computeJob.progress || {};
    const percent = p.percent ?? 0;
    return (
      <div className={`progress-panel ${progressCollapsed ? "collapsed" : ""}`}>
        <button
          type="button"
          className="ph progress-toggle"
          onClick={() => setProgressCollapsed((v) => !v)}
          title={progressCollapsed ? "展开进度" : "收起进度"}
        >
          <span>
            {title} · 任务 #{computeJob.id}
            <span className="stage"> · {p.stage || computeJob.status}</span>
            {progressCollapsed ? (
              <span className="muted2"> · {percent}% · {p.message || "处理中…"}</span>
            ) : null}
          </span>
          <span className="ph-right">
            <strong>{percent}%</strong>
            <span className="collapse-hint">{progressCollapsed ? "展开" : "收起"}</span>
          </span>
        </button>
        {!progressCollapsed && (
          <>
            <div className="progress-track">
              <i style={{ width: `${percent}%` }} />
            </div>
            <div className="progress-msg">{p.message || "处理中…"}</div>
            {!!p.logs?.length && <div className="progress-logs">{p.logs.slice(-12).join("\n")}</div>}
          </>
        )}
      </div>
    );
  };

  const SyncProgressBox = () => {
    if (!syncJob) return null;
    if (page !== "data" && page !== "overview") return null;
    const d = syncJob.detail || {};
    const total = Number(d.total || 0);
    const done = Number(d.done || 0);
    const percent =
      d.percent != null
        ? Number(d.percent)
        : total > 0
          ? Math.min(100, Math.round((100 * done) / total))
          : syncJob.status === "done" || syncJob.status === "partial"
            ? 100
            : 0;
    const running = syncJob.status === "running";
    const title = running ? "数据同步进度" : "最近同步";
    return (
      <div className={`progress-panel sync-progress ${syncProgressCollapsed ? "collapsed" : ""}`}>
        <button
          type="button"
          className="ph progress-toggle"
          onClick={() => setSyncProgressCollapsed((v) => !v)}
          title={syncProgressCollapsed ? "展开进度" : "收起进度"}
        >
          <span>
            {title}
            {syncJob.id ? ` · 任务 #${syncJob.id}` : " · 启动中"}
            <span className="stage"> · {syncJob.status}</span>
            {syncProgressCollapsed ? (
              <span className="muted2">
                {" "}
                · {percent}% · {d.message || `${done}/${total || "?"}`}
              </span>
            ) : null}
          </span>
          <span className="ph-right">
            <strong>{percent}%</strong>
            <span className="collapse-hint">{syncProgressCollapsed ? "展开" : "收起"}</span>
          </span>
        </button>
        {!syncProgressCollapsed && (
          <>
            <div className="progress-track">
              <i style={{ width: `${percent}%` }} />
            </div>
            <div className="progress-msg">
              {d.message || (running ? "同步进行中…" : "—")}
              {d.last_symbol ? (
                <span className="muted2">
                  {" "}
                  · 最近 {d.last_symbol}
                  {d.last_name ? ` ${d.last_name}` : ""}
                </span>
              ) : null}
            </div>
            <div className="sync-progress-kpis">
              <span>
                进度 <b className="mono">{fmtInt(done)}</b> / {fmtInt(total) || "—"}
              </span>
              <span>
                增量 <b className="mono">{fmtInt(d.incremental)}</b>
              </span>
              <span>
                全量 <b className="mono">{fmtInt(d.full)}</b>
              </span>
              <span>
                跳过 <b className="mono">{fmtInt(d.skipped)}</b>
              </span>
              {d.no_data ? (
                <span>
                  无数据 <b className="mono">{fmtInt(d.no_data)}</b>
                </span>
              ) : null}
              <span>
                失败 <b className="mono">{fmtInt(d.fail)}</b>
              </span>
              <span>
                K线 <b className="mono">{fmtInt(d.rows)}</b>
              </span>
            </div>
            {!!d.logs?.length && <div className="progress-logs">{d.logs.slice(-14).join("\n")}</div>}
          </>
        )}
      </div>
    );
  };

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <LogoMark size={38} className="logo" />
          <div>
            <div className="t1">x-quant</div>
            <div className="t2">量化研究台</div>
          </div>
        </div>
        {NAV.map((n) => (
          <button
            key={n.key}
            type="button"
            className={`navitem ${page === n.key ? "active" : ""}`}
            onClick={() => setPage(n.key)}
            aria-current={page === n.key ? "page" : undefined}
          >
            <span className="ic">
              <Icon name={n.icon} size={18} />
            </span>
            <span>{n.label}</span>
          </button>
        ))}
      </aside>

      <div className="main">
        <header className="topbar">
          <div>
            <h1>{meta.title}</h1>
            <div className="sub">{meta.sub}</div>
          </div>
          <div className="spacer" />
          <div className="pill">
            <span className="dot" />
            {sourceLabel} · {syncJob?.status === "running" ? "同步中" : "就绪"}
          </div>
          <button
            className="icon-btn"
            type="button"
            title={mode === "dark" ? "切换浅色" : "切换深色"}
            aria-label={mode === "dark" ? "切换浅色" : "切换深色"}
            onClick={toggle}
          >
            <Icon name={mode === "dark" ? "sun" : "moon"} size={18} />
          </button>
          <button className="icon-btn" type="button" title="刷新" aria-label="刷新" onClick={() => refresh()}>
            <Icon name="refresh" size={18} />
          </button>
          <button
            className="icon-btn"
            type="button"
            title="全 A 同步"
            aria-label="全 A 同步"
            onClick={() => void syncData()}
            disabled={syncBusy || loading}
          >
            <Icon name={syncBusy ? "loader" : "download"} size={18} className={syncBusy ? "spin" : undefined} />
          </button>
        </header>

        <div className="content">
          {page === "overview" && (
            <>
              <div className="kpis">
                <div className="card kpi">
                  <div className="kpi-top">
                    <div className="k">标的数量</div>
                    <span className="kpi-ic"><Icon name="layers" size={16} /></span>
                  </div>
                  <div className="v">{fmtInt(stats?.stocks ?? stats?.instruments)}</div>
                  <div className="d">
                    股票 {fmtInt(stats?.stocks ?? stats?.instruments)}
                    {(stats?.indices ?? 0) > 0 ? ` · 指数 ${fmtInt(stats?.indices)}` : ""}
                  </div>
                </div>
                <div className="card kpi">
                  <div className="kpi-top">
                    <div className="k">行情条数</div>
                    <span className="kpi-ic"><Icon name="database" size={16} /></span>
                  </div>
                  <div className="v">{fmtInt(stats?.bars)}</div>
                  <div className="d">
                    {stats?.date_min && stats?.date_max
                      ? `${String(stats.date_min).slice(0, 10)} ~ ${String(stats.date_max).slice(0, 10)}`
                      : "日频 OHLCV"}
                  </div>
                </div>
                <div className="card kpi">
                  <div className="kpi-top">
                    <div className="k">因子库</div>
                    <span className="kpi-ic"><Icon name="sigma" size={16} /></span>
                  </div>
                  <div className="v">{fmtInt(stats?.factors ?? factorCatalog.length)}</div>
                  <div className="d">Qlib + 自定义</div>
                </div>
                <div className="card kpi">
                  <div className="kpi-top">
                    <div className="k">最近回测年化</div>
                    <span className="kpi-ic"><Icon name="trend-up" size={16} /></span>
                  </div>
                  <div className={`v ${metrics.annual_return != null ? "up" : ""}`}>{pct(metrics.annual_return)}</div>
                  <div className="d">夏普 {num(metrics.sharpe)}</div>
                </div>
                <div className="card kpi">
                  <div className="kpi-top">
                    <div className="k">数据源</div>
                    <span className="kpi-ic"><Icon name="cloud" size={16} /></span>
                  </div>
                  <div className="v" style={{ fontSize: 20 }}>
                    {sourceLabel}
                  </div>
                  <div className="d">多源自动降级</div>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <h3>
                    <span className="ac" />
                    策略涨跌幅（最近回测）
                  </h3>
                  <div className="bench-bar">
                    <span className="label">对比指数</span>
                    <select
                      className="select"
                      value={benchmarkSymbol}
                      onChange={(e) => setBenchmarkSymbol(e.target.value)}
                      disabled={!indices.length}
                    >
                      {(indices.length
                        ? indices
                        : [{ symbol: DEFAULT_BENCHMARK, name: "沪深300指数" }]
                      ).map((x) => (
                        <option key={x.symbol} value={x.symbol}>
                          {x.name}（{x.symbol}）
                        </option>
                      ))}
                    </select>
                  </div>
                  {renderReturnChart("暂无回测曲线，请到「回测分析」运行策略", { showBenchmark: true })}
                </div>

                <div className="card">
                  <h3>
                    <span className="ac" />
                    最新候选
                    {picks[0]?.trade_date ? (
                      <span className="muted2" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
                        （{picks[0].trade_date}）
                      </span>
                    ) : null}
                  </h3>
                  {picks.length ? (
                    picks.slice(0, 5).map((p, i) => (
                      <div className="rowcard" key={`${p.symbol}-${i}`}>
                        <div className="rank-badge">{i + 1}</div>
                        <div style={{ minWidth: 110 }}>
                          <div className="stock-code">{p.symbol}</div>
                          <div className="stock-name">{p.name || "—"}</div>
                        </div>
                        <div className="scorebar">
                          <i style={{ width: `${Math.min(100, (Math.abs(p.score) / maxScore) * 100)}%` }} />
                        </div>
                        <div className="score-num">{p.score.toFixed(3)}</div>
                      </div>
                    ))
                  ) : (
                    <div className="empty">暂无候选，请到「策略选股」执行</div>
                  )}
                </div>
              </div>
            </>
          )}

          {page === "data" && (
            <>
              <div className="card">
                <h3>
                  <span className="ac" />
                  全市场同步
                </h3>
                <p className="muted2" style={{ marginTop: 0 }}>
                  默认同步全部 A 股及主要指数。已有历史的标的只拉最新增量（重叠约 5
                  天做校正）；库中没有的才会全量补齐。
                </p>
                <div className="toolbar">
                  <button className="btn" disabled={syncBusy} onClick={() => void syncData()}>
                    {syncBusy ? "同步中…" : "开始全市场同步"}
                  </button>
                  <button className="btn ghost" disabled={syncBusy} onClick={() => void syncIndices()}>
                    {syncBusy ? "同步中…" : "仅同步主要指数"}
                  </button>
                  <button className="btn ghost" onClick={() => refresh()}>
                    刷新列表
                  </button>
                </div>
                <SyncProgressBox />
                <div className="toolbar">
                  <input
                    className="input"
                    placeholder="搜索代码/名称/板块（如 科创板、创业板）"
                    value={instrumentQ}
                    onChange={(e) => setInstrumentQ(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && void searchStocks()}
                  />
                  <button className="btn ghost" onClick={() => void searchStocks()}>
                    搜索
                  </button>
                  <span className="muted2">
                    本页 {instruments.length} / 命中 {fmtInt(instrumentTotal)}
                    {" · "}
                    全库股票 {fmtInt(stats?.stocks ?? instrumentTotal)} · 指数{" "}
                    {fmtInt(stats?.indices ?? indexTotal)}
                    {" · "}
                    点击行查看历史行情
                  </span>
                </div>
                <div className="table-wrap">
                  <table className="data">
                    <thead>
                      <tr>
                        <th>代码</th>
                        <th>名称</th>
                        <th>市场</th>
                        <th style={{ width: 52 }} />
                      </tr>
                    </thead>
                    <tbody>
                      {instruments.map((r) => (
                        <tr
                          key={r.symbol}
                          className="clickable"
                          onClick={() => openQuote(r)}
                          title="查看历史行情"
                        >
                          <td className="mono stock-code">{r.symbol}</td>
                          <td>{r.name}</td>
                          <td>
                            <span className="tag">{r.market || "—"}</span>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="icon-action"
                              title="查看行情"
                              aria-label="查看行情"
                              onClick={(e) => {
                                e.stopPropagation();
                                openQuote(r);
                              }}
                            >
                              <Icon name="eye" size={16} />
                            </button>
                          </td>
                        </tr>
                      ))}
                      {!instruments.length ? (
                        <tr>
                          <td colSpan={4} className="muted2">
                            无匹配标的
                          </td>
                        </tr>
                      ) : null}
                    </tbody>
                  </table>
                </div>
                {instrumentTotal > STOCK_PAGE_SIZE ? (
                  <div className="bt-hist-pager" style={{ marginTop: 10 }}>
                    <button
                      type="button"
                      className="btn ghost"
                      disabled={stockPageSafe <= 1}
                      onClick={() => void goStockPage(stockPageSafe - 1)}
                    >
                      上一页
                    </button>
                    <span className="muted2">
                      {stockPageSafe} / {stockTotalPages}
                      {" · "}共 {fmtInt(instrumentTotal)} 只
                    </span>
                    <button
                      type="button"
                      className="btn ghost"
                      disabled={stockPageSafe >= stockTotalPages}
                      onClick={() => void goStockPage(stockPageSafe + 1)}
                    >
                      下一页
                    </button>
                  </div>
                ) : null}
              </div>

              <div className="card" style={{ marginTop: 14 }}>
                <h3>
                  <span className="ac" />
                  主要指数
                  <span className="muted2" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
                    已入库 {fmtInt(indexTotal)} / 11
                  </span>
                </h3>
                <p className="muted2" style={{ marginTop: 0 }}>
                  代码使用「代码.市场」格式，避免与个股（如 000001 平安银行）冲突。点击可查看历史行情。
                </p>
                <div className="table-wrap">
                  <table className="data">
                    <thead>
                      <tr>
                        <th>代码</th>
                        <th>名称</th>
                        <th>市场</th>
                        <th style={{ width: 52 }} />
                      </tr>
                    </thead>
                    <tbody>
                      {indices.length ? (
                        indices.map((r) => (
                          <tr
                            key={r.symbol}
                            className="clickable"
                            onClick={() => openQuote(r)}
                            title="查看历史行情"
                          >
                            <td className="mono stock-code">{r.symbol}</td>
                            <td>{r.name}</td>
                            <td>
                              <span className="tag">{r.market || "—"}</span>
                            </td>
                            <td>
                              <button
                                type="button"
                                className="icon-action"
                                title="查看行情"
                                aria-label="查看行情"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openQuote(r);
                                }}
                              >
                                <Icon name="eye" size={16} />
                              </button>
                            </td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={4} className="muted2">
                            尚未入库，请点击「仅同步主要指数」或全市场同步
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>

              <Drawer
                open={quoteOpen}
                onClose={() => setQuoteOpen(false)}
                width={Math.min(720, typeof window !== "undefined" ? window.innerWidth - 24 : 720)}
                destroyOnHidden
                className="quote-drawer"
                closable={false}
                title={
                  quoteTarget ? (
                    <div className="quote-head">
                      <div>
                        <div className="quote-code">{quoteTarget.symbol}</div>
                        <div className="quote-name">
                          {quoteTarget.name}
                          {quoteTarget.market ? <span className="tag" style={{ marginLeft: 8 }}>{quoteTarget.market}</span> : null}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="icon-action"
                        title="关闭"
                        aria-label="关闭"
                        onClick={() => setQuoteOpen(false)}
                      >
                        <Icon name="close" size={16} />
                      </button>
                    </div>
                  ) : (
                    "历史行情"
                  )
                }
              >
                <div className="quote-body">
                  <div className="quote-ranges">
                    {QUOTE_RANGES.map((r) => (
                      <button
                        key={r.key}
                        type="button"
                        className={`btn ghost sm ${quoteRange === r.key ? "active" : ""}`}
                        onClick={() => setQuoteRange(r.key)}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>

                  {quoteLoading ? (
                    <div className="quote-loading">
                      <Spin />
                      <span className="muted2">加载行情…</span>
                    </div>
                  ) : quoteError ? (
                    <div className="empty">{quoteError}</div>
                  ) : quoteStats ? (
                    <>
                      <div className="quote-kpis">
                        <div className="quote-kpi main">
                          <div className="k">最新收盘</div>
                          <div className={`v ${quoteStats.chg >= 0 ? "up" : "dn"}`}>
                            {quoteStats.lastClose.toFixed(2)}
                          </div>
                          <div className={`d ${quoteStats.chg >= 0 ? "up" : "dn"}`}>
                            日涨跌 {pct(quoteStats.chg)}
                          </div>
                        </div>
                        <div className="quote-kpi">
                          <div className="k">区间涨跌</div>
                          <div className={`v sm ${quoteStats.rangeRet >= 0 ? "up" : "dn"}`}>
                            {pct(quoteStats.rangeRet)}
                          </div>
                        </div>
                        <div className="quote-kpi">
                          <div className="k">区间高低</div>
                          <div className="v sm">
                            {quoteStats.hi.toFixed(2)} / {quoteStats.lo.toFixed(2)}
                          </div>
                        </div>
                        <div className="quote-kpi">
                          <div className="k">样本</div>
                          <div className="v sm">{fmtInt(quoteStats.bars)} 日</div>
                          <div className="d quote-sample-range">
                            <span>{quoteStats.from}</span>
                            <span>{quoteStats.to}</span>
                          </div>
                        </div>
                      </div>

                      <div className="quote-chart-card">
                        <div className="chart-caption">
                          日K线
                          <span className="muted2" style={{ marginLeft: 8, fontWeight: 400 }}>
                            来源 {quoteStats.source}
                          </span>
                        </div>
                        <QuoteKlineChart data={quoteSeries} colors={chartColors} />
                      </div>

                      <div className="quote-table-head" style={{ marginTop: 2 }}>
                        <h4>最近 20 个交易日</h4>
                        <span className="muted2">价格：元 · 成交量：手</span>
                      </div>
                      <div className="quote-table">
                        <table className="data">
                          <thead>
                            <tr>
                              <th>日期</th>
                              <th>开盘</th>
                              <th>最高</th>
                              <th>最低</th>
                              <th>收盘</th>
                              <th>成交量</th>
                            </tr>
                          </thead>
                          <tbody>
                            {quoteBars
                              .slice(-20)
                              .reverse()
                              .map((b, i, arr) => {
                                const prev = arr[i + 1];
                                const up = prev ? b.close >= prev.close : b.close >= b.open;
                                return (
                                  <tr key={b.trade_date}>
                                    <td className="mono">{b.trade_date}</td>
                                    <td>{b.open.toFixed(2)}</td>
                                    <td>{b.high.toFixed(2)}</td>
                                    <td>{b.low.toFixed(2)}</td>
                                    <td className={up ? "ret-up" : "ret-dn"}>{b.close.toFixed(2)}</td>
                                    <td className="mono">{fmtInt(Math.round(b.volume))}</td>
                                  </tr>
                                );
                              })}
                          </tbody>
                        </table>
                      </div>
                    </>
                  ) : (
                    <div className="empty">暂无行情</div>
                  )}
                </div>
              </Drawer>
            </>
          )}

          {page === "factors" && (
            <>
              <div className="card" style={{ marginBottom: 14 }}>
                <div className="toolbar" style={{ justifyContent: "space-between" }}>
                  <h3 style={{ margin: 0 }}>
                    <span className="ac" />
                    因子库{" "}
                    <span className="muted2" style={{ fontSize: 12, fontWeight: 400 }}>
                      Qlib 默认 {factorLibStats.qlib} 个 · 自定义 {factorLibStats.custom} 个
                    </span>
                  </h3>
                  <div className="tabs">
                    <button
                      type="button"
                      className={`btn ghost sm ${factorTab === "default" ? "active" : ""}`}
                      onClick={() => setFactorTab("default")}
                    >
                      默认因子
                    </button>
                    <button
                      type="button"
                      className={`btn ghost sm ${factorTab === "custom" ? "active" : ""}`}
                      onClick={() => setFactorTab("custom")}
                    >
                      自定义因子
                    </button>
                  </div>
                </div>

                <p className="sec-title">
                  {factorTab === "default"
                    ? "微软 Qlib 内置 Alpha158 / Alpha360，采用表达式定义。搜索可按名称 / 代码 / 表达式过滤；策略工坊可直接多选这些因子。"
                    : "自定义与通达信衍生因子。勾选后可在策略工坊组合使用；表达式支持 EMA/DMA/Cross/Filter 等算子。"}
                </p>

                <div className="toolbar">
                  <span className="tag" style={{ background: "var(--panel2)", color: "var(--text)" }}>
                    当前列表 <b className="mono">{factorListView.total}</b> 个
                    {factorListView.truncated ? "（已截断展示）" : ""}
                  </span>
                  <input
                    className="input"
                    style={{ minWidth: 240, flex: 1 }}
                    placeholder="搜索名称 / 代码 / 表达式"
                    value={factorQ}
                    onChange={(e) => setFactorQ(e.target.value)}
                  />
                  <button className="btn ghost sm" type="button" onClick={() => refresh()}>
                    刷新
                  </button>
                  {factorTab === "default" ? (
                    <button className="btn sm" type="button" disabled={loading} onClick={seedFactors}>
                      重新导入 qlib
                    </button>
                  ) : (
                    <button
                      className="btn sm"
                      type="button"
                      disabled={loading}
                      onClick={async () => {
                        setLoading(true);
                        try {
                          const { data } = await api.post("/factors/seed-tdx", null, { params: { force: true } });
                          message.success(`通达信因子包：新增 ${data.added} · 更新 ${data.updated}`);
                          await refresh();
                        } catch (e: any) {
                          message.error(String(e));
                        } finally {
                          setLoading(false);
                        }
                      }}
                    >
                      同步通达信因子包
                    </button>
                  )}
                </div>

                {factorListView.groups.map(({ group, items }) => (
                  <div key={group}>
                    <div className="grp-title">
                      {group}（{items.length}）
                    </div>
                    {items.map((f) => {
                      const dir = factorDirection(f);
                      return (
                        <div className="rowcard fac" key={f.id}>
                          <div className="col" style={{ minWidth: 140 }}>
                            <span className="tag fname">{factorDisplayName(f)}</span>
                            <div className="mono muted2" style={{ fontSize: 11, marginTop: 3 }}>
                              {f.name}
                            </div>
                          </div>
                          <div className="col fdesc">
                            <div className="muted" style={{ fontSize: 13 }}>
                              {factorDescription(f)}
                            </div>
                            <div
                              className="mono muted2"
                              style={{ fontSize: 11, marginTop: 4, wordBreak: "break-all" }}
                            >
                              {f.expression}
                            </div>
                          </div>
                          <div className="col" style={{ textAlign: "center", minWidth: 64 }}>
                            <span className={`dir ${dir}`}>{directionLabel(dir)}</span>
                          </div>
                          {f.source === "custom" && (
                            <div className="hist-actions fac-icon-actions">
                              <button
                                type="button"
                                className="icon-action"
                                title="编辑"
                                aria-label="编辑"
                                onClick={() => startEditFactor(f)}
                              >
                                <Icon name="edit" size={16} />
                              </button>
                              <button
                                type="button"
                                className="icon-action danger"
                                title="删除"
                                aria-label="删除"
                                onClick={() => deleteFactor(f)}
                              >
                                <Icon name="trash" size={16} />
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
                {!factorListView.groups.length && <div className="empty">无匹配因子</div>}
              </div>

              <div className="card" id="factor-editor">
                <h3>
                  <span className="ac" />
                  {editingFactorId ? "编辑自定义因子" : "创建自定义因子"}
                </h3>
                <form className="form-grid" onSubmit={saveFactor}>
                  <label className="field">
                    名称
                    <input
                      required
                      placeholder="例如 MOM5"
                      value={factorForm.name}
                      onChange={(e) => setFactorForm((p) => ({ ...p, name: e.target.value }))}
                    />
                  </label>
                  <label className="field">
                    表达式（qlib / 通达信算子风格）
                    <textarea
                      required
                      rows={3}
                      placeholder="EMA($close, 2) - EMA(Slope($close,21)*21+$close, 42)"
                      value={factorForm.expression}
                      onChange={(e) => setFactorForm((p) => ({ ...p, expression: e.target.value }))}
                    />
                  </label>
                  <label className="field">
                    说明
                    <input
                      placeholder="一句话说明因子含义"
                      value={factorForm.description}
                      onChange={(e) => setFactorForm((p) => ({ ...p, description: e.target.value }))}
                    />
                  </label>
                  <div className="toolbar">
                    <button className="btn" type="submit">
                      {editingFactorId ? "保存修改" : "保存到自定义库"}
                    </button>
                    {editingFactorId && (
                      <button className="btn ghost" type="button" onClick={resetFactorForm}>
                        取消编辑
                      </button>
                    )}
                  </div>
                </form>
              </div>
            </>
          )}

          {page === "strategies" && (
            <>
              <div className="card" style={{ marginBottom: 14 }}>
                <h3>
                  <span className="ac" />
                  已有策略
                </h3>
                <div className="table-wrap">
                  <table className="data">
                    <thead>
                      <tr>
                        <th>ID</th>
                        <th>名称</th>
                        <th>因子</th>
                        <th>TopK</th>
                        <th>调仓</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {strategies.map((s) => (
                        <tr key={s.id} style={editingStrategyId === s.id ? { background: "color-mix(in srgb, var(--accent) 8%, transparent)" } : undefined}>
                          <td>{s.id}</td>
                          <td style={{ fontWeight: 600 }}>{s.name}</td>
                          <td>{renderFactorTags(s.config?.factors || [], { showCode: false })}</td>
                          <td>{s.config?.topk}</td>
                          <td>{s.config?.rebalance_days} 日</td>
                          <td>
                            <div className="hist-actions">
                              <button
                                type="button"
                                className="icon-action"
                                title="编辑"
                                aria-label="编辑"
                                onClick={() => startEditStrategy(s)}
                              >
                                <Icon name="edit" size={16} />
                              </button>
                              <button
                                type="button"
                                className="icon-action danger"
                                title="删除"
                                aria-label="删除"
                                onClick={() => removeStrategy(s.id)}
                              >
                                <Icon name="trash" size={16} />
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                      {!strategies.length && (
                        <tr>
                          <td colSpan={6} className="muted2" style={{ textAlign: "center" }}>
                            暂无策略
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="card">
                <h3>
                  <span className="ac" />
                  {editingStrategyId ? `编辑策略 #${editingStrategyId}` : "新建 TopK 策略"}
                </h3>
                <form className="form-grid" onSubmit={saveStrategy}>
                  <label className="field">
                    名称
                    <input
                      required
                      value={strategyForm.name}
                      onChange={(e) => setStrategyForm((f) => ({ ...f, name: e.target.value }))}
                    />
                  </label>
                  <label className="field">
                    因子（从因子库多选）
                    <div className="factor-picker">
                      <div className="factor-picker-head">
                        <select
                          className="select"
                          value={factorPickerSource}
                          onChange={(e) => setFactorPickerSource(e.target.value)}
                        >
                          <option value="">全部来源</option>
                          <option value="qlib_alpha158">Alpha158</option>
                          <option value="qlib_alpha360">Alpha360</option>
                          <option value="custom">自定义</option>
                        </select>
                        <input
                          className="input"
                          placeholder="筛选中文名 / 代码…"
                          value={factorPickerQ}
                          onChange={(e) => setFactorPickerQ(e.target.value)}
                        />
                        <span className="factor-picker-count">已选 {strategyForm.factors.length} 个</span>
                      </div>
                      <Select
                        className="factor-select"
                        classNames={{ popup: { root: "factor-select-dropdown" } }}
                        mode="multiple"
                        allowClear
                        showSearch
                        optionFilterProp="label"
                        placeholder={factorCatalog.length ? "搜索中文名或代码，点击添加因子" : "因子库加载中…"}
                        value={strategyForm.factors}
                        onChange={(vals) => setStrategyForm((f) => ({ ...f, factors: vals }))}
                        options={factorSelectOptions}
                        listHeight={320}
                        maxTagCount={24}
                        tagRender={(props) => {
                          const { value, closable, onClose } = props;
                          const name = String(value);
                          const cn = resolveFactorLabel(name);
                          return (
                            <span
                              className="ftag ftag-sel"
                              onMouseDown={(e) => {
                                e.preventDefault();
                                e.stopPropagation();
                              }}
                            >
                              <span className="ftag-cn">{cn}</span>
                              {cn !== name ? <span className="ftag-code">{name}</span> : null}
                              {closable ? (
                                <button
                                  type="button"
                                  className="ftag-x"
                                  aria-label={`移除 ${name}`}
                                  onClick={onClose}
                                >
                                  <Icon name="close" size={12} />
                                </button>
                              ) : null}
                            </span>
                          );
                        }}
                        optionRender={(option) => (
                          <div className="factor-opt">
                            <span className="factor-opt-cn">{option.label}</span>
                            <span className="factor-opt-code">{String(option.value)}</span>
                          </div>
                        )}
                      />
                    </div>
                  </label>
                  <div style={{ display: "flex", gap: 12 }}>
                    <label className="field" style={{ flex: 1 }}>
                      TopK
                      <input
                        type="number"
                        min={1}
                        value={strategyForm.topk}
                        onChange={(e) => setStrategyForm((f) => ({ ...f, topk: Number(e.target.value) }))}
                      />
                    </label>
                    <label className="field" style={{ flex: 1 }}>
                      调仓间隔(日)
                      <input
                        type="number"
                        min={1}
                        value={strategyForm.rebalance_days}
                        onChange={(e) => setStrategyForm((f) => ({ ...f, rebalance_days: Number(e.target.value) }))}
                      />
                    </label>
                  </div>
                  <label className="field">
                    说明
                    <input
                      value={strategyForm.description}
                      onChange={(e) => setStrategyForm((f) => ({ ...f, description: e.target.value }))}
                    />
                  </label>
                  <div className="toolbar" style={{ marginBottom: 0 }}>
                    <button className="btn" type="submit">
                      {editingStrategyId ? "保存修改" : "创建策略"}
                    </button>
                    {editingStrategyId && (
                      <button className="btn ghost" type="button" onClick={resetStrategyForm}>
                        取消编辑
                      </button>
                    )}
                  </div>
                </form>
              </div>
            </>
          )}

          {page === "backtest" && (
            <>
              <div className="card" style={{ marginBottom: 14 }}>
                <h3>
                  <span className="ac" />
                  运行回测
                  {lastBacktest && (
                    <span className="muted2" style={{ fontSize: 12, fontWeight: 400, marginLeft: 10 }}>
                      当前查看 #{lastBacktest.id}
                      {lastBacktest.strategy_name ? ` · ${lastBacktest.strategy_name}` : ""}
                      {lastBacktest.created_at
                        ? ` · ${String(lastBacktest.created_at).replace("T", " ").slice(0, 19)}`
                        : ""}
                    </span>
                  )}
                </h3>
                <div className="toolbar" style={{ flexWrap: "wrap" }}>
                  <select
                    className="select"
                    value={selectedStrategy || ""}
                    onChange={(e) => setSelectedStrategy(Number(e.target.value))}
                  >
                    {strategies.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                  <Select
                    mode="multiple"
                    allowClear={false}
                    className="bt-boards"
                    style={{ minWidth: 280 }}
                    placeholder="股票池板块"
                    value={btBoards}
                    onChange={(vals) => setBtBoards(vals)}
                    options={UNIVERSE_BOARDS.map((b) => ({ value: b.key, label: b.label }))}
                    maxTagCount="responsive"
                  />
                  <DatePicker.RangePicker
                    className="bt-range"
                    value={btRange}
                    onChange={(v) => setBtRange(v as [Dayjs, Dayjs] | null)}
                    allowClear={false}
                    format="YYYY-MM-DD"
                    placeholder={["开始日期", "结束日期"]}
                    disabledDate={(d) => {
                      if (!d) return false;
                      if (d.isBefore(btSelectableMin, "day")) return true;
                      if (d.isAfter(btSelectableMax, "day")) return true;
                      return false;
                    }}
                  />
                  <button className="btn" disabled={loading} onClick={runBacktest}>
                    {loading && taskKind === "backtest" ? "回测中…" : "运行回测"}
                  </button>
                </div>
                <div className="muted2" style={{ fontSize: 12, marginTop: 0, marginBottom: 8 }}>
                  股票池默认主板+创业板+科创板；面板过大时可去掉部分板块或缩短区间。
                  可选回测起点：{btSelectableMin.format("YYYY-MM-DD")}
                  {stats?.date_max ? `  · 数据覆盖 ${String(stats.date_min || "—").slice(0, 10)} ~ ${String(stats.date_max).slice(0, 10)}` : ""}
                  {syncJob?.status === "running" ? "  · 长历史补齐中，早期标的会逐步完整" : ""}
                </div>
                <ProgressBox title="回测执行进度" />
                <div className="kpis kpis-6" style={{ marginTop: 8 }}>
                  <div className="card kpi">
                    <div className="k">总收益</div>
                    <div className="v">{pct(metrics.total_return)}</div>
                  </div>
                  <div className="card kpi">
                    <div className="k">年化</div>
                    <div className={`v ${metrics.annual_return != null ? "up" : ""}`}>{pct(metrics.annual_return)}</div>
                  </div>
                  <div className="card kpi">
                    <div className="k">夏普</div>
                    <div className="v">{num(metrics.sharpe)}</div>
                  </div>
                  <div className="card kpi">
                    <div className="k">最大回撤</div>
                    <div className="v">{pct(metrics.max_drawdown)}</div>
                  </div>
                  <div className="card kpi">
                    <div className="k">胜率</div>
                    <div className="v">{pct(metrics.win_rate)}</div>
                  </div>
                  <div className="card kpi">
                    <div className="k">交易次数</div>
                    <div className="v">{fmtInt(metrics.trade_count ?? trades.length)}</div>
                  </div>
                </div>
              </div>

              <div className="bt-main">
                <div className="card">
                  <h3>
                    <span className="ac" />
                    涨跌幅走势
                  </h3>
                  <div className="bench-bar">
                    <span className="label">对比指数</span>
                    <select
                      className="select"
                      value={benchmarkSymbol}
                      onChange={(e) => setBenchmarkSymbol(e.target.value)}
                      disabled={!indices.length}
                    >
                      {(indices.length
                        ? indices
                        : [{ symbol: DEFAULT_BENCHMARK, name: "沪深300指数" }]
                      ).map((x) => (
                        <option key={x.symbol} value={x.symbol}>
                          {x.name}（{x.symbol}）
                        </option>
                      ))}
                    </select>
                  </div>
                  {renderReturnChart("运行回测后展示涨跌幅走势", { showBenchmark: true })}
                </div>

                <div className="card bt-hist-panel">
                  <h3>
                    <span className="ac" />
                    回测列表
                    <span className="muted2" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
                      {fmtInt(backtestHistory.length)} 条
                    </span>
                  </h3>
                  <div className="bt-hist-list">
                    {histPageItems.length ? (
                      histPageItems.map((h) => {
                        const active = lastBacktest?.id === h.id;
                        return (
                          <div
                            className={`rowcard hist ${active ? "active" : ""}`}
                            key={h.id}
                            onClick={() => viewBacktest(h.id, { silent: true })}
                            role="button"
                            tabIndex={0}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                viewBacktest(h.id, { silent: true });
                              }
                            }}
                          >
                            <div className="col" style={{ flex: 1, minWidth: 0 }}>
                              <div style={{ fontWeight: 600, fontSize: 13 }}>
                                #{h.id} {h.strategy_name || "策略"}
                              </div>
                              <div className="muted2" style={{ fontSize: 11, marginTop: 3 }}>
                                {h.created_at ? String(h.created_at).replace("T", " ").slice(0, 16) : "—"}
                                {" · "}
                                年化 {pct(h.metrics?.annual_return)}
                              </div>
                              {h.params?.start && h.params?.end ? (
                                <div className="muted2" style={{ fontSize: 11, marginTop: 2 }}>
                                  {String(h.params.start).slice(0, 10)} ~ {String(h.params.end).slice(0, 10)}
                                </div>
                              ) : null}
                            </div>
                            <div className="hist-actions" onClick={(e) => e.stopPropagation()}>
                              <button
                                type="button"
                                className="icon-action"
                                title="查看"
                                aria-label="查看"
                                onClick={() => viewBacktest(h.id)}
                              >
                                <Icon name="eye" size={16} />
                              </button>
                              <button
                                type="button"
                                className="icon-action danger"
                                title="删除"
                                aria-label="删除"
                                onClick={() => deleteBacktest(h.id)}
                              >
                                <Icon name="trash" size={16} />
                              </button>
                            </div>
                          </div>
                        );
                      })
                    ) : (
                      <div className="empty">暂无历史回测</div>
                    )}
                  </div>
                  {backtestHistory.length > HIST_PAGE_SIZE ? (
                    <div className="bt-hist-pager">
                      <button
                        type="button"
                        className="btn ghost sm"
                        disabled={histPage <= 1}
                        onClick={() => setHistPage((p) => Math.max(1, p - 1))}
                      >
                        上一页
                      </button>
                      <span>
                        {Math.min(histPage, histTotalPages)} / {histTotalPages}
                      </span>
                      <button
                        type="button"
                        className="btn ghost sm"
                        disabled={histPage >= histTotalPages}
                        onClick={() => setHistPage((p) => Math.min(histTotalPages, p + 1))}
                      >
                        下一页
                      </button>
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="card">
                <h3>
                  <span className="ac" />
                  交易明细（前 100 笔）
                  <span className="muted2" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
                    共 {fmtInt(metrics.trade_count ?? trades.length)} 笔
                  </span>
                </h3>
                {trades.length ? (
                  <div className="table-wrap">
                    <table className="data">
                      <thead>
                        <tr>
                          <th>代码</th>
                          <th>名称</th>
                          <th>买入日</th>
                          <th>卖出日</th>
                          <th>收益</th>
                        </tr>
                      </thead>
                      <tbody>
                        {trades.slice(0, 100).map((t, i) => (
                          <tr key={`${t.symbol}-${t.buy_date}-${i}`}>
                            <td className="mono">{t.symbol}</td>
                            <td>{t.name || "—"}</td>
                            <td className="muted">{t.buy_date}</td>
                            <td className="muted">{t.sell_date}</td>
                            <td className={t.return >= 0 ? "ret-up" : "ret-dn"}>{pct(t.return)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="empty">
                    {lastBacktest
                      ? "该次回测无交易明细（旧结果需重新运行）"
                      : "运行回测后展示交易明细"}
                  </div>
                )}
              </div>
            </>
          )}

          {page === "screen" && (
            <div className="card">
              <h3>
                <span className="ac" />
                策略选股
              </h3>
              <div className="toolbar" style={{ flexWrap: "wrap" }}>
                <select
                  className="select"
                  value={selectedStrategy || ""}
                  onChange={(e) => setSelectedStrategy(Number(e.target.value))}
                >
                  {strategies.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <Select
                  mode="multiple"
                  allowClear={false}
                  style={{ minWidth: 280 }}
                  placeholder="股票池板块"
                  value={btBoards}
                  onChange={(vals) => setBtBoards(vals)}
                  options={UNIVERSE_BOARDS.map((b) => ({ value: b.key, label: b.label }))}
                  maxTagCount="responsive"
                />
                <button className="btn" disabled={loading} onClick={runScreen}>
                  {loading && taskKind === "screen" ? "选股中…" : "执行选股"}
                </button>
              </div>
              <ProgressBox title="选股执行进度" />
              {picks.length ? (
                picks.map((p, i) => (
                  <div className="rowcard" key={`${p.symbol}-${p.trade_date}`}>
                    <div className="rank-badge">{i + 1}</div>
                    <div style={{ minWidth: 120 }}>
                      <div className="stock-code">{p.symbol}</div>
                      <div className="stock-name">{p.name || "—"}</div>
                    </div>
                    <div className="muted2" style={{ minWidth: 90 }}>
                      {p.trade_date}
                    </div>
                    <div className="scorebar">
                      <i style={{ width: `${Math.min(100, (Math.abs(p.score) / maxScore) * 100)}%` }} />
                    </div>
                    <div className="score-num">{p.score.toFixed(3)}</div>
                  </div>
                ))
              ) : (
                <div className="empty">选择策略后执行选股</div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
