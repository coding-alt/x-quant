import axios from "axios";

export const api = axios.create({
  baseURL: "/api",
  timeout: 120000,
});

export type Instrument = {
  symbol: string;
  name: string;
  market?: string;
  kind?: string;
};

export type DataStats = {
  instruments: number;
  stocks?: number;
  indices?: number;
  bars: number;
  factors?: number;
  sources: Record<string, number>;
  date_min?: string | null;
  date_max?: string | null;
  sync_start_date?: string | null;
  symbols: string[];
  instruments_sample?: Instrument[];
  indices_list?: Instrument[];
  symbols_truncated?: boolean;
};

export type SyncJob = {
  id: number;
  status: string;
  detail: {
    total?: number;
    done?: number;
    ok?: number;
    fail?: number;
    rows?: number;
    mode?: string;
    stocks?: number;
    indices?: number;
    error?: string;
    percent?: number;
    message?: string;
    logs?: string[];
    last_symbol?: string;
    last_name?: string;
    skipped?: number;
    no_data?: number;
    incremental?: number;
    full?: number;
    fails?: { symbol?: string; error?: string }[];
  };
  created_at?: string;
  finished_at?: string | null;
};

export type Factor = {
  id: number;
  name: string;
  expression: string;
  category: string;
  source: string;
  description: string;
};

export type Strategy = {
  id: number;
  name: string;
  kind: string;
  description: string;
  config: {
    factors?: string[];
    weights?: number[];
    topk?: number;
    rebalance_days?: number;
  };
  code: string;
};

export type Metrics = {
  total_return?: number;
  annual_return?: number;
  max_drawdown?: number;
  sharpe?: number;
  win_rate?: number;
  turnover?: number;
  trade_count?: number;
};

export type BacktestTrade = {
  symbol: string;
  name?: string;
  buy_date: string;
  sell_date: string;
  buy_price?: number;
  sell_price?: number;
  return: number;
};

export type BacktestRun = {
  id: number;
  strategy_id: number;
  strategy_name?: string;
  status: string;
  error?: string;
  params?: {
    start?: string | null;
    end?: string | null;
    topk?: number;
    rebalance_days?: number;
    cost_bps?: number;
    factors?: string[];
  };
  metrics: Metrics;
  equity: { date: string; equity: number }[];
  holdings?: unknown[];
  trades?: BacktestTrade[];
  trade_count?: number;
  last_holdings_picks?: { symbol: string; name?: string; trade_date: string; score: number }[];
  created_at?: string;
};

export type BacktestListItem = {
  id: number;
  strategy_id: number;
  strategy_name?: string;
  status: string;
  metrics: Metrics;
  params?: BacktestRun["params"];
  trade_count?: number;
  created_at?: string;
  error?: string;
};

export type ScreenLatest = {
  id: number;
  strategy_id: number;
  status: string;
  picks: { symbol: string; name?: string; trade_date: string; score: number }[];
  created_at?: string;
  finished_at?: string | null;
};

export type OverviewData = {
  stats: DataStats;
  backtest: BacktestRun | null;
  screen: ScreenLatest | null;
  picks: { symbol: string; name?: string; trade_date: string; score: number }[];
};

export type ComputeJob = {
  id: number;
  kind: string;
  status: string;
  strategy_id?: number;
  progress: {
    percent?: number;
    stage?: string;
    message?: string;
    logs?: string[];
  };
  result?: {
    picks?: { symbol: string; name?: string; trade_date: string; score: number }[];
    metrics?: Metrics;
    equity?: { date: string; equity: number }[];
    holdings?: unknown[];
    trades?: BacktestTrade[];
    params?: BacktestRun["params"];
    error?: string;
    status?: string;
    run_id?: number;
  };
  error?: string;
  created_at?: string;
  finished_at?: string | null;
};
