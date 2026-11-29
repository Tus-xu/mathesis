# socratic_solver 委托边界笔记（P0）

- 事件纪律（`skills/socratic_solver/main.py:20-21`）：yield `status/token/card/figure/_result_meta/error`，**禁 yield `meta/citation/badge/done`**；`_result_meta` 每次 run 只在最后发一次。
- 流内 DB 提交点：`main.py:554, 587, 8962, 8989, 9004` —— `await ctx.db.commit()`。
- 结论：`tutor.continue` 委托时沿用 `ctx.db`（请求会话），复现今日行为；orchestrator **不得**再对该会话额外 commit。包装层只收集 `card/figure/action/status`，丢弃 `_result_meta`（由 orchestrator 聚合后自行发一次；或透传后由 `_reply_events` 覆盖处理）。
- 待验证（P2）：委托时若外层处于 stop/断连，socratic 的 commit 与 `_reply_events` 的 stopped 落库是否冲突 → 需要断连集成测试。
