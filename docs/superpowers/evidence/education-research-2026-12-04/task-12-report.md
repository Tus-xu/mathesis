# Task 12 Report · 教育科研 UI 收口（去 demo 文案 + 新建快照 + 保存为发现）

- **Status**: FINAL COMPLETE
- **Branch**: `feat/education-research`
- **Worktree**: `D:/zxsy-math-arena-edu`
- **Commit**: `d24624e feat(education): create snapshots and save findings from UI, remove demo labels`
- **Scope**: `frontend/src/features/research-workspace/education/{DatasetView,AnalysisView,EducationSidebar,EducationOverview}.vue` + `frontend/test/research-workspace/education-task12.test.ts`。未改后端、未改 `.env`、未触碰 Task 11 的 `agent/`、`e2e/`、`vite.demo.config.js`。

---

## 1. 变更内容

### A. 移除演示 / 模拟 / 非生产 UI 文案

| 文件 | 原文案 | 新文案 |
|---|---|---|
| `EducationSidebar.vue` | `演示样本（非生产）` | `学生端匿名快照` |
| `EducationOverview.vue` | `演示样本（非生产数据）` | `学生端匿名聚合快照` |
| `DatasetView.vue` | `数据来源：演示样本（非生产数据）` | `数据来源：学生端匿名聚合` |

后端 `source=demo_fixture` 未改动；来源事实保留在 DB / 文档，UI 只显示中性匿名来源。全目录 grep 已无 `演示|模拟|非生产`。

### B. `DatasetView` · 新建快照

- 头部新增「新建快照」按钮；两个空态（`store.insufficient` / `!current`）均新增「新建快照」入口。
- 内联模态表单（`role="dialog"`）：名称默认「2026 秋季学情快照」，开始 / 结束日期默认 `2026-09-01` / `2026-11-30`，年级可选。
- 提交只发 `name / window_start / window_end / grade?`，不带任何聚合字段；调用 `store.createDataset(projectId, input)`。
- 成功：`store.loadDatasets(projectId)` 重拉真实列表 → 若返回快照 `status === 'ready'` 则 `selectDataset(created.id)` → 关闭表单。
- 失败：表单内就地显示 `store.error.message` 并清空全局 `store.error`，保留数据集现场，不切整页错误卡。
- 前端校验：名称必填、日期必填、结束日期不得早于开始日期；`creating` 期间按钮禁用。

### C. `AnalysisView` · 保存为发现

- 结果头在 `selectedAnalysis` 且 `result.status === 'ok'` 时显示「保存为发现」；`savingFinding` 时禁用并显示「保存中…」。
- 调用 `store.createFinding(projectId, {...})`：
  - `analysis_id`：当前分析 id
  - `title`：`${kindLabel(resultKind)} · ${selectedAnalysisDataset?.name || ''}`
  - `claim`：`result.summary`
  - `evidence`：`[{ dataset_id: analysis.dataset_id, sample_size, kind, summary }]`
  - `applicability`：`${dataset.name} · ${fmtDate(window_start)}—${fmtDate(window_end)}`（复用界面日期格式）
  - `suggestions`：`result.findings`
  - `limitations`：`result.limitations`
- 成功：本地显示「已保存为发现」并 `emit('navigate', 'findings')`；失败：结果卡内就地错误并清空全局错误。
- `insufficient` / 无结果时不渲染该动作。

### D. 测试

新增 `frontend/test/research-workspace/education-task12.test.ts`（9 项）：

1. 教育科研全部 `.vue` 源码扫描，断言不含 `演示|模拟|非生产`；
2. `demo_fixture` 快照在侧栏 / 概览 / 数据集渲染中性来源文案；
3. 头部按钮打开表单，默认值正确；
4. 提交调用 `createDataset` 仅含名称 / 时间窗，无 `aggregates/sample_size/record_count`，随后重拉并选中新快照；
5. 空态新建入口可用；
6. 创建失败表单内报错、保留现场、不切整页错误卡；
7. 保存为发现携带真实字段并导航至 findings；
8. 保存中按钮禁用、不重复提交；
9. insufficient / 无结果隐藏保存动作。

---

## 2. 验证命令与结果

### 聚焦测试

```bash
cd frontend && pnpm vitest run test/research-workspace/education-task12.test.ts
```

```text
✓ test/research-workspace/education-task12.test.ts (9 tests) 500ms
Test Files  1 passed (1)
Tests       9 passed (9)
```

首轮运行 8 passed / 1 failed，唯一失败是测试内用 `import.meta.url` 拼路径在 Vite 变换后报 “The URL must be of scheme file”；改为 `process.cwd()` 后全绿。属于测试环境路径问题，不是产品逻辑失败。

### 全量 research-workspace 套件

```bash
cd frontend && pnpm vitest run test/research-workspace
```

```text
✓ education-store.test.ts          (16)
✓ route-convergence.test.ts         (4)
✓ idempotency-key.test.ts           (5)
✓ result-card-actions.test.ts       (7)
✓ result-math-render.test.ts        (8)
✓ education-agent.test.ts          (11)
✓ education-findings.test.ts       (23)
✓ education-task12.test.ts          (9)
✓ education-workspace.test.ts      (11)
Test Files  9 passed (9)
Tests       94 passed (94)
```

### 类型检查

```bash
cd frontend && pnpm typecheck
```

```text
> vue-tsc --noEmit
```

退出码 0，无输出。

### 文案扫描

```bash
grep -rn "演示\|模拟\|非生产" frontend/src/features/research-workspace/education/
```

