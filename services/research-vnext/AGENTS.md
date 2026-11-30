# Research vnext（科研端服务）规则

本目录规则在仓库根 `AGENTS.md` 之上生效。先读根规则，再读本文件。

## 共享知识地基（必读）

- 全平台知识库 + 知识图谱位于 `math_arena` PostgreSQL（学生/通用 API 1024 维）；架构见 `docs/architecture/KNOWLEDGE-FOUNDATION.md`，快照见 `foundation/knowledge/README.md`。
- 科研端请求必须经 **8000 网关**（`/api/research-vnext/*` → 8000 → 8300）；禁止直连 8300 或自造 `X-Research-Access-*` 签名头。
- **8300 当前没有 pgvector / embedding 列**，不得自行新建向量索引或写入学生端/教师端 embedding 索引；需要共享知识检索时通过 8000 网关的现有能力接入，并保留 evidence/citation。
- 任何科研结论、引用、公式说明必须可回溯；禁止伪造 citation 或把检索失败伪装成“没有资料”。

## 边界

- 本服务新代码遵循科研端 Product Contract / BACKEND-CONTRACT；不得复制学生端/教师端 Agent UI。
- 任何“知识库/知识图谱已接入”的声明必须附真实接口、citation、测试证据，不接受 mock。
