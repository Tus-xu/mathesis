# 练题中心 · 高考真题题库接入复核（2026-12-04）

## 结论

题库**代码链路早就有**（`practice/start` special → `question_supply` → `question_bank`），但
导入的 901 道 student 真题 `kp_codes` 全为空，导致按章节的练题检索实际命中 0：

- `practice/kp-catalog`：0 个有真题的章节；
- `practice/start` special：题库探测 0 行，只能走 AI 生成；
- 今日推荐 / 模考的题库优先同样受空 `kp_codes` 影响。

## 修复

新增 `services/api/scripts/backfill_question_bank_kp.py`：从 `knowledge_points` 章节名建
“主题词 → KP code”索引，对题干做确定性关键词回填（具体词优先，宽泛词只映射明确章节），
只填空 `kp_codes`，标注 `kp_source=keyword_backfill_v1`，可 `--reset-keyword-backfill` 重跑。

```powershell
cd services/api
.venv/Scripts/python.exe scripts/backfill_question_bank_kp.py --reset-keyword-backfill
```

## 复核结果

| 项 | 修复前 | 修复后 |
|---|---:|---:|
| student 真题有 `kp_codes` | 0 / 901 | 532 / 901 |
| `practice/kp-catalog` 有题章节 | 0 | 36 |
| special「双曲线及其标准方程」count=5 | 0 真题，AI 补 | **5 真题 / 0 AI** |
| 真题来源样例 | — | 2015新课标Ⅱ、2023全国甲卷（理）、2014新课标Ⅰ、2013新课标Ⅰ、2017新课标Ⅱ |

真实接口返回（登录学生后）：

```text
catalog 36
start code=0 bank=5 ai=0
items: 2015新课标Ⅱ Math II (blank), 2023全国甲卷（理科）(choice), ...
```

## 视觉证据

真实浏览器（1440×900，学生 13800001001，Playwright 驱动）：

- `practice-bank-2026-12-04/practice-home.png`：练题中心首页；
- `practice-bank-2026-12-04/practice-kp-catalog.png`：章节下拉显示「真题 N」计数（集合 57、函数基本性质 114、双曲线及其标准方程 44…），console 0 error；
- `practice-bank-2026-12-04/result.json`：抓取到的有题章节列表与 `errors: []`；
- 驱动脚本：`frontend/e2e/practice-bank-shot.mjs`。

## 已知限制

- 369 道题没有被关键词命中，`kp_codes` 仍为空；它们不会出现在按章节的练题目录中。
- 回填是**章节级粗标**，不是 LLM 精标；同一题可能映射到 1–5 个相近章节，未做人工抽样精标。
- 79 道 GAOKAO-MM 带图题仍是 `pending_qa`，学生端不可见。
