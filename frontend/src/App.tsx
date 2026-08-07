import { FormEvent, useEffect, useMemo, useState } from "react";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from "recharts";
import { App as AntApp, DatePicker, Select } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { api, type BacktestListItem, type BacktestRun, type BacktestTrade, type ComputeJob, type DataStats, type Factor, type Metrics, type OverviewData, type Strategy, type SyncJob } from "./api";
import { useThemeMode } from "./theme";
import {
  directionLabel,
  factorDescription,
  factorDirection,
  factorDisplayName,
  groupFactors,
} from "./factorMeta";

type Page = "overview" | "screen" | "backtest" | "strategies" | "factors" | "data";

const NAV: { key: Page; label: string; icon: string }[] = [
  { key: "overview", label: "概览", icon: "◎" },
  { key: "screen", label: "策略选股", icon: "✦" },
  { key: "backtest", label: "回测分析", icon: "📈" },
  { key: "strategies", label: "策略工坊", icon: "🧭" },
  { key: "factors", label: "因子管理", icon: "⚙" },
  { key: "data", label: "数据管理", icon: "⛁" },
];

const PAGE_META: Record<Page, { title: string; sub: string }> = {
  overview: { title: "概览", sub: "平台运行状态与最新策略信号" },
  screen: { title: "策略选股", sub: "基于策略因子截面打分输出候选" },
  backtest: { title: "回测分析", sub: "TopK 日频回测 · 次日开盘口径简化" },
  strategies: { title: "策略工坊", sub: "创建与管理多因子 TopK 策略" },
  factors: { title: "因子管理", sub: "统一因子库与选股因子配置" },
  data: { title: "数据管理", sub: "通达信优先 · akshare 兜底 · 全 A 同步" },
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
  const { message } = AntApp.useApp();
  const { mode, toggle } = useThemeMode();
  const [page, setPage] = useState<Page>("overview");
  const [stats, setStats] = useState<DataStats | null>(null);
  const [instruments, setInstruments] = useState<{ symbol: string; name: string; market?: string }[]>([]);
  const [instrumentQ, setInstrumentQ] = useState("");
  const [instrumentTotal, setInstrumentTotal] = useState(0);
  const [factors, setFactors] = useState<Factor[]>([]);
  const [factorCatalog, setFactorCatalog] = useState<Factor[]>([]);
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [loading, setLoading] = useState(false);
  const [equity, setEquity] = useState<{ date: string; equity: number }[]>([]);
  const [metrics, setMetrics] = useState<Metrics>({});
  const [lastBacktest, setLastBacktest] = useState<BacktestRun | null>(null);
  const [backtestHistory, setBacktestHistory] = useState<BacktestListItem[]>([]);
  const [trades, setTrades] = useState<BacktestTrade[]>([]);
  const [btRange, setBtRange] = useState<[Dayjs, Dayjs] | null>(null);
  const [picks, setPicks] = useState<{ symbol: string; name?: string; trade_date: string; score: number }[]>([]);
  const [factorQ, setFactorQ] = useState("");
  const [selectedStrategy, setSelectedStrategy] = useState<number | undefined>();
  const [syncJob, setSyncJob] = useState<SyncJob | null>(null);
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

  const chartColors = useMemo(
    () => ({
      grid: cssVar("--chart-grid", "#232c3d"),
      axis: cssVar("--chart-axis", "#8b95ab"),
      line: cssVar("--accent", "#38bdf8"),
      dd: cssVar("--up", "#f23645"),
      tipBg: cssVar("--tooltip-bg", "#131a26"),
      tipBorder: cssVar("--border", "#232c3d"),
      tipText: cssVar("--text", "#e8ecf4"),
    }),
    [mode],
  );

  const equitySeries = useMemo(() => {
    let peak = 0;
    return equity.map((p) => {
      peak = Math.max(peak, p.equity);
      const drawdown = peak > 0 ? p.equity / peak - 1 : 0;
      return { ...p, drawdown };
    });
  }, [equity]);

  const renderEquityCharts = (emptyText: string) => {
    if (!equitySeries.length) return <div className="empty">{emptyText}</div>;
    const tipStyle = {
      background: chartColors.tipBg,
      border: `1px solid ${chartColors.tipBorder}`,
      borderRadius: 10,
      color: chartColors.tipText,
    };
    return (
      <div className="equity-charts">
        <div className="chart-caption">净值</div>
        <div className="chart-box">
          <ResponsiveContainer>
            <LineChart data={equitySeries}>
              <CartesianGrid strokeDasharray="3 3" stroke={chartColors.grid} />
              <XAxis dataKey="date" hide />
              <YAxis domain={["auto", "auto"]} stroke={chartColors.axis} fontSize={11} width={56} />
              <Tooltip
                contentStyle={tipStyle}
                formatter={(v) => [Number(v).toFixed(2), "净值"]}
                labelFormatter={(l) => String(l)}
              />
              <Line type="monotone" dataKey="equity" stroke={chartColors.line} dot={false} strokeWidth={2} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <div className="chart-caption">回撤</div>
        <div className="chart-box chart-box-dd">
          <ResponsiveContainer>
            <LineChart data={equitySeries}>
              <CartesianGrid strokeDasharray="3 3" stroke={chartColors.grid} />
              <XAxis dataKey="date" hide />
              <YAxis
                domain={["auto", 0]}
                stroke={chartColors.axis}
                fontSize={11}
                width={56}
                tickFormatter={(v) => `${(Number(v) * 100).toFixed(0)}%`}
              />
              <Tooltip
                contentStyle={tipStyle}
                formatter={(v) => [`${(Number(v) * 100).toFixed(2)}%`, "回撤"]}
                labelFormatter={(l) => String(l)}
              />
              <Line type="monotone" dataKey="drawdown" stroke={chartColors.dd} dot={false} strokeWidth={2} />
            </LineChart>
          </ResponsiveContainer>
        </div>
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
        label: `${factorDisplayName(f)}  ·  ${f.name}`,
      }));
    const have = new Set(filtered.map((o) => o.value));
    const extras = strategyForm.factors
      .filter((name) => !have.has(name))
      .map((name) => {
        const f = factorCatalog.find((x) => x.name === name);
        return {
          value: name,
          label: f ? `${factorDisplayName(f)}  ·  ${f.name}` : name,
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
    const { data } = await api.get<BacktestListItem[]>("/backtest", { params: { limit: 30 } });
    setBacktestHistory(data || []);
  };

  const viewBacktest = async (id: number) => {
    try {
      const { data } = await api.get<BacktestRun>(`/backtest/${id}`);
      applyBacktestResult(data);
      message.success(`已加载回测 #${id}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const deleteBacktest = async (id: number) => {
    if (!window.confirm(`确认删除回测 #${id}？`)) return;
    try {
      await api.delete(`/backtest/${id}`);
      message.success(`已删除 #${id}`);
      if (lastBacktest?.id === id) {
        setLastBacktest(null);
        setEquity([]);
        setMetrics({});
        setTrades([]);
      }
      await loadBacktestHistory();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || String(e));
    }
  };

  const refresh = async () => {
    const [ov, st, inst, catalog, hist] = await Promise.all([
      api.get<OverviewData>("/overview"),
      api.get<Strategy[]>("/strategies"),
      api.get<{ total: number; items: { symbol: string; name: string; market?: string }[] }>("/data/instruments", {
        params: { limit: 50, q: instrumentQ || undefined },
      }),
      api.get<Factor[]>("/factors", { params: { limit: 2000 } }),
      api.get<BacktestListItem[]>("/backtest", { params: { limit: 30 } }).catch(() => ({ data: [] as BacktestListItem[] })),
    ]);
    const overview = ov.data;
    setStats(overview.stats);
    setFactorCatalog(catalog.data || []);
    setFactors(catalog.data || []);
    setStrategies(st.data);
    setInstruments(inst.data.items || []);
    setInstrumentTotal(inst.data.total || 0);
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

  const pollSyncJob = async (jobId: number) => {
    const tick = async () => {
      const { data } = await api.get<SyncJob>(`/data/jobs/${jobId}`);
      setSyncJob(data);
      if (data.status === "running") {
        setTimeout(tick, 2000);
        return;
      }
      setLoading(false);
      const d = data.detail || {};
      if (data.status === "done") message.success(`同步完成：${d.ok || 0}/${d.total || 0}`);
      else if (data.status === "partial") message.warning(`部分完成：成功 ${d.ok || 0}，失败 ${d.fail || 0}`);
      else message.error(d.error || "同步失败");
      await refresh();
    };
    await tick();
  };

  const syncData = async () => {
    setLoading(true);
    try {
      const { data } = await api.post("/data/sync", {});
      message.info(data.message || `已启动同步 #${data.job_id}`);
      if (data.job_id) await pollSyncJob(data.job_id);
      else setLoading(false);
    } catch (e: any) {
      setLoading(false);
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
    if (!window.confirm(`确认删除自定义因子「${f.name}」？`)) return;
    try {
      await api.delete(`/factors/${f.id}`);
      message.success(`已删除 ${f.name}`);
      if (editingFactorId === f.id) resetFactorForm();
      setStrategyForm((prev) => ({
        ...prev,
        factors: prev.factors.filter((n) => n !== f.name),
      }));
      await refresh();
    } catch (err: any) {
      message.error(String(err?.response?.data?.detail || err));
    }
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

  const removeStrategy = async (id: number) => {
    if (!window.confirm(`确认删除策略 #${id}？`)) return;
    try {
      await api.delete(`/strategies/${id}`);
      message.success("已删除");
      if (editingStrategyId === id) resetStrategyForm();
      if (selectedStrategy === id) setSelectedStrategy(undefined);
      await refresh();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || String(err));
    }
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
    setLoading(true);
    setComputeJob(null);
    setProgressCollapsed(false);
    try {
      const { data } = await api.post("/backtest/run", {
        strategy_id: selectedStrategy,
        start: btRange[0].format("YYYY-MM-DD"),
        end: btRange[1].format("YYYY-MM-DD"),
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
    setLoading(true);
    setComputeJob(null);
    setProgressCollapsed(false);
    try {
      const { data } = await api.post("/screen", { strategy_id: selectedStrategy, limit: 10 });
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

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <div className="logo">X</div>
          <div>
            <div className="t1">x-quant</div>
            <div className="t2">量化研究台</div>
          </div>
        </div>
        {NAV.map((n) => (
          <button key={n.key} className={`navitem ${page === n.key ? "active" : ""}`} onClick={() => setPage(n.key)}>
            <span className="ic">{n.icon}</span>
            <span>{n.label}</span>
          </button>
        ))}
        <div className="side-foot">
          日频 · SQLite 真源
          <br />
          离线研究 · 无实盘网关
          <br />
          {fmtInt(stats?.instruments)} 只标的
        </div>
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
            title={mode === "dark" ? "切换浅色" : "切换深色"}
            onClick={toggle}
          >
            {mode === "dark" ? "☀" : "☾"}
          </button>
          <button className="icon-btn" title="刷新" onClick={() => refresh()}>
            ⟳
          </button>
          <button className="icon-btn" title="全 A 同步" onClick={syncData} disabled={loading}>
            ⇩
          </button>
        </header>

        <div className="content">
          {page === "overview" && (
            <>
              <div className="kpis">
                <div className="card kpi">
                  <div className="k">标的数量</div>
                  <div className="v">{fmtInt(stats?.instruments)}</div>
                  <div className="d">已入库 {fmtInt(stats?.instruments)} 只有名称</div>
                </div>
                <div className="card kpi">
                  <div className="k">行情条数</div>
                  <div className="v">{fmtInt(stats?.bars)}</div>
                  <div className="d">
                    {stats?.date_min && stats?.date_max
                      ? `${String(stats.date_min).slice(0, 10)} ~ ${String(stats.date_max).slice(0, 10)}`
                      : "日频 OHLCV"}
                  </div>
                </div>
                <div className="card kpi">
                  <div className="k">因子库</div>
                  <div className="v">{fmtInt(stats?.factors ?? factorCatalog.length)}</div>
                  <div className="d">Qlib + 自定义</div>
                </div>
                <div className="card kpi">
                  <div className="k">最近回测年化</div>
                  <div className={`v ${metrics.annual_return != null ? "up" : ""}`}>{pct(metrics.annual_return)}</div>
                  <div className="d">夏普 {num(metrics.sharpe)}</div>
                </div>
                <div className="card kpi">
                  <div className="k">数据源</div>
                  <div className="v" style={{ fontSize: 20 }}>
                    {sourceLabel}
                  </div>
                  <div className="d">TDX 优先 · AK 兜底</div>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <h3>
                    <span className="ac" />
                    策略净值曲线（最近回测，含回撤）
                  </h3>
                  {renderEquityCharts("暂无回测曲线，请到「回测分析」运行策略")}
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
            <div className="card">
              <h3>
                <span className="ac" />
                全市场同步
              </h3>
              <p className="muted2" style={{ marginTop: 0 }}>
                默认同步全部 A 股。任务后台并发执行，可在此查看进度与标的名称。
              </p>
              <div className="toolbar">
                <button className="btn" disabled={loading} onClick={syncData}>
                  {loading ? "同步中…" : "开始全市场同步"}
                </button>
                <button className="btn ghost" onClick={() => refresh()}>
                  刷新列表
                </button>
                {syncJob && (
                  <span className="muted2">
                    任务 #{syncJob.id} · {syncJob.status} · {syncJob.detail?.done || 0}/{syncJob.detail?.total || "?"} ·
                    成功 {syncJob.detail?.ok || 0}
                  </span>
                )}
              </div>
              <div className="toolbar">
                <input
                  className="input"
                  placeholder="搜索代码/名称"
                  value={instrumentQ}
                  onChange={(e) => setInstrumentQ(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && refresh()}
                />
                <button className="btn ghost" onClick={() => refresh()}>
                  搜索
                </button>
                <span className="muted2">共 {fmtInt(instrumentTotal)} 只</span>
              </div>
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th>代码</th>
                      <th>名称</th>
                      <th>市场</th>
                    </tr>
                  </thead>
                  <tbody>
                    {instruments.map((r) => (
                      <tr key={r.symbol}>
                        <td>{r.symbol}</td>
                        <td>{r.name}</td>
                        <td>
                          <span className="tag">{r.market || "—"}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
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
                            <div className="col fac-actions">
                              <button type="button" className="btn ghost sm" onClick={() => startEditFactor(f)}>
                                编辑
                              </button>
                              <button
                                type="button"
                                className="btn ghost sm danger"
                                onClick={() => deleteFactor(f)}
                              >
                                删除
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
                          <td>{s.name}</td>
                          <td className="muted">{(s.config?.factors || []).join(", ")}</td>
                          <td>{s.config?.topk}</td>
                          <td>{s.config?.rebalance_days} 日</td>
                          <td>
                            <div className="toolbar" style={{ marginBottom: 0, gap: 6 }}>
                              <button className="btn ghost sm" type="button" onClick={() => startEditStrategy(s)}>
                                编辑
                              </button>
                              <button className="btn ghost sm" type="button" onClick={() => removeStrategy(s.id)}>
                                删除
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
                    <div className="toolbar" style={{ marginBottom: 8 }}>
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
                        placeholder="筛选因子名…"
                        value={factorPickerQ}
                        onChange={(e) => setFactorPickerQ(e.target.value)}
                      />
                      <span className="muted2">已选 {strategyForm.factors.length} 个</span>
                    </div>
                    <Select
                      mode="multiple"
                      allowClear
                      showSearch
                      optionFilterProp="label"
                      placeholder={factorCatalog.length ? "搜索并选择因子" : "因子库加载中…"}
                      value={strategyForm.factors}
                      onChange={(vals) => setStrategyForm((f) => ({ ...f, factors: vals }))}
                      options={factorSelectOptions}
                      style={{ width: "100%" }}
                      maxTagCount="responsive"
                      listHeight={280}
                    />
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
                <div className="toolbar">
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
                  <DatePicker.RangePicker
                    className="bt-range"
                    value={btRange}
                    onChange={(v) => setBtRange(v as [Dayjs, Dayjs] | null)}
                    allowClear={false}
                    format="YYYY-MM-DD"
                    placeholder={["开始日期", "结束日期"]}
                    disabledDate={(d) => {
                      if (!d) return false;
                      if (stats?.date_min && d.isBefore(dayjs(stats.date_min), "day")) return true;
                      if (stats?.date_max && d.isAfter(dayjs(stats.date_max), "day")) return true;
                      return false;
                    }}
                  />
                  <button className="btn" disabled={loading} onClick={runBacktest}>
                    {loading && taskKind === "backtest" ? "回测中…" : "运行回测"}
                  </button>
                </div>
                {stats?.date_min && stats?.date_max && (
                  <div className="muted2" style={{ fontSize: 12, marginTop: 0, marginBottom: 8 }}>
                    行情可用区间：{String(stats.date_min).slice(0, 10)} ~ {String(stats.date_max).slice(0, 10)}
                  </div>
                )}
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
                <div className="chart-stack" style={{ marginTop: 8 }}>
                  {renderEquityCharts("运行回测后展示净值与回撤")}
                </div>
              </div>

              <div className="grid-2" style={{ marginBottom: 14 }}>
                <div className="card">
                  <h3>
                    <span className="ac" />
                    回测历史
                  </h3>
                  {backtestHistory.length ? (
                    backtestHistory.map((h) => {
                      const active = lastBacktest?.id === h.id;
                      return (
                        <div className={`rowcard hist ${active ? "active" : ""}`} key={h.id}>
                          <div className="col" style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontWeight: 600 }}>
                              #{h.id} {h.strategy_name || "策略"}
                            </div>
                            <div className="muted2" style={{ fontSize: 12, marginTop: 3 }}>
                              {h.created_at ? String(h.created_at).replace("T", " ").slice(0, 19) : "—"}
                              {" · "}
                              年化 {pct(h.metrics?.annual_return)}
                              {h.params?.start && h.params?.end
                                ? ` · ${String(h.params.start).slice(0, 10)}~${String(h.params.end).slice(0, 10)}`
                                : ""}
                            </div>
                          </div>
                          <div className="col fac-actions">
                            <button type="button" className="btn ghost sm" onClick={() => viewBacktest(h.id)}>
                              查看
                            </button>
                            <button type="button" className="btn ghost sm danger" onClick={() => deleteBacktest(h.id)}>
                              删除
                            </button>
                          </div>
                        </div>
                      );
                    })
                  ) : (
                    <div className="empty">暂无历史回测</div>
                  )}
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
              </div>
            </>
          )}

          {page === "screen" && (
            <div className="card">
              <h3>
                <span className="ac" />
                策略选股
              </h3>
              <div className="toolbar">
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
