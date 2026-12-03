# 高考真题题库地基（Question Bank Foundation）

> 这是学生端「举一反三」与课堂练习的真实真题来源，不是 mock 数据。
>
> 代码入口：`services/api/app/models/question_bank.py`、`scripts/import_gaokao_*.py`。
> 题库只读展示/练习；不参与知识库（`chunks` / `knowledge_points` / RAG）写入。

## 1. 数据源与许可证

| 数据集 | 仓库 | 许可证 | 固定 commit | 内容 |
|---|---|---|---|---|
| GAOKAO-Bench | https://github.com/OpenLMLab/GAOKAO-Bench | Apache-2.0 | `6dbb24f8d8439041e5431c4c184a582182a6ce9c` | 2010–2022 数学客观题、填空题、解答题 |
| GAOKAO-Bench-Updates | https://github.com/OpenLMLab/GAOKAO-Bench-Updates | 随上游 GAOKAO-Bench（Apache-2.0；仓库本身无独立 LICENSE 文件） | `a606c88ab6039f9282d5135c767e13bc0ec99079` | 2023/2024 数学选择题 |
| GAOKAO-MM | https://github.com/OpenMOSS/GAOKAO-MM | Apache-2.0 | `76d5193c89655192d053dcf86ead743e0423ec95` | 2010–2023 带图数学选择题（142 张原图） |

使用限制：

- 仅用于本项目（非商业）教学与研究；再分发须保留各数据集 LICENSE 与 attribution。
- 原始数据集**不进入 Git**，只保留本说明与导入脚本。
- 题目图片以 data URI 存 `question_bank.image`（JSONB 数组），不依赖静态文件服务。

## 2. 拉取与导入（可复现）

```powershell
cd services/api
.venv/Scripts/python.exe scripts/fetch_gaokao_datasets.py
.venv/Scripts/python.exe scripts/import_gaokao_bench.py
.venv/Scripts/python.exe scripts/import_gaokao_multichoice.py
.venv/Scripts/python.exe scripts/import_gaokao_mm.py
```

- `fetch_gaokao_datasets.py` 默认克隆到 `D:/知识库/` 与 `D:/AI对话/_math_question_banks/`，与导入脚本路径一致；已存在则跳过。
- 全部导入按 `stem_hash` 幂等，可重复执行。
- 导入前需 `alembic upgrade head`（`question_bank` 表）并配置 `DATABASE_URL`。

## 3. 当前入库事实（2026-12-04，隔离库 `math_arena_journey`）

| 指标 | 数量 |
|---|---:|
| 总题数 | 980 |
| `scope=student`（学生可见） | 901 |
| `scope=pending_qa`（带图，待质检） | 79 |
| 选择题 / 填空题 / 解答题 | 589 / 164 / 227 |
| 带图题（`jsonb_array_length(image) > 0`） | 79（全部 pending_qa） |

`pending_qa` 是质量闸门：GAOKAO-MM 带图题只有抽样答案正确率 ≥97%、且图片题干/选项与答案一致后，才允许批量放行 `scope=student`。当前学生端「举一反三」只从 `scope=student` 的选择题中检索，因此不会命中未质检图片题。

## 4. 学生端使用方式

- 入口：`services/api/app/gateway/journey_practice_router.py` 的 `_find_real_exam_variant()`。
- 策略：先按当前题目知识点/题干关键词检索题库；命中则直接作为变式（真实真题 + 官方答案 + 解析 + 图片），未命中才调用生成式变式。
- 返回字段：`question_text`、`options`、`answer`、`answer_analysis`、`source_label`、`image`、`verified`。
- 判分只认题库官方答案；生成式变式必须通过答案校验门禁后才允许展示。

## 5. 已知边界

- `pending_qa` 图片题尚未人工/抽样质检，学生端不可见。
- 题库知识点标注（`kp_source`）仍为 `pending`，检索依赖题干关键词与知识点名称匹配；批量打标属于后续工作。
- 题库不含 2025 及以后真题；新增年份按同一导入管线扩展。
