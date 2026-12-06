# x-quant 性能与稳定性改造记录

> 环境：macOS / Python 3.11 / pandas 3.0 / SQLite（13.6M 行日线，5.5k 标的）

## 1. 崩溃根因（backend.log 里的 FATAL）

日志末尾：

```
[FATAL:address_pool_manager.cc(67)] Check failed: !pool->IsInitialized().
#00 ... libmini_racer.dylib ...
```

调用链：

```
data_hub._sync_one (线程 A) ─┐
                             ├─ ak_client.fetch_index_kline
data_hub._sync_one (线程 B) ─┘     └─ ak.stock_zh_index_daily()
                                        └─ py_mini_racer.MiniRacer()   ← V8
```

- akshare 的 `stock_zh_index_daily`（新浪指数历史）在**每次调用**里都 `MiniRacer()` 新建一个 V8 上下文。
- `sync_workers=2`，两个同步线程几乎同时因为通达信不可用而降级到该函数。
- V8 的 address pool 在同一进程内只能初始化一次；并发初始化直接触发 `CHECK` 失败，
  整个进程（连同 FastAPI）被 `abort()`。所以不是 Python 异常，而是**进程级崩溃**。

修复：

1. 指数日线改为纯 HTTP（东财 / 腾讯），彻底不再调用 `stock_zh_index_daily`。
2. 保留的 akshare 兜底调用全部放到全局 `RLock` 下串行，杜绝并发初始化 V8。

## 2. 真实性能问题（不是语言问题）

| 问题 | 旧实现 | 影响 |
|---|---|---|
| 每页 K 线重新建 TCP 连接 | `_paged_kline` 内每 800 根 `connect()` 一次 | 全量 5 页/标的 → 数万次握手 |
| 通达信探活无负缓存 | 探测失败仍是 `_host=None`，**每个标的**重新并发探测 7 台服务器（2s 超时） | TDX 不可用时 5000 × ~2s ≈ 数小时 |
| 逐标的 ORM 写库 | 每只 `add_all()` 上千个 ORM 对象 + 单独 commit | 全 A 写入慢、事务碎片多 |
| 冗余索引 | `(symbol)`、`(trade_date)` 与唯一索引前缀重复 | 每次插入多维护 2 棵 B 树，库更大 |
| stats 反复全表 count | 每次请求 `count(*)` + 前端 8s 轮询 | 千万行表被反复扫描 |
| 因子 z-score 累加用 outer merge | 每个因子一次百万行 merge | O(F·N log N)，峰值内存高 |
| 表达式每次重新 parse | 每个标的一次 `ast.parse` | 158 因子 × 5000 标的 ≈ 80 万次解析 |

以上全部是**算法/架构问题**，Python 层可以解决，不需要换语言。

## 3. 改造后的结构

```
      ┌──────────── 抓取线程池（默认 8，网络 IO）────────────┐
      │  TDX 长连接 → 东财 → 腾讯 → 新浪 → akshare(串行)     │
      └──────────────────────────┬───────────────────────────┘
                                 │ DataFrame
                     ┌───────────▼───────────┐
                     │ 主线程单写者，批量事务  │  INSERT OR REPLACE executemany
                     │ 40 只 / 25 万行 / 2s   │  一次 commit
                     └───────────┬───────────┘
                                 │
                        SQLite WAL + busy_timeout
```

要点：

- 抓取与写库解耦：抓取并发不再被 SQLite 写锁拖住，写库单线程避免锁竞争。
- 每个源都有熔断器：连续失败后冷却 90~300s，不再逐标的超时。
- 通达信改 per-thread 长连接，一页失败才重连；探活结果（含失败）带 180s 冷却。
- `INSERT OR REPLACE` 批量写，去掉逐行 ORM 与重复 `DELETE`。
- 每次同步结束 `PRAGMA optimize` + `wal_checkpoint(TRUNCATE)`。

## 4. 实测数据（本机，13.6M 行库）

| 场景 | 改造前 | 改造后 |
|---|---|---|
| 全 A 同步（5.5k 标的、日常增量） | ~2 只/s，且**崩溃退出** | **65~70 只/s，~85s 完成**，0 失败 |
| 单标的全历史（Tencent 7 页） | 5 次建连 / 标的 | ~0.2s，长连接复用 |
| `/api/data/stats` | 每次 ~0.5s | 首次 0.5s，之后 **2ms**（TTL 30s） |
| `_score_panel` 6 因子 / 200 万行 | 50.8s（pandas） | **1.5s（Polars）** |
| Alpha158 158 因子 / 200 万行 | 数分钟~十几分钟 | **≈ 40s**（首次，含全部窗口算子） |
| 1 年回测 · 4 因子低波策略 | 9.4s | **1.63s（5.8x）** |
| 1 年回测 · BETA/RSQR/STD | 47.8s | **2.59s（18.4x）** |
| 1 年回测 · 默认 TDX 策略（DMA/Filter） | 18.2s | 15.8s（仅简单因子走 Polars） |
| 同上，二次运行（因子缓存命中） | — | **2.34s → 1.45s** |
| 面板读取 200 万行 | 11.3s（冷） | **0.03~0.14s（Parquet 缓存）** |
| 启动迁移（一次性） | — | 14.8s（删冗余索引）；之后启动 ~1s |

