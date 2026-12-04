# 教师端备课中心第二轮改造设计

日期：2026-12-04
基线：`main@4958eb6`
分支：`feat/teacher-prep-round2`
状态：方案 A 已获用户批准，进入实施

## 1. 意图与目标

教师端上一轮已经打通“教材 → 蓝图 → PPT/教案 → 绘图插入”的主链路，但仍有三类缺口：

1. Studio 共创 PPT 时，绘图只能直接改当前页，不能先作为图片附件进入对话；教师无法用自然语言指定“插到第几页/哪个环节”，Agent 也没有真实的 deck 插入动作。
2. 立体几何、构图导演的插入链路不完整；手写公式是后端空壳。三个模式在页面上看起来“不可用”。
3. 教案没有图片模型；PPT 里的图无法进入教案，导出 PDF/DOCX 也无法带图。教师题库与学生端高考真题底座仍是两套体系。

本轮目标：

- Studio：绘图 → PNG 附件进入 composer → 教师描述目标页 → 发送 → Agent 实际插入目标页。
- PPT 编辑器：保留“插入当前页”，但修复覆盖旧资产、不可重开、部分模式无输出。
- 教案：新增按教学环节锚定的 fig​​ures；图片不进过程表单元格，PDF/DOCX 稳定分页。
- 题库：教师端只读接入学生端高考真题题库，按需引用/快照到教师组卷，不建第二套全量库。
- 修复上一轮遗留的导出旧错误、deck 重复/填充页；手绘图只做函数图窄结构化，其余保持 PNG。

## 2. 非目标

- 不实现页内任意坐标拖放。目标定位只支持“第 N 页 / 教学环节 / 标题”，落点是 slide 的图形槽。
- 不把自由手绘、立体几何、构图导演伪装成参数化数学对象。
- 不跨库直读 `math_arena`；不复制 980 道高考真题到 teacher-platform。
- 不让教师端直接操作 `pending_qa` 题目；不改变学生可见范围。
- 不重写整个 deck/lesson plan 生成器；只加 additive 字段和确定性后处理。

## 3. 事实与约束

- `ChatComposer` 在 Studio 已是 chatMode，附件容器和发送链路可用；`pptedit` 是 pageMode，隐藏附件，保持直插。
- `useDrawingInsert` 当前只接 `image`/`formula`；`insertDeckDrawing` 用 `assets:[new]` 覆盖，必须改为追加。
- `HandMode` 只上报笔画数量；后端 `domains/draw/router.py` 是 `dependency_missing` 桩。
- `GeometryDirector` 预览可用，插入载荷是 `geometry`，被插入桥拒绝。
- 教案 schema `extra="forbid"`，无 figures；唯一图片是板书 `math_object` 的服务端参数图。
- 学生题库在 main：`question_bank` + `/api/v1/questions`；教师题库在 8100 的 `quiz_questions`。两者不共享 DB。
- 现有资产：deck 用 `teacher-assets`，聊天附件用 `teacher-photos/originals/{actor}/...`；不能混桶，插入时必须复制/登记。

## 4. 方案（已选）

### 4.1 Studio 绘图 → 对话附件 → Agent 插入

采用“附件 + 确定性插入”方案：

```
[DrawBoard] 插入
  → 统一 toPngFile（image/formula/functionPlot/geometry/director）
  → addFiles(PNG) 到 ChatComposer（source='drawing'）
  → 教师输入“插到第 3 页例题下方”并发送
  → POST /prep/conversations/{sid}/drawing-insert
  → 服务端校验附件归属/大小、解析目标页
  → 复制附件字节到 teacher-assets，登记 TEACHER_UPLOAD asset
  → deck patch: set_slide.assets = 原 assets + new（不覆盖）
  → 追加 user 消息 + assistant“已插入第 3 页”
  → 不触发 blueprint revision
```

- 目标解析由确定代码完成：优先 `第 N 页`；其次 slide 标题/教学环节模糊匹配；无法唯一确定时只回问“请说明第几页”，不写库。
- 公式在 Studio 作为 PNG 附件发送，同时携带 `latex` 元数据；Agent 插入时以图片落 deck，避免公式渲染差异。编辑器直插仍走可编辑 formula element。
- 幂等：使用发送消息的 idempotency key；重复请求返回同一结果；`expected_revision` 冲突先刷新再重试一次。
- 附件仍由现有上传通道进入 `teacher-photos`；服务端负责复制到 `teacher-assets`，前端不重复上传。

### 4.2 PPT 编辑器直插

