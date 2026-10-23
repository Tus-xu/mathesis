# LOCAL DEV RUNBOOK (Windows)

> 目标：从干净 checkout 用一条可复现的路径启动三端与副服务。
> 本文件以 **uv + pnpm + lockfile** 为准；`make` 不是 Windows 的必需入口。
> 密钥只从 `.env` / 环境变量读取，禁止提交或回显。

## 0. 前置

- Python 3.12（`uv python install 3.12` 或系统 3.12）
- uv、Node 22、pnpm 9、Docker 24+
- 端口：8000 API / 8100 教师 / 8200 PPT / 8201 Presenton / 8300 科研 / 5176 前端
- 基础设施：PostgreSQL 54329（math_arena、research_vnext）、54330（teacher_platform、ppt_studio_v2）、Redis 6379、Valkey 6380、MinIO 9000/9002

## 1. 基础设施

```bash
docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml ps
```

若本机已有兼容容器在跑，**复用它**，不要在同一端口再起一套。当前仓库不随代码分发运行期数据库。

## 2. 依赖（lockfile 是唯一可复现来源）

```bash
cd services/api && uv sync --frozen --python 3.12
cd ../teacher-platform && uv sync --frozen --python 3.12
cd ../ppt-studio-v2 && uv sync --frozen --python 3.12
cd ../ppt-presenton && uv sync --frozen --python 3.12
cd ../research-vnext && uv sync --frozen --python 3.12 --group dev

cd ../../frontend && pnpm install --frozen-lockfile
```

- 科研的 Docling parser 是**可选隔离子进程**，不在核心 lock 内；需要时单独建 `.parser-venv`。
- 不要用 `pip install -r` 混合安装；依赖版本以 `uv.lock` 为准。

## 3. 环境变量契约

根 `.env` **只对 API 直接生效**；8100/8200/8300 读各自目录的 `.env`。复制各自的 `.env.example` 并填值。

| 服务 | 读取位置 | 关键映射 / 必填 |
|---|---|---|
| API 8000 | 仓库根 `.env` | `DATABASE_URL`（54329/math_arena）、`REDIS_URL`、`JWT_SECRET`、`STORAGE_*`、模型 Key、`CORS_ORIGINS` |
| Teacher 8100 | `services/teacher-platform/.env` | `DATABASE_URL` ← `TEACHER_DATABASE_URL`（54330/teacher_platform）、`VALKEY_URL` ← `TEACHER_REDIS_URL`（6380）、`MINIO_ENDPOINT` ← `TEACHER_STORAGE_ENDPOINT_URL`（9002）、`MINIO_ACCESS_KEY/SECRET_KEY`、`JWT_SECRET`、`API8000_BASE_URL`、`PPT_STUDIO_BASE_URL`、`PPT_STUDIO_INTERNAL_TOKEN`、`PRESENTON_BASE_URL`、`PRESENTON_SERVICE_TOKEN`、`LLM_*` |
| PPT 8200 | `services/ppt-studio-v2/.env` | `DATABASE_URL` ← `PPT_STUDIO_DATABASE_URL`（54330/ppt_studio_v2）、`VALKEY_URL`、`JWT_SECRET`、`INTERNAL_TOKEN`、`PRESENTON_*`、`ARTIFACT_ROOT` |
| Research 8300 | `services/research-vnext/.env` | `RESEARCH_DATABASE_URL`、`RESEARCH_DB_SCHEMA=rv8300`、`RESEARCH_ENV`、`RESEARCH_GATEWAY_HMAC_SECRET`（与 API 同值）、`RESEARCH_LLM_*`、`RESEARCH_S3_*`、`RESEARCH_VALKEY_URL` |
| Frontend 5176 | `frontend/.env` | `PORT`、`VITE_API_PROXY_TARGET`、`VITE_TEACHER_API_PROXY_TARGET`、`VITE_PPT_STUDIO_API_PROXY_TARGET` |

> **不要 `source .env`**：根 `.env` 里有未加引号的 JSON 值（如 `XINGCHEN_FLOW_IDS`），bash 会把它当命令执行。用 dotenv 解析器或显式 `export KEY=value`。

## 4. 迁移（先迁移再启动）

```bash
cd services/api && uv run alembic upgrade head          # head: tel_001_two_end_link
cd ../teacher-platform && uv run alembic upgrade head   # head: trial_002_grading_workbench
cd ../ppt-studio-v2 && uv run alembic upgrade head      # head: 0002_r21_pages_artifacts
cd ../research-vnext && uv run alembic upgrade head     # head: 0019_rv18_terminology
```

数据库必须先存在；迁移不建库。不要用根 `.env` 的 `DATABASE_URL` 去跑教师迁移，否则可能打到 54329 学生库。

## 5. 启动（canonical ports）

```bash
# API（Windows 必须走 run_server.py；它设置 SelectorEventLoop）
cd services/api && uv run python run_server.py

# Teacher API + worker
cd services/teacher-platform && uv run uvicorn main:app --host 127.0.0.1 --port 8100
cd services/teacher-platform && uv run taskiq worker app.tasks.broker:broker

# PPT API + worker + Presenton
cd services/ppt-studio-v2 && uv run uvicorn main:app --host 127.0.0.1 --port 8200
cd services/ppt-studio-v2 && uv run python worker.py
cd services/ppt-presenton && uv run uvicorn presenton_adapter.app:app --host 127.0.0.1 --port 8201

# Research
cd services/research-vnext && $env:PYTHONPATH="."; uv run uvicorn research_vnext.core.api.app:app --host 127.0.0.1 --port 8300

# Frontend
cd frontend && pnpm dev
```

## 6. 健康检查

```bash
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/health/models
curl http://127.0.0.1:8100/healthz
curl http://127.0.0.1:8200/healthz
curl http://127.0.0.1:8201/healthz
curl http://127.0.0.1:8300/healthz
```

## 7. 端口被旧 checkout 占用时

若 8000/8200/8201/8300/5176 被另一份工作副本占用，不要杀未知进程；用备用端口：

| 服务 | 备用 |
|---|---|
| API | 8010（`API_PORT=8010`） |
| PPT | 8210（`--port 8210`） |
| Presenton | 8211（`--port 8211`） |
| Research | 8310（`--port 8310`，API 设 `RESEARCH_VNEXT_BASE_URL=http://127.0.0.1:8310`） |
| Frontend | 5177（`PORT=5177`，三个 `VITE_*_PROXY_TARGET` 同步改） |

API 与 Research 的 `RESEARCH_GATEWAY_HMAC_SECRET` 必须完全一致，否则科研网关全部 401。

## 8. 常见坑

- 教师端 `taskiq` 固定 **0.12.6**：0.13 移除了 `taskiq.compat.model_dump`，`taskiq-redis 1.1.2` 会崩。
- 科研启动要求 LLM 凭据；使用方舟模型时设置 `RESEARCH_LLM_ACCOUNT` 与 `RESEARCH_LLM_ACCOUNT_MODELS`（或按服务文档配置）。
- `tools/seed_demo_accounts.py --profile local` 的 math DB 指向 54330，而 API 写 54329；不要盲跑。最小演示数据用 `services/api/scripts/seed_m3_demo.py`。
- 前端不在根 pnpm workspace：必须 `cd frontend`；根 `pnpm dev` 不会启动 5176。
- 生成物 `frontend/dist`、测试缓存、`.env` 不要提交。