复现：

```bash
cd backend
.venv/bin/python bench.py              # 数据源 + 只读路径
.venv/bin/python bench.py --factors    # 因子引擎 pandas/auto A/B
.venv/bin/python bench.py --sync 200   # 抽 200 只真实同步
.venv/bin/python bench.py --backtest   # 短回测
.venv/bin/python verify_optimization.py  # 全部因子逐值校验
```

## 4.5 计算层：Polars + 两级缓存

```
SQLite ──► load_panel ──► Parquet 面板缓存（按数据版本/股票池/区间/板块）
                             │
                             ▼
                 Polars 表达式引擎（Rust/Arrow）
                 ├─ 窗口算子：Ref/Mean/Std/Rank/Slope/Corr/Idx…
                 ├─ DMA / Filter：自动回退 pandas（逐行有状态）
                 └─ 因子值 LRU（键含表达式，改表达式即失效）
                             │
                             ▼
                 numpy 截面 z-score → float32 得分
```

- **正确性**：`verify_optimization.py` 逐因子对比，539 个因子中 530 OK、2 个仅单行
  末位差（比较类因子的浮点平局）、0 FAIL；多个策略回测的 metrics/equity/trades 与 pandas
  完全一致。
- **面板缓存**：以 `MAX(id)`（每次写入单调递增、不受任务进度写库影响）作为数据版本，
  同步后自动失效；SQLite 仍是唯一真源。
- **因子缓存**：同一面板重复回测/选股直接复用，默认上限 512MB。

## 5. 数据源覆盖

| 源 | 股票 | 指数 | 北交所 | 成交额 | 备注 |
|---|---|---|---|---|---|
| 通达信 | ✅ | ✅ | ✅ | ✅ | 首选，需 7709 可达 |
| 东财 | ✅ | ✅ | ✅ | ✅ | 本次环境被网络阻断，已熔断 |
| 腾讯 | ✅ | ✅ | 仅 1 根 | ❌（用 (H+L+C)/3 近似 VWAP） | 稳定，适合增量 |
| 新浪 | ✅ | ✅ | ✅（1023 根） | ❌ | 北交所改号(920xxx)后的有效来源 |
| akshare | ✅ | ❌（V8） | ✅ | ✅ | 最后兜底，全局串行 |

> 北交所 2025 年改号后，旧 43/83/87 代码停更、新 920xxx 由新浪/东财覆盖；
> 腾讯对 920xxx 只返回 1 根，因此北交所优先走新浪。

## 6. 关于 Rust 重构（backend-rust）

结论：**当前不需要**。依据：

1. 崩溃来自第三方 V8 并发，已在依赖层移除；
2. 同步瓶颈是网络连接管理 + SQLite 写事务，Rust 也绕不开协议与磁盘；
3. 修复后在同规模数据上已达 ~70 标的/s、全 A 增量 < 1.5 分钟；
4. 真正 CPU 密集的是因子表达式（pandas 逐标的 rolling），当前
   3 个月 × 6 因子回测 19s，对本地单用户研究场景可接受。

计算层已经用 **Polars（Rust/Arrow 引擎）** 完成了“该用 Rust 的部分”：
保留 FastAPI / SQLite / 前端与因子表达式语义，只把窗口计算与面板读取下沉。
实测 1 年 4 因子回测 9.4s → 1.6s，BETA/RSQR 类 47.8s → 2.6s，且回测结果逐值一致。

因此仍然**不需要整后端 Rust 重写**。只有在以下情况再考虑独立 Rust 计算服务：

- 多用户并发回测 / 需要隔离执行用户策略代码；
- 分钟级或 tick 数据（行数进入十亿级，SQLite 不再合适）；
- 需要实时流式推送或低延迟撮合模拟。

届时的形态应是「Rust/Arrow 计算服务 + 现有 Web 层」，而不是重写整个后端；
`DMA`/`Filter` 这类逐行有状态算子也可以在该服务里做真正的 SIMD/多线程优化。
