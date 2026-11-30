# LIVE / LEGACY REGISTER

> 目的：防止下一次代码审计把**仍在生产链路里的兼容代码**误判为死代码。
>
> 判定死代码的依据只能是：入口、路由、import、运行时消费者、测试链路。
> 文件名或注释里的 `legacy` / `frozen` / `v1` / `v2` **不是删除依据**。

## 状态定义

| 状态 | 含义 | 处置 |
|---|---|---|
| LIVE | 当前产品主路径 | 正常修改，按常规门禁验证 |
| LIVE COMPAT | 仍被旧深链/兼容入口/迁移流程使用 | 不新增功能；删除前必须先有替代与 parity 证据 |
| LIVE LIMITED | 仅被某一条窄链路使用 | 冻结扩展；替代完成前禁止删除 |
| TEST / HARNESS | 只被测试或 harness 使用 | 跟随对应测试存续 |
| DEAD | 无入口、无 import、无消费者、无测试价值 | 在清理分支中原子删除 |

## 当前登记

| 模块 | 状态 | 入口 / 消费者 | 为什么容易被误判 | 退役条件 |
|---|---|---|---|---|
| `frontend/src/pages/teacher-v3/SlidesView.vue` | **LIVE COMPAT** | `/teacher-v3/slides?editor=legacy`；`/teacher-v3/slides?...&mode=vnext`；`ImmersivePrepSurface` 自动进课件；唯一使用 `features/ppt-studio-v2` 的预览/恢复链 | 被 `LEGACY/FROZEN` 注释包围；默认路由会重定向，容易误以为整页已死 | 把 `mode=vnext` 自动进课件迁到 `/teacher-v3/prep/w/:sessionId/ppt`（`DeckPane`），并验证绘制/元素编辑/8200 预览恢复 parity |
| `frontend/src/features/ppt-studio-v2/**` | **LIVE COMPAT** | `SlidesView` 的 8200 预览、恢复、下载 | 名字带 V2，边界测试又写着“禁止 import SlidesView” | 随 `SlidesView` 一起退役；或先把预览/恢复能力迁入 `DeckPane` |
| `frontend/src/features/teacher-prep-v2/**` | **LIVE** | `/teacher-v3/prep/session/:sessionId`；harness `/teacher-v3/prep-immersive` | 目录名带 `v2`，与 `teacher-prep-center` 并存；部分注释写“旧 surface” | 只在替代 surface 完全接管 `/prep/session/:id` 后退役。2026-10-23 已删除 15 个死组件；余下 10 个卡片组件是 live 闭包 |
| `frontend/src/router/slidesCompat.ts`、`SlidesCompatRedirect.vue` | **LIVE COMPAT** | 旧 `/teacher-v3/slides` 深链；默认重定向；`mode=vnext` 闸门 | 注释称“旧/冻结路由” | 旧深链和自动进课件迁移完成后，随 `SlidesView` 一起删 |
| `frontend/src/pages/teacher-v3/prep/legacyKernelBridge.ts`、`legacyArtifactAdapter.ts` | **LIVE COMPAT** | `SlidesView`、自动进课件、旧会话读取 | 文件名带 `legacy` | 随 `SlidesView` 退役；先迁移 8100 session/spec 适配 |
| `frontend/src/pages/teacher-v3/SlideCanvasV3.vue`、`types/teacherV3.ts`、`api/teacherV3.ts` | **LIVE** | `SlidesView`、绘图工作台、`ButlerPanel`、PPT/Plan 兼容方法 | 名字带 V3/legacy，旧文档称 FROZEN | 随 `SlidesView` 的替代编辑器一起迁移 |
| `services/teacher-platform/app/export/pptx_engine.py` | **LIVE LIMITED** | PPT V2 导出仍调用其 ellipse 几何渲染（`math_figures`） | `AGENTS.md` 标为 LEGACY/FROZEN | 把 ellipse 渲染迁入 `specs/math_figures.py` 并验证含 ellipse 的真实 deck 导出后删除 |
| `services/teacher-platform/app/domains/generation/`、`contents/` | **LIVE COMPAT** | 旧 `/teacher-v3/slides` 生成/Deck/Plan 路由；`SlidesView` | 位于旧域、被 V2 边界测试列为禁止 import | 随 `SlidesView` 退役；先迁移 deck/plan 编辑与课堂保存 |
| `services/api/app/gateway/auth_router.py` | **LIVE COMPAT** | 前端 `/auth/me`、`/auth/role/switch`；约 30 个测试/10 个脚本使用旧登录夹具 | 与统一 identity router 并存 | 把 `/me`、`/role/switch` 迁入 identity，迁移测试/脚本后删除 |
| `services/api/app/gateway/v1_compat_router.py` | **LIVE COMPAT** | 学生错题本、资料上传、`student_kb_router` | 名字带 v1 | 迁移三个消费者后删除 |
| `services/api` M3 teacher domain | **LIVE** | 教师 v3 页面 `api8000.ts`、8100 `api8000` adapter、教师业务测试 | 名字带 M3，易被当成旧版本 | 只随教师端统一 API 迁移退役，不能按目录名删 |
| `services/research-vnext` `/api/research-v1` | **LIVE COMPAT** | 8000 网关双前缀、契约测试、5 个脚本 | 名字带 v1 | 完成 v1 客户端迁移并更新网关契约后删除 |
| `services/api/app/skills/socratic_solver/guided_v4/`（engine/state/budget/dialogue/verification/jobs/belief） | **LIVE COMPAT** | 既有 `TutorSession.plan.engine=guided_v4` 会话；`TEACHING_AGENT_ENABLED=0` + `GUIDED_ENGINE_V4=1` 的显式回归 | 目录名带 v4，且仍能接收新会话，容易被误当成当前推荐路线 | 旧会话迁移完成 + 新引擎 parity 证据 + `docs/architecture/GUIDED-SOLVING-ROUTES.md` 更新；不得按目录名直接删除 |
| `services/api/app/skills/socratic_solver/guided_v4/knowledge.py`、`long_output.py`、`__init__.py` | **LIVE（TA 共享）** | `teaching_agent/tools.py` 的 RAG、`teaching_agent/engine.py` 的 JSON/长输出解析、`teaching_agent/knowledge_card.py` 的知识回溯 | 位于 `guided_v4/` 目录，容易被误认为随旧引擎一起退役 | 只有 TA 完成自有替代并验证后才可迁移；**禁止随 guided_v4 旧会话退役一并删除** |
| `services/api/app/skills/socratic_solver/main.py` V2/V3 policy 分支 | **LIVE COMPAT** | 无 `plan.engine` 标记的历史会话；旧 reading/policy 路径 | 文件没有 legacy 字样，容易被当成新引擎入口 | 历史会话全部迁移到 `teaching_agent_v1` 后，按 `GUIDED-SOLVING-ROUTES.md` 退役；不得新增教学能力 |
| `frontend/src/components/chat/SocraticCompleteCard.vue` 的 `guided_v4` 分支 | **LIVE COMPAT** | 历史消息回显旧 v4 完成卡 | 组件同时承载 TA 卡，容易把旧分支当当前实现 | 历史 v4 消息回放兼容需求消失后删除该分支 |

## 退役协议

1. 先找入口：路由、import、动态 import、运行时消费者、测试/harness。
2. 先做替代：新入口必须覆盖旧入口的真实行为，并留下 parity 证据。
3. 更新本登记与 `AGENTS.md` 的状态，不要只改注释。
4. 跑对应门禁：前端 `typecheck`、全量单测、`build`、Playwright 收集；后端对应测试与真实产物验证。
5. 在清理分支中原子提交；数据库表/迁移另行审批，不在代码删除里顺手 drop。

## 快速验证

```bash
cd frontend && pnpm typecheck && pnpm test:run && pnpm build && pnpm exec playwright test --list
cd services/teacher-platform && uv run pytest tests/contract/test_ppt_v2_boundary.py -q
```
