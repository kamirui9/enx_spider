# Nippon Express Tracking API

基于 FastAPI + Playwright 的日通物流查询服务。

## 快速开始

```bash
# 构建并启动服务
docker-compose up -d --build

# 查看日志
docker-compose logs -f
```

服务启动后访问 http://localhost:8000/docs 查看 API 文档。

## API 接口

### 单条查询

```bash
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"tracking_no": "NEC47440772"}'
```

### 批量查询

```bash
curl -X POST http://localhost:8000/query_batch \
  -H "Content-Type: application/json" \
  -d '{"tracking_numbers": ["NEC47440772", "NEC47507563"]}'
```

## 本地开发

```bash
# 安装依赖
pip install -r requirements.txt
playwright install chromium

# 启动服务
uvicorn main:app --reload
```

## 项目结构

```
.
├── main.py              # FastAPI 主应用
├── enx_playwright.py    # Playwright 爬虫逻辑
├── requirements.txt     # Python 依赖
├── Dockerfile           # 容器镜像配置
├── docker-compose.yml   # Docker 编排配置
└── README.md           # 本文件
```
