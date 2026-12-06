# x-quant

基于 qlib 因子体系的 A 股研究平台（本地单用户 Web）。

## 能力

- 多源行情：通达信 → 东财 → 腾讯 → 新浪 → akshare 逐级降级，SQLite 存储；**默认同步全 A**
- 因子：一键导入 Alpha158 / Alpha360，支持自定义表达式因子
- 策略：TopK 多因子加权
- 回测与策略选股

## 启动

```bash
# 一键启动前后端（推荐）
chmod +x start.sh   # 仅首次
./start.sh
```

打开 http://127.0.0.1:5173 ，Ctrl+C 同时停止前后端。日志在 `data/logs/`。

也可分开启动：

```bash
# 后端（默认端口 8001）
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py

# 前端
cd frontend && npm install && npm run dev
```

### 常用环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `XQUANT_HOST` | `127.0.0.1` | 后端监听地址 |
| `XQUANT_PORT` | `8001` | 后端端口 |
| `XQUANT_FRONTEND_PORT` | `5173` | 前端端口（仅 `start.sh`） |
| `XQUANT_SYNC_WORKERS` | `8` | 同步抓取并发数（写库始终单线程批量完成） |
| `XQUANT_SYNC_BATCH_SYMBOLS` | `40` | 每多少只标的提交一次事务 |
| `XQUANT_SYNC_BATCH_ROWS` | `250000` | 每累计多少行提交一次事务 |
| `XQUANT_TDX_COOLDOWN_SECONDS` | `180` | 通达信探测失败后的熔断冷却时间 |
| `XQUANT_STATS_CACHE_TTL` | `30` | `/api/data/stats` 缓存秒数（前端轮询不重复扫全表） |
| `XQUANT_FACTOR_ENGINE` | `auto` | 因子引擎：`auto`=Polars 优先、必要时回退 pandas；`pandas`=强制旧引擎（A/B 用） |
| `XQUANT_FACTOR_CACHE_MB` | `512` | 进程内因子值 LRU 上限（MB） |
| `XQUANT_PANEL_CACHE_ENABLED` | `true` | 是否启用面板 Parquet 缓存 |
| `XQUANT_PANEL_CACHE_DIR` | `data/cache/panels` | 面板缓存目录 |
| `XQUANT_PANEL_CACHE_MAX_FILES` | `12` | 面板缓存保留文件数 |

## 界面与品牌

- 品牌标识：`src/components/Logo.tsx` 与 `public/favicon.svg` 同源（`public/favicon-*.png`、
  `apple-touch-icon.png`、`favicon.ico` 均由该 SVG 派生），侧边栏、地址栏、主屏图标保持一致。
- 图标：`src/components/Icon.tsx`，参考 Apple SF Symbols 的单色描边体系（24 网格、圆头圆角）。
- 主题：`src/theme.tsx` + `src/index.css`，腾讯设计语言（品牌蓝 `#0052D9`、克制边框与阴影、
  表格优先）；**浅色默认，深色保留**，A 股红涨绿跌。
- 首屏主题在 `index.html` 内联脚本中恢复，避免浅/深色闪烁。

## 数据源与容灾

同步时按 `通达信 → 东方财富 → 腾讯 → 新浪 → akshare` 依次尝试（北交所优先新浪，
因为腾讯对 920xxx 只返回 1 根）。任一源连续失败会熔断一段时间，避免单个源不可用时
把 5000+ 标的逐个超时。**akshare 仅在最后兜底，且全局串行调用**：它内部的
`py_mini_racer`（V8）不支持多线程并发初始化，并发调用会直接 abort 进程。

指数日线也走纯 HTTP 源，不再调用 akshare 的 `stock_zh_index_daily`（同样依赖 V8）。
回落源统一使用不复权（与通达信口径一致），避免增量同步时复权因子跳变。

## 计算层与缓存

- **因子引擎**：`app/services/polars_engine.py`，用 Polars（Rust/Arrow）表达 qlib 因子；
  结果与 pandas 引擎逐值对齐，`DMA`/`Filter` 等有状态算子自动回退 pandas。
- **面板 Parquet 缓存**：`load_panel` 按「数据版本 + 股票池 + 区间 + 预热 + 板块」缓存，
  重复回测免去 SQLite 扫描；数据同步后 `MAX(id)` 变化会自动失效。
- **因子值 LRU**：同一面板上重复回测/选股直接复用因子值；缓存键包含表达式，改表达式不会命中旧值。

实测（2M 行面板）：6 因子合成从 **50.8s → 1.5s**；Alpha158 × 158 因子从数分钟降到 **约 40s**；
全 A 增量同步约 **70 只/s**。

## 性能自检

```bash
cd backend
.venv/bin/python bench.py             # 数据源 + 只读路径
.venv/bin/python bench.py --factors   # 因子引擎 pandas/auto A/B
.venv/bin/python bench.py --sync 20   # 抽 20 只标的跑一遍同步
.venv/bin/python verify_optimization.py   # 全部因子逐值校验 + 可选回测 A/B
```

`verify_optimization.py` 会逐因子对比 Polars 与 pandas 的结果；只有极少数浮点末位导致的
比较类因子会给出 WARN，超过阈值则返回非 0 退出码。

## 数据库维护

启动时会自动做轻量迁移：补 `instruments.board` 列、删除两个完全冗余的
`daily_bars` 索引（写入更快、库更小），并在同步结束后执行 `PRAGMA optimize`。
