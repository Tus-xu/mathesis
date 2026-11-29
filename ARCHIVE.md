# ARCHIVE：学生端单 Agent / 旧编排层清退研究（P5）

- 冻结日期：2026-11-29
- 状态：**FROZEN / 只读研究归档**，不再继续开发
- 分支：`spike/legacy-orchestration-retirement`
- 基线：`main@8f79bc5`（PR #1 合并点）；其上 7 个研究提交
- 归档 tag：`archive/student-agent-p5-20261129`
- 归档 bundle：`D:\mathesis-p5-archive-20261129.bundle`
- 对应主仓库：已 revert 回 `32ec671`（本次会话前），详见主仓库 revert commit

## 研究内容（提交顺序）
| Commit | 内容 |
|---|---|
| `777995d` | engine matrix、旧编排层清退分析、知识网关地盘分析、架构边界测试 |
| `6e1e9d8` | 删除旧编排层（precheck/IntentRouter/agent_router legacy 分支） |
| `1d248b5` | 旧测试迁移/退休（25 文件） |
| `d7d274f` | 补齐 platform.open_page / video.recommend / tutor 动作上下文；工具卡片/动作投影修复 |
| `0bc74e0` | P5 语义：学生恒 student_agent；格式化 |
| `399094d` | catalog 断言同步 |
| `e64bbbc` | 用户实测修复：附件可见性、citation、页面跳转、Agent 气泡样式 |

## 验证记录
- 后端全量：**2692 passed / 24 skipped / 1 failed**；唯一失败 `test_corpus_integrity_known_bad_baseline` 为既有开发库语料基线漂移（docs=1 vs 22），非代码回归。
- `pytest --collect-only`：2717 collected，0 errors。
- `ruff check .` 通过；`black --check .` 通过（521 files）。
- 真实运行烟测：删除旧编排后 API 正常启动，真实模型对话成功。
- 用户实测验修复：知识库引用恢复【1】；附件长对话可读；`打开错题本` 产出真实 `🚀 错题本` action 并可跳转 `/errors`；普通 Agent 气泡恢复窄版排版。

## 已知限制
- `test_corpus_integrity` 依赖开发库语料，需 `--noconftest` 单独跑。
- 视频推荐真实 B 站链路未做 E2E（单测 fake 覆盖转发逻辑）。
- 旧编排层 12 类测试已随层删除；旧行为不再有测试。
- 历史 legacy 会话在 P5 语义下由 student_agent 接管。
- worktree 的 `frontend/node_modules` 是 junction 到主仓库，移动/删除主仓库前需重建。

## 如何恢复研究环境
```powershell
# 切到归档 tag（worktree 已在此分支）
cd D:\mathesis-legacy-retire
git switch --detach archive/student-agent-p5-20261129

# 启动后端（用主仓库 .env / venv）
# 新建临时 launcher 读取 D:\zxsy-math-arena\.env 后设置 API_PORT=8000 运行 services/api/run_server.py
# 启动前端
cd D:\mathesis-legacy-retire\frontend
pnpm dev --port 5177 --strictPort
```

## 冻结纪律
- 不在此 worktree 继续开发、不合并到 main、不 push 业务分支。
- 如需继续研究：从归档 tag 新建分支，并重新走设计与测试门禁。
