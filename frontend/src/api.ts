import axios from "axios";

export const api = axios.create({
  baseURL: "/api",
  timeout: 120000,
});

export type Instrument = {
  symbol: string;
  name: string;
  market?: string;
};

export type DataStats = {
  instruments: number;
  bars: number;
  factors?: number;
  sources: Record<string, number>;
  date_min?: string | null;
  date_max?: string | null;
  symbols: string[];
  instruments_sample?: Instrument[];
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
    error?: string;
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
};

export type BacktestRun = {
  id: number;
  strategy_id: number;
  status: string;
  error?: string;
  metrics: Metrics;
  equity: { date: string; equity: number }[];
  holdings?: unknown[];
  last_holdings_picks?: { symbol: string; name?: string; trade_date: string; score: number }[];
  created_at?: string;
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
    error?: string;
    status?: string;
    run_id?: number;
  };
  error?: string;
  created_at?: string;
  finished_at?: string | null;
};
