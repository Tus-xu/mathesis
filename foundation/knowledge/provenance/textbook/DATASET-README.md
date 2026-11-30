# 高中数学教材切片数据集（人教A版2019 · 5 册 · 792 条 · 正文＋图片）

> 真实授权教材切片：教材原文逐字搬运，图片原图已从服务器镜像完整恢复。非生成、非补全、非 PDF 替代。
> 版本：v2 ｜ 生成时间：2026-11-18T00:30:12+08:00 ｜ 生成脚本：[tools/build_dataset.py](tools/build_dataset.py)、[tools/rebuild_from_mirror.py](tools/rebuild_from_mirror.py)

## 0. 一句话说明

把恢复出来的 792 条真实教材切片整理成三种形态，并补齐全部图片：

1. **切片器可直接导入**的批次目录（`batches/`，manifest + chunks.jsonl + images/）
2. **研究分析用**的结构化数据（`all_slices.jsonl` / `sections.csv` / `image_inventory.csv`）
3. **人可读**的按书 Markdown（`books/*.md`，图片引用已指向真实文件）

另外，`mirror/` 是本轮从生产服务器完整恢复的 **AC 切片镜像全量**（27 批 / 11,432 张图），
可作为权威底账与后续扩展的数据源。

## 1. 数据总览

| # | 教材 | batch_id | 切片 | 章节 | 知识点 | 字符数 | 图片文件 | 图片引用 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 1 | 数学必修第一册（人教A版2019） | `20260726-A-bixi1-01` | 145 | 73 | 73 | 185,083 | 124 | 121 |
| 2 | 数学必修第二册（人教A版2019） | `20260729-A-bixi2-01` | 246 | 92 | 92 | 244,572 | 749 | 334 |
| 3 | 数学选择性必修第一册（人教A版2019） | `20260729-A-xbixi1-01` | 145 | 40 | 40 | 163,226 | 670 | 189 |
| 4 | 数学选择性必修第二册（人教A版2019） | `20260729-A-xbixi2-01` | 105 | 32 | 32 | 117,245 | 456 | 108 |
| 5 | 数学选择性必修第三册（人教A版2019） | `20260729-A-xbixi3-01` | 151 | 59 | 59 | 178,801 | 549 | 145 |
| — | **合计** | — | **792** | **296** | **296** | **888,927** | **2548** | **897** |

- 5 册人教A版 2019 学生教材；**897 处图片引用全部命中本地文件（897/897，共 9.9MB）**。
- 全部知识点与 `source/kp_whitelist.csv` 对齐（296/296）。
- 向量：790 条带 1024 维（学生端口径），2 条因正文版本差异无对应向量。
- 镜像全量：`mirror/` 共 27 批 / 4721 条切片 / 11432 张图。

## 2. 目录结构

```text
教材切片数据/
├── README.md                    ← 本文件
├── INDEX.json                   ← 数据集索引（书目/计数/sha256/来源/镜像清单）
├── CHECKSUMS.sha256             ← 精选数据文件校验清单
├── all_slices.jsonl             ← 【研究主数据】792 条切片（正文+图片引用+向量+知识点）
├── sections.csv                 ← 章节级清单（section ↔ chunk 区间 ↔ 知识点 ↔ 图片数）
├── image_inventory.csv          ← 【图片清单】897 条引用 → 本地文件、大小、sha256
├── mirror_inventory.csv         ← 镜像 27 批总账（切片/图片/权利状态/是否精选）
├── batches/                     ← 【切片器格式】5 个批次目录
│   └── <batch_id>/
│       ├── manifest.json        ← 四件套 + 图片/切片计数 + 溯源
│       ├── chunks.jsonl         ← 逐行切片（正文含真实图片引用，无 embedding 字段）
│       └── images/              ← 该批全部原图（合计 2,548 张）
├── books/                       ← 【人读版】按册 Markdown（含真实图片引用）
├── mirror/                      ← 【镜像全量】27 批原始镜像（processed/quarantine/pending/scripts/work）
│   ├── README-恢复说明.md        ← 镜像来源、MD5、权利说明
│   ├── CHECKSUMS.sha256         ← 镜像全量校验清单
│   ├── processed/<23 批>/        ← 授权可用于教学的批次
│   └── quarantine/<4 批>/        ← 教师用书（禁止入库）
├── source/                      ← 来源快照（math_arena 导出 CSV、对账清单、KP 白名单）
└── tools/                       ← 生成与重建脚本
```