退出码 1（无匹配）。

### Git 安全

- 共享 worktree 中有 Task 11 并发改动（`frontend/vite.demo.config.js` 未跟踪）。
- 本任务只 `git add --` 自己的 5 个路径，并用路径限制提交：
  `git commit ... -- <5 paths>`；提交后 `git status` 仅剩 Task 11 的未跟踪文件。
- 提交 `d24624e` 仅含 5 个文件：4 个 education Vue + 1 个测试文件。

---

## 3. 证据文件

- `/D:/zxsy-math-arena-edu/frontend/test/research-workspace/education-task12.test.ts`
- `/D:/zxsy-math-arena-edu/frontend/src/features/research-workspace/education/DatasetView.vue`
- `/D:/zxsy-math-arena-edu/frontend/src/features/research-workspace/education/AnalysisView.vue`
- `/D:/zxsy-math-arena-edu/frontend/src/features/research-workspace/education/EducationSidebar.vue`
- `/D:/zxsy-math-arena-edu/frontend/src/features/research-workspace/education/EducationOverview.vue`

---

## 4. 已知限制 / Concerns

1. **未执行真实浏览器链路**：本任务是 UI 收口与单测，未对 8001/8301 真实运行环境截图验收；`createDataset` / `createFinding` 的真实网络链路需在集成验收时补浏览器证据（任务要求只到 focused tests + suite + typecheck）。
2. **applicability 日期使用 `fmtDate`**：brief 写的是 `${window_start}—${window_end}`，为避免把 ISO 时间戳塞进研究成果，复用了界面 `yyyy-mm-dd` 格式；字段仍来自数据集真实时间窗，未补默认值。
3. **错误处理清空全局 `store.error`**：表单 / 保存失败时把错误复制到局部状态后清空 store 全局 error，以避免整页错误卡覆盖正在编辑的现场；错误信息本身来自 `toRvError`，未吞掉。
4. **后端 demo 回退仍可能产生 `demo_fixture` 快照**：按产品要求 UI 不再标注 demo；若 `settings.education_research_demo_data` 开启，新建快照可能实际是 demo_fixture，但界面只显示「学生端匿名聚合」。这是产品明确选择，provenance 仍在 DB/README。
5. **并发 Task 11**：同一 worktree 中另一 agent 在改 Task 11；本提交已路径隔离，未包含其文件。

---

## 5. Fix Round 1（2026-12-04）

### 5.1 修复 Finding 1 · 证据在 FindingsView 中不可见

- 原因：`AnalysisView` 只写 `dataset_id/sample_size/kind/summary`，而 `FindingsView.evidenceText()` 只读 `analysis_id / metric / value`，导致每张证据都退化为「证据引用」。
- 修复（仅改 `AnalysisView.vue`，未动 `FindingsView.vue`）：证据项同时保留结构化字段，并补 `analysis_id + metric + value`：
  - `{ analysis_id, dataset_id, sample_size, kind, summary, metric: 'sample_size', value: sample_size }`
  - `{ analysis_id, dataset_id, metric: 'dataset', value: dataset.name }`
- 现有渲染器会显示真实分析 id、样本量、数据集名，不再出现通用「证据引用」。

### 5.2 修复 Finding 2 · 不伪造 / 不冒用样本量

- 新增 `saveDataset` computed：**严格**按 `selectedAnalysis.dataset_id` 在 `store.datasets` 中查找，**不再回落到 `currentDataset`**。
- `canSaveFinding` 增加 `!!saveDataset`：数据集解析不到时直接不显示「保存为发现」，不会发送 `sample_size: 0` 或空 `applicability`。
- `saveFinding` 使用 `saveDataset`，`title / evidence / applicability` 全部来自该分析自己的数据集；数据集缺失时函数直接返回。

### 5.3 测试更新

- 更新原保存测试锁定的证据形状为可渲染形状。
- 新增：保存后的证据在 `FindingsView` 中真实渲染（含 `sample_size`、`412`、`dataset`、数据集名，且不含「证据引用」）。
- 新增：分析数据集（历史快照 B，N=900）与当前选中数据集（当前快照 A，N=100）不同时，证据取 B，不取 A。
- 新增：分析自己的数据集无法解析时，保存动作不出现且不调用 `createFinding`。

### 5.4 验证

```bash
cd frontend && pnpm vitest run test/research-workspace/education-task12.test.ts
```

```text
✓ test/research-workspace/education-task12.test.ts (12 tests) 134ms
Test Files  1 passed (1)
Tests       12 passed (12)
```

```bash
cd frontend && pnpm vitest run test/research-workspace
```

```text
✓ education-store.test.ts          (16)
✓ route-convergence.test.ts         (4)
✓ idempotency-key.test.ts           (5)
✓ result-card-actions.test.ts       (7)
✓ result-math-render.test.ts        (8)
✓ education-agent.test.ts          (11)
✓ education-findings.test.ts       (23)
✓ education-task12.test.ts         (12)
✓ education-workspace.test.ts      (11)
Test Files  9 passed (9)
Tests       97 passed (97)
```

```bash
cd frontend && pnpm typecheck
```

```text
> vue-tsc --noEmit
typecheck-exit=0
```

### 5.5 Fix Round 1 Commit

- 路径严格限制：`frontend/src/features/research-workspace/education/AnalysisView.vue` + `frontend/test/research-workspace/education-task12.test.ts`。
- 未改 `FindingsView.vue`、后端、`.env` 或其他 Task 11 文件。

