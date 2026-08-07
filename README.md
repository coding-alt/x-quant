# x-quant

基于 qlib 因子体系的 A 股研究平台（本地单用户 Web）。

## 能力

- 多源行情：通达信优先，akshare 兜底，SQLite 存储；**默认同步全 A**
- 因子：一键导入 Alpha158 / Alpha360，支持自定义表达式因子
- 策略：TopK 多因子加权
- 回测与策略选股

## 启动

```bash
# 后端（默认端口 8001，可用环境变量覆盖）
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
# 或: XQUANT_PORT=9000 python run.py

# 前端
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173

### 常用环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `XQUANT_HOST` | `127.0.0.1` | 监听地址 |
| `XQUANT_PORT` | `8001` | 后端端口 |
| `XQUANT_SYNC_WORKERS` | `8` | 全市场同步并发数 |