## 3. 关键文件字段说明

### 3.1 `all_slices.jsonl`（研究主数据，792 行）

| 字段 | 说明 |
|---|---|
| `slice_id` / `chunk_id` | 切片 UUID；`chunk_id` 为镜像原始 id |
| `book_order` / `book_id` / `book_name` / `volume` | 册序、册代号、书名、卷次 |
| `batch_id` / `publisher` / `edition` | 原切片批次号、出版社、版次 |
| `chunk_index` | 册内顺序（0-based，镜像行序） |
| `section` / `section_display` / `subsection` | 章节标题 |
| `start_line` / `end_line` | 镜像中的行区间锚点 |
| `kp_id` / `kp_code` / `kp_name` | 知识点（如 `MATH-PEP-BIXI1-01CC322413`） |
| `kp_parent_id` / `kp_parent_code` / `kp_parent_name` | 所属册根（DAG 上层） |
| `char_count` / `content_sha256` | 字符数、正文 sha256（与镜像逐条一致） |
| `image_refs` | 正文中的真实图片引用（相对批次目录，如 `images/xxx.jpg`） |
| `content` | 教材原文（Markdown + LaTeX） |
| `embedding_1024` | 1024 维向量（来自 math_arena 语料；2 条为 null） |
| `content_source` / `embedding_source` | 正文来源、向量来源（可追溯） |

### 3.2 `image_inventory.csv`（897 行）

`book_id, batch_id, chunk_index, ref, local_path, size_bytes, sha256, exists`

> 注意：图片**文件名是 sha256 形态，但并不是文件内容的哈希**（实测 776/776 不一致，
> 推测是原图在切片管线中重编码前的指纹）。校验完整性请以本表的 `sha256` 列为准。

### 3.3 `batches/<batch>/`

- `manifest.json`：四件套 + `chunk_count / section_count / image_count / image_dir / image_ref_count / chunks_sha256 / source`。
- `chunks.jsonl`：`content（含真实图片引用）/ section / subsection / book_id / volume / chunk_index / chunk_id / kp_code / kp_name`。
- **不含 `embedding`**：源向量 1024 维，教师端切片器要求 768 维，放进去会整批拒收；索引化由 R08 重嵌。
- `images/`：该批全部原图；正文里的 `images/<名>.jpg` 相对本目录可直接解析。

### 3.4 `books/*.md`

按册生成：目录表（章节/切片数/知识点），正文按切片顺序拼接，每段前标注切片序号与章节；
图片引用已指向 `batches/<batch>/images/` 下的真实文件。

### 3.5 `mirror/`（镜像全量）

生产服务器 `/opt/math-arena/textbook-slices` 的完整拷贝（2026-11-18 打包拉回，MD5 核对一致）：
- `processed/` 23 批：人教A 5 册 + 北师大 4 册 + 苏教版 4 册 + 课标/课程方案 + MIT 讲义 + 模板/培训手册；
- `quarantine/` 4 批：人教A版**教师用书**（权利状态隔离，**禁止入库**）；
- 每批含 `manifest.json`、`chunks.jsonl`、`images*/`（共 11,432 张图）。

## 4. 来源与真实性