- `useDrawingInsert` 改为“追加 assets + 保留旧资产”；已有资产时提示但不覆盖。
- `FxMode`、`GeometryDirector` 增加 PNG snapshot；`GeomMode` 已是 image；`HandMode` 捕获画布 PNG。
- 手写公式：不新增 OCR sidecar。编辑器直插优先作为 PNG；若已有 LaTeX 候选（后续视觉识别可用）再插入 formula element。没有识别服务时显示诚实提示，不伪造“识别成功”。
- `DeckPane` 传 `reopen` 所需元数据；至少支持 formula 重开，图片重开作为后续。
- 修复 DrawBoard 先关闭再异步插入导致失败丢画布：插入成功后才 close；失败保留画布和可重试按钮。

### 4.3 教案图片

采用“spec 级 figures，按 stage 锚定，图带在过程表之外”：

```json
{
  "figures": [{
    "asset_id": "...",
    "object_key": "teacher-assets/lesson-plans/<sid>/<sha>.png",
    "sha256": "...",
    "width": 1280,
    "height": 960,
    "caption": "对应 PPT 第 3 页：单位圆与正弦线",
    "anchor_stage": "introduction",
    "order": 10,
    "source_slide_id": "slide-02",
    "source_page_no": 3
  }]
}
```

- `LessonPlanSpec` 加 optional `figures`（默认空；旧 body 兼容），不新建表。
- 图片字节复制到教案自己的对象前缀；不直接依赖 deck asset id，避免 deck 删除后教案图丢失。
- 教案编辑器在“教学过程”表后渲染图带；每张图最大宽度约束、图注、按 stage 分组。
- PDF/DOCX：图片不进表格单元格；图+图注 `KeepTogether`/`keep_with_next`；按比例算高，缺失资产跳过并 warning。
- 来源：
  - 新插入的绘图在 deck 插入成功后，同步追加到当前教案 figures（锚定 slide 对应的 stage）。
  - 教案编辑器提供“从 PPT 同步图片”真实按钮，扫描当前 deck 页资产，幂等追加缺失项；用于已有图片。
- 不做 stage 单元格内联（B），不做纯文末图集（C）；大图/多图可降级到过程表后的独立图区，不破坏表格。

### 4.4 题库接入

采用“8100 只读代理 8000”：

- `GET /api/teacher-v3/bank/real-exams`：代理 `/api/v1/questions`，筛选 q/year/difficulty/kp/q_type，列表返回脱敏字段。
- `GET /api/teacher-v3/bank/real-exams/{id}`：代理详情，返回 options/answer/analysis。
- 教师 JWT 透传；不直连 `math_arena`，不使用服务账号。
- 题库页增加“高考真题”来源；可加入专题夹/组卷时做**按需快照**到 `quiz_questions`（source 保留 `gaokao-bench:<id>`），不预复制 980 题。
- `pending_qa` 不暴露；图片题先只读展示，发布到 8000 前沿用现有图片题限制，后续单独接入。
- 需先保证教师栈 8000 与含 980 题的库一致；若为空，前端显示诚实空态，不伪造题目。

### 4.5 上一轮未完成项

- 导出：轮询瞬时错误退避重试；slot 保存 jobId/revision；重开/重试按 jobId 续轮询；retry 先 abort 旧 controller；后端 job result 合并。
- deck 去重：按归一化题干跳过“已由教学流程成页”的例题重复；跨页同 type+题干/标题相似合并；页数下限每桶最多 1 页且要求 ≥3 条新事实。
- 手绘结构化：只做 functionPlot 的窄转换（linear/quadratic/trig 等），freehand/geometry 保持 PNG；不承诺任意手绘 math_object。

## 5. 失败与恢复

- 附件上传失败：保留本地 File 与附件 chip，可重试；不进 deck。
- 目标解析失败：只回问，不写库；草稿和附件保留。
- 409：刷新 deck revision，按 slide id 重新定位，最多重试一次；不重复追加资产。
- MinIO 不可用：deck 插入失败显式提示，聊天消息保留，可重试。
- 教案导出缺图：跳过该图并记 warning，不破坏文档分页；UI 显示占位。
- 题库 8000 不可用：教师端显示错误/空态，不退回旧数据冒充新库。

## 6. 验收

- 代码：前端 typecheck/build；后端单测全量；新增 drawing-insert/lesson-plan figures/bank proxy 测试；Black 26.10.1。
- 真实链路：Studio 绘图→附件→描述第 3 页→发送→deck 第 3 页出现图且旧资产保留；编辑器直插；教案图带预览/PDF/DOCX 可打开；题库列表/详情/快照组卷。
- 视觉：1440/1280/800；附件 chip、目标页确认、教案图带、题库页；无文字溢出/遮挡/空白假成功。
- 证据：截图、真实产物、验收报告；最后写一份可逐步照做的演示路径稿。