```text
授权源 D:\知识库\AC切片（本机已不在线）
        ↓ 切片管线 slice_md-202607
本机镜像 D:\ppt-rescue-control\20260909-R05\教材切片\AC切片镜像（2026-10 被删）
        ↓ 2026-09-09 已同步到生产服务器
服务器 /opt/math-arena/textbook-slices（27 批 / 11,432 图；生产 teacher 容器挂载只读）
        ↓ 2026-11-18 tar 打包拉回（MD5 31e1f7a835a87a053e95b98f268a7ec1 核对一致）
mirror/  ──►  batches/（5 册精选）+ all_slices.jsonl（正文）+ 向量来自 math_arena 导出
```

- **正文保真**：`content` 与镜像 `chunks.jsonl` 逐条一致（`content_sha256` 可校验）。
- **图片保真**：897 处引用全部命中，`image_inventory.csv` 记录每张图的 sha256；
  必修一此前在数据库版本里被替换成 `[图:见原书…]` 占位符，本版已用镜像原文还原为真实图片引用。
- **完整底账**：`mirror/` 保留 27 批原始文件，与 `CORPUS-RECONCILIATION.json` 的 27 批清单一一对应。
- **权利口径**：授权教材切片（队伍确认授权）；`mirror/quarantine` 的教师用书不得入库；
  禁止用原 PDF / TextbookPage 冒充产品事实源。

## 5. 使用方式

### 5.1 切片器导入（教学端 / 知识库）

`batches/<batch_id>/` 可直接作为 `slice_importer` 的输入（manifest 四件套 + chunks.jsonl + images/）。
导入 `textbook_chunks` 后，正文与图片均可按批次目录还原；768 维索引由 R08 重嵌。

### 5.2 研究与知识图谱

- 主入口 `all_slices.jsonl`：册→章节→切片三层结构，`kp_code` 与 `kp_whitelist.csv` 完全对齐；
- `image_inventory.csv` 可做图文对齐研究（哪张图对应哪条切片、哪一页）；
- `embedding_1024` 可做聚类/检索/题目对齐实验；
- 需要其他版本教材（北师大/苏教等）时，直接从 `mirror/processed/` 取。

### 5.3 人工阅读

`books/<book>.md`（含图片引用）；`sections.csv` 做章节覆盖统计；`mirror/` 做原始核对。

## 6. 校验方式

```powershell
# 1) 精选数据文件校验
Get-Content .\CHECKSUMS.sha256 | ForEach-Object {
  $sha, $rel = $_ -split '  ', 2
  if ((Get-FileHash -Algorithm SHA256 -LiteralPath $rel).Hash.ToLower() -ne $sha) {
    Write-Warning "MISMATCH: $rel" }
}
# 2) 镜像全量校验
Get-Content .\mirror\CHECKSUMS.sha256 | ForEach-Object {
  $sha, $rel = $_ -split '  ', 2
  if ((Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path 'mirror' $rel)).Hash.ToLower() -ne $sha) {
    Write-Warning "MISMATCH: $rel" }
}
# 3) 计数自检
(Get-Content .\all_slices.jsonl | Measure-Object -Line).Lines   # 792
(Get-Content .\image_inventory.csv | Measure-Object -Line).Lines # 898（含表头）
```

## 7. 已知限制

1. 精选范围为 **5 册人教A版**；北师大/苏教版等其他批次在 `mirror/` 中可用，但未整理进 `batches/`。
2. 向量覆盖 790/792：2 条因正文版本差异无 1024 维向量。
3. 无印刷页码：定位锚为 `chunk_index` 与 `start_line/end_line`，引用时不要伪造页码。
4. 图片文件名非内容哈希（见 3.2 说明），完整性以清单 sha256 为准。
5. 4 条切片 `section` 为空，归入“（未分节）”。

## 8. 复现

- `tools/build_dataset.py`：从 `source/` 生成初版（v1，无图片）。
- `tools/rebuild_from_mirror.py`：以 `mirror/` 为权威源重建正文/图片/清单（v2，当前版本）。
- `tools/finalize_dataset.py`：写 README/SOURCE-NOTES、校验并刷新 CHECKSUMS。
