# P1-C 可视化与多模态数学交互解剖

> 范围：GeoGebra / Classroom、Desmos / Activity Builder、Geometer's Sketchpad（含 Z+Z 超级画板）、Khayyam Math、VLMath；补 DGE 与手写/语音/草图输入实证。
> 方法：公开产品文档 + 同行评议论文 + 元分析；检索截止 2026-10。只读研究，不改业务代码。
> 证据纪律：每条有效性陈述附 [对象, 证据类型, 样本/效应量]；缺样本或效应量标 WEAK_EVIDENCE。
> 口径：**产品先例**（交互存在、可复刻）≠ **实证支持**（有对照、样本、效应量）。本报告分开写。

## 0. 结论先行

1. 动态几何/动态数学软件（DGE/DMS）的平均成绩效应为中等：DMS 107 项研究、10,507 人、d=0.632，但**近迁移显著大于远迁移** [Ji, Guo & Song 2024, 三水平元分析, d=0.632]。
2. “图形交互降低认知负荷”只在条件成立时成立：线索能改善注意/保持；装饰细节会增加负荷 [GeoGebra 物理眼动, 2×2 实验, N=20, WEAK_EVIDENCE]；分段、双栏割裂、自动播放的风险属设计推断，需自测。
3. Desmos Activity Builder 是“图形与问题步骤绑定”的最强产品先例（Computation Layer 条件联动 + 教师 dashboard），但独立成效证据薄且混合 [Chechan et al. 2023, 混合方法对照, N=98, 函数学习显著；大学代数两班研究总体无显著差异, N 未披露]。
4. GeoGebra 强在“构造依赖/不变量”，不强在“引导式步骤”；Classroom 补了 orchestration，但未检索到同行评议的 Classroom 成效研究 [产品文档; 无公开实证, WEAK_EVIDENCE]。
5. 动画本身效应很小：g=0.226（61 研究/7,036 人）；早期元分析 d=0.37，且程序性知识大于概念性知识 [Berney & Bétrancourt 2016; Höffler & Leutner 2007]。
6. 手写输入主要降低“输入成本”：手写录入方程比打字快约 3 倍、错误更少、迁移更好；但识别不可靠是硬代价 [Anthony, Yang & Koedinger 2012, 实验, N 未披露, WEAK_EVIDENCE]。
7. 公开检索未发现 Khayyam Math、VLMath 可核实的公开产品/论文；前者只能作为“圆锥曲线解三次方程”的历史交互原型，后者不应作产品断言 [无公开资料, WEAK_EVIDENCE]。

## 1. 身份核验与通道矩阵

| 名称 | 核验结果 | 本报告处理 |
|---|---|---|
| GeoGebra / Classroom | 公开产品，官网与课堂文档可查 | 正常解剖 |
| Desmos / Activity Builder | 公开产品，CL 文档可查；Classroom 已归 Amplify | 正常解剖 |
| Interactive Sketchpad | 未检索到同名公开产品；可对照的 Sketchpad 系产品为 Geometer's Sketchpad (GSP) 与 Z+Z 超级画板 | 以“Sketchpad 系”解剖 |
| Khayyam Math | 公开检索未发现同名产品/论文；仅见 Omar Khayyam 数学史资料 | 只作历史交互原型，不作产品断言 |
| VLMath | 公开检索未发现对应产品/论文 | 明确不采用；避免按名字推断功能 |

### 1.1 输入通道解决什么“数学表达难题”

| 通道 | 主要解决 | 代价/风险 |
|---|---|---|
| 拖拽 | 对象依赖、位置关系、运动中的不变量 | 只能覆盖有限位置；“拖过”不等于“证明” |
| 滑杆 | 参数族、连续变化、a/h/k 对图像的影响 | 多参数同时变会过载；缺少数值/代数读数时只记住动画 |
| 手写 | 分式、根式、上下标、二维排版、草稿自由 | 识别错误、延迟、符号歧义；需可编辑 LaTeX 兜底 |
| 语音 | 口述公式、无障碍、hands-free | 同音歧义、课堂噪声、隐私；数学语法不是自然语言 |
| 草图 | 辅助线、几何构造、自由图形、思路外化 | 机器不解析语义；评分依赖教师目视 |

> 语音补充：公开检索未发现高中数学语音输入的对照学习研究；现有语音数学输入系统主要解决无障碍录入，不报告学习增益 [无公开实证, WEAK_EVIDENCE]。语音只宜作辅助/无障碍通道，不宜作主输入。

### 1.2 产品 × 通道

| 产品 | 拖拽 | 滑杆 | 手写 | 语音 | 草图 |
|---|---|---|---|---|---|
| GeoGebra | 强（点/对象/3D 旋转） | 强 | Notes 可涂鸦（以墨迹为主，数学转写未核实） | 无原生 | Notes 自由绘制，非语义 |
| Desmos | 强（点/曲线） | 强 | 以键盘数学输入为主 | 无原生 | Sketch 组件采集，教师目视 |
| GSP | 强（构造依赖） | 有动画/参数 | 无 | 无 | 构造工具，非自由草图 |
| Z+Z 超级画板 | 强 | 有 | 未核实 | 未核实 | 有动态几何/自动推理 |
| Khayyam Math | 不适用 | 不适用 | 不适用 | 不适用 | 不适用 |
| VLMath | 未知 | 未知 | 未知 | 未知 | 未知 |

### 1.3 产品 × 步骤同步机制

| 产品 | 同步机制 | 是否原生绑定“教学步骤” |
|---|---|---|
| GeoGebra | 对象依赖图 + 条件显示 + Classroom 任务/暂停/匿名 | 否，需教师作者化 |
| Desmos | CL 的 source/sink + 多屏活动 + dashboard + pacing | 是，最强先例 |
| GSP | Construction Protocol（构造依赖回放） | 否，绑定的是几何依赖 |
| Z+Z | 动态几何 + 自动推理 | 否，绑定的是构造/推理 |
| Khayyam | 无 | 不适用 |

## 2. 逐产品解剖

### 2.1 GeoGebra / GeoGebra Classroom

**Q1 输入通道。** 拖拽解决“谁自由、谁依赖、动起来什么不变”；滑杆解决“参数→曲线族”；代数区解决“精确符号输入”；3D 旋转解决“空间关系”；Notes 可手写/涂鸦，以墨迹为主（数学转写未核实）；无原生语音。产品先例强，输入通道完整度高。

**Q2 输出与问题步骤同步。** 原生同步是**几何依赖**：拖动父对象，子对象按约束重算；条件显示可让某对象在布尔条件为真时出现。Classroom 把 applet、多选题、开放题、Notes 组织成 task，教师可看实时进度、暂停全班、匿名展示答案。但“第 3 步才显示这条辅助线”要靠教师设置条件/任务，不是引擎自带的教学步骤模型 [GeoGebra Classroom 官方教程; 产品文档]。

**Q3 可复刻交互。**
- 函数参数实验室：`f(x)=a(x-h)^2+k`，三个滑杆；先让学生预测“h 增大图像往哪移”，再解锁图形；锁定 a 只动 h，观察顶点轨迹；最后要求用配方解释。JSXGraph 用 slider + functiongraph 即可复刻。
- 圆锥曲线统一定义：焦点 F、准线 l、动点 P，滑杆 e；实时显示 `PF/d(P,l)`；e<1/=/ >1 分别描出椭圆/抛物线/双曲线；追问“为什么 e=1 时轨迹是抛物线”。可用轨迹+e 构造；GeoGebra 另提供 `Ellipse(F,G,a)`、`Parabola(F,l)`、`Eccentricity`、`Directrix` 等命令 [GeoGebra 圆锥曲线命令文档]。

**Q4 证据。** GeoGebra 整体有中等正向效应：14 研究/1,334 人、g=0.653 [Zhang et al. 2023, 元分析]；另一项 29 研究/2,111 人、g=0.96 [Juandi et al. 2021, 元分析]。但异质性大：台湾 85 名七年级、3 班、2 周的研究中，GeoGebra 显著优于“PPT+讲授”，却与“纯讲授”无显著差异 [2017, 准实验, N=85, 未报告效应量, WEAK_EVIDENCE]；高中向量两班研究后测显著但效应量仅 0.073，且只有学优组显著 [硕士论文, 两班对照, WEAK_EVIDENCE]。公开检索未发现 Classroom 的同行评议成效研究 [无公开实证, WEAK_EVIDENCE]。

**Q5 风险。** 拖拽验证会让学生把“我拖了十个位置都对”当成证明；GeoGebra 的构造自由度越高，认知负荷越高；代数区/绘图区双栏容易割裂注意。防护：拖动后强制写“为什么对所有点成立”；用 Construction Protocol 把依赖链当“证明草图”；提供反例模式（找使结论失败的边界/退化情形）；课堂只保留与当前步骤有关的对象。

### 2.2 Desmos / Activity Builder

**Q1 输入通道。** 数学键盘输入自然符号（分式、指数、下标），滑杆调参，拖点改图，Geometry 工具做构造；Sketch 组件采集手绘，但不解析为代数/几何语义；无原生语音。自然符号输入降低 LaTeX 语法负担（产品观察，无效应量），但不如手写自然。

**Q2 输出与问题步骤同步。** 这是 Desmos 的强项：Activity Builder 把一节课拆成多屏；CL 允许 graph、sketch、math input、feedback 组件读取学生回答并条件显示/更新；教师 dashboard 可看每屏作答、暂停、匿名展示、按节奏推进 [Desmos CL 文档; 产品文档]。也就是说，“学生填对 e 后，图上才出现准线”“学生画出草图后，教师端才显示”是原生可做的。

**Q3 可复刻交互。**
- 平移预测-揭示：第 1 屏单选“y=(x-3)^2 相对 y=x^2 往哪移”；第 2 屏给 h 滑杆，图形初始隐藏，学生提交预测后才显示目标曲线与自己的曲线；CL 用 `correct` 条件给反馈。这个模式可直接迁到“左加右减”易错点。
- 焦点-准线草图：学生输入 e，graph 显示 `PF/d(P,l)` 的实时值；Sketch 让学生画“到 F 与 l 等距的点”的轨迹；教师端匿名展示不同草图，课堂讨论“为什么是抛物线”。注意：草图不被自动判分，适合形成性评价，不适合自动评分。

**Q4 证据。** 函数学习有正向证据：瑞典高中 98 人、混合方法对照，实验组在 5 个构念上显著优于对照 [Chechan et al. 2023, N=98, 未报告效应量]。但大学代数两班、16 周、Desmos vs TI-84 的研究，公开摘要显示总体未检出显著差异 [准实验, N 未披露, WEAK_EVIDENCE]。Amplify/WestEd 宣称 900+ 学校数学成绩提升，属厂商声明，未见同行评议效应量 [厂商声明, WEAK_EVIDENCE]。结论：**产品先例强，实证支持混合**，不能把 Desmos 的品牌当成疗效保证。

**Q5 风险。** CL 作者化成本高，普通教师容易做成“答对才显示”的刷题器；`correct` 门控会诱导试错而不是思考；Sketch 不判分，容易变成“画了就算”；dashboard 可能把教师注意力拉向监控而非追问。防护：每个 CL 门控前加“先解释再提交”；Sketch 后接同伴互评/教师追问； dashboard 只显示关键步骤而非全程录屏。

### 2.3 Interactive Sketchpad → GSP / Z+Z 超级画板

**身份说明。** 未检索到名为 “Interactive Sketchpad” 的公开数学产品。可对照的 Sketchpad 系产品是 Geometer's Sketchpad（GSP，商业动态几何）与 Z+Z 超级画板（中国自研，含动态几何、动态代数、自动推理）。以下按“Sketchpad 系”分析，不把两者混为同一产品。

**Q1 输入通道。** GSP 以构造工具（点、线、圆、中点、垂线、轨迹）、拖拽、度量、动画、自定义工具为主；无手写数学识别、无语音。Z+Z 增加动态代数与自动推理，但仍以构造/参数操作为主。它们解决的是“几何依赖与不变量”的表达，不是“自然多模态输入”。

**Q2 输出与问题步骤同步。** GSP 的 Construction Protocol 记录每一步构造，可回放/重放；拖动父对象，所有依赖对象同步更新。这绑定的是**几何依赖**，不是教学步骤；课堂步骤要靠教师设计的 worksheet/任务单。Z+Z 的自动推理可检查构造是否满足结论，接近“机器验证”，但也不是引导式步骤引擎。

**Q3 可复刻交互。**
- 三角形中位线：构造三角形、两边中点、连中位线；拖动顶点，度量中位线/底边长度与平行关系；学生先猜“永远平行且一半”，再拖动验证，最后写证明。Construction Protocol 可把“中点→中位线”的依赖链展示出来，作为证明的视觉脚手架。
- 圆锥曲线轨迹：设定焦点、准线、动点，构造 `PF/d(P,l)=e` 的轨迹；拖动 e 或动点，观察曲线类型变化；用自定义工具把“椭圆构造”复用到新问题。

**Q4 证据。** DGS 元分析（含 GSP 类软件）9 项准实验、587 人、SMD=1.02，效应大但研究少、准实验为主 [Chan & Leung 2014, 元分析]。本报告未检索到 GSP 专属的现代大规模 RCT；Z+Z 宣称 1,200+ 所学校使用，属平台声明，无同行评议效果量 [厂商/平台声明, WEAK_EVIDENCE]。结论：**产品先例强，实证支持间接**。

**Q5 风险。** 学生可能把“会构造”当成“会证明”；工具操作技能本身会吃掉工作记忆；自动推理可能给出“黑箱结论”，学生不理解。防护：构造后必须口述/书写“为什么必然”；把 Construction Protocol 当“证明提纲”而不是答案；自动推理只用于检验猜想，不用于替代证明。

### 2.4 Khayyam Math

**Q1-Q2。** 公开检索未发现同名产品、官网、应用商店条目或论文，无法回答真实输入通道与步骤同步；任何“它有某功能”的说法都不可信 [无公开资料, WEAK_EVIDENCE]。

**Q3 历史交互原型（可复刻，但不是产品实证）。** Omar Khayyam 在 11 世纪用圆锥曲线交点解三次方程。例：解 `x^3 + a x = b`，令 `y=x^2`（抛物线），则方程化为 `x(y+a)=b`（双曲线）；两曲线交点横坐标即根。可设计为：a、b 两个滑杆；抛物线与双曲线同屏；交点高亮；向 x 轴投影读根；同步显示代入验算。这个交互把“代数方程—几何交点—数值根”绑在一起，适合作为圆锥曲线单元的拓展，而不是核心新授课 [数学史资料; 无学习研究, WEAK_EVIDENCE]。

**Q4 证据。** 无产品、无课堂实验、无效应量。历史方法本身有数学价值，但不能声称“降低认知负荷”或“提高迁移”。

**Q5 风险。** 历史方法步骤多、符号体系与现代不同，容易变成“猎奇演示”；几何解法可能遮蔽代数推导。防护：只作为“数形结合” enrichment；先让学生用现代方法解，再用圆锥曲线解释“为什么交点就是根”；明确区分“历史方法”与“考试通法”。

### 2.5 VLMath

**Q1-Q5。** 公开检索未发现名为 VLMath 的数学学习产品、论文或基准（Crossref 0 条；应用商店无对应教育产品）。若团队指的是“视觉语言模型解数学题”（VLM math），那类基准测的是模型答题准确率，不是学生认知负荷或迁移，不能拿来当学习产品证据 [无公开资料, WEAK_EVIDENCE]。结论：**不采用、不推断、不写入产品契约**；如团队有具体 URL，需重新核验后再评估。

## 3. 学术证据台账

> 论文不是交互产品，Q1-Q3（输入通道/表征同步/具体交互）不适用；本表只登记 Q4 证据与 Q5 风险含义。

| 研究 | 类型/样本 | 关键结果 | 对产品的含义 |
|---|---|---|---|
| Chan & Leung 2014 | DGS 元分析；9 项准实验，587 人 | SMD=1.02，大效应；研究少、准实验为主 | DGE 有正向信号，但不能证明因果 |
| Ji, Guo & Song 2024 | DMS 三水平元分析；107 研究，10,507 人，138 ES | d=0.632；近迁移>远迁移；学生独立使用更好；时长调节 | 图形工具提升“近迁移”，远迁移需额外设计 |
| Zhang et al. 2023 | GeoGebra 元分析；14 研究/19 ES，1,334 人 | g=0.653；主题、时长、样本量调节 | 效应不均匀，别把平均值当保证 |
| Juandi et al. 2021 | GeoGebra 元分析；29 研究/36 ES，2,111 人 | g=0.96，大效应 | 与 0.653 的差异说明异质性/质量差异 |
| Chechan et al. 2023 | Desmos 函数学习；98 人，混合方法对照 | 实验组 5 个构念显著优于对照 | Desmos 在函数主题有正向证据 |
| Desmos 大学代数研究 | 两班、16 周、Desmos vs TI-84 | 总体无显著差异；N 未披露 | 工具换成 Desmos 不自动带来概念提升 |
| Berney & Bétrancourt 2016 | 动画元分析；61 研究，7,036 人 | g=0.226；系统节奏 0.309；配解说 0.336 | 动画效应小，呈现方式比“动”本身重要 |
| Höffler & Leutner 2007 | 动画 vs 静态图；26 研究/76 比较 | d=0.37；程序性知识>概念/陈述性 | 动画更适合“怎么做”，不一定适合“为什么” |
| Anthony et al. 2012 | 手写 vs 打字数学输入；N 未披露 | 手写快约 3 倍、错误更少、迁移更好；识别不可靠 | 手写降输入成本，但识别是瓶颈 |
| Forbus et al. 2020 | Sketch Worksheets 两次课堂部署 | 可用、教师可部署；无对照效应 | 草图输入有产品先例，缺学习效应 |
| GeoGebra 物理眼动 2023 | 2×2 实验；20 名高一 | 线索提高保持；装饰细节降低迁移/增加负荷 | 视觉设计要“减装饰、加线索” |
| Wu et al. 2024 | AR 数学绘本；83 名四年级，准实验 | AR 组几何思维/心流更高、认知负荷更低；未报告效应量 | “可视化降负荷”有初步证据，但学段/材料有限 |

## 4. 认知负荷证据结论（3-5 条）

1. **有正向成绩效应，但不是“负荷必然下降”。** DGE/DMS 元分析测的是成绩，不是认知负荷；本报告检索到的直接测 CL 研究多为小样本或非高中数学 [Ji 2024; Zhang 2023]。
2. **线索（cueing）比动画本身更关键。** 高亮关键对象能提高保持、装饰细节会损害迁移 [GeoGebra 物理眼动, N=20, WEAK_EVIDENCE]；而动画相对静态图的平均效应只有 g=0.226 [Berney 2016]。分段呈现是合理的设计推断，尚无本报告可引的数学课堂效应量。
3. **学生控制不是万能，迁移要看任务。** 自己拖 vs 看教师拖：Bokosmaty et al. 2017（60 名五年级、三条件随机）报告保持有差异、迁移无显著差异（据二次综述转引，原文效应量待核）[WEAK_EVIDENCE]。自动播放仍有“看懂了”的错觉风险 [CLT/生成性学习; 设计推断]。
4. **双表征要“同步高亮”，不要“双栏并置”。** 公式与图形同时变化时，用颜色/选中的对象绑定，减少 split attention；但不要把所有中间量都标出来，避免信息过载 [Sweller et al. 2019, CLT 设计原则; 无直接效应量, WEAK_EVIDENCE]。
5. **手写降低的是输入负荷，不是概念负荷。** 手写更快、更少错误，但识别错误会反向增加负荷；必须提供“识别结果可编辑”的 LaTeX 预览 [Anthony 2012, N 未披露, WEAK_EVIDENCE]。

## 5. 风险与防护

| 风险 | 表现 | 证据/信号 | 产品防护 |
|---|---|---|---|
| 图形直觉替代代数论证 | 拖了十个位置都对，就认为“证明完了” | 元分析测成绩不测证明；近迁移>远迁移 [Ji 2024] | 拖动后强制“证明义务”；反例模式；Construction Protocol 当证明提纲 |
| 动画记忆冒充理解 | 学生复述动画情节，换题不会 | 动画 g=0.226；程序性>概念性 [Berney 2016; Höffler 2007] | 先预测后演示；分段；无装饰；延迟后测+迁移题 |
| 多参数过载 | 同时动 a、h、k，只记住“图在动” | CLT 交互元素效应；产品推断 | 一次只动一个参数；数值/代数读数同步；参数锁定 |
| 多模态输入反增负荷 | 手写识别错、语音歧义、草图不判分 | 手写识别不可靠 [Anthony 2012]；草图无语义 [Forbus 2020] | 输入即预览+可编辑；确认再提交；草图只作形成性评价 |
| dashboard 监控化 | 教师盯屏幕，学生等答案 | Classroom/Desmos 产品机制；无学习实证 | 匿名展示；只采集关键步骤；明确数据用途与可见范围 |

## 6. 高中四大板块可用的图形交互候选（5 条）

| 板块 | 候选交互 | 复刻要点 | 证据/风险 |
|---|---|---|---|
| 函数 | 参数实验室：`a(x-h)^2+k` / `A sin(ωx+φ)`，先预测后解锁 | 单参数滑杆；公式/图像/表格三联动；每步一个追问 | 近迁移有证据；远迁移需证明/变式 |
| 圆锥曲线 | 焦点-准线统一定义：拖 P，读 `PF/d(P,l)`，滑 e 看三类曲线 | 动点唯一状态；焦半径/准线实时；e 的临界值 | 产品先例强；避免只玩 e 滑杆不写方程 |
| 圆锥曲线 | Dandelin 双球：平面截圆锥，3D 旋转+截面，投影到 2D | 3D 旋转由学生控制；截面多边形实时；展开到焦点性质 | 3D 空间证据多为小样本/AR，需自测 |
| 立体几何 | 截面与展开：拖截面平面，显示截面多边形；折叠/展开 | 平面法向量/三点定面；截面顶点排序；面积/周长读数 | GeoGebra 3D 先例强；自动旋转会削弱参与 |
| 三角函数 | 单位圆拖动 + 相位滑杆：拖点读 sin/cos，滑 ω/φ 看图像平移伸缩 | 单位圆与函数图同步高亮；先预测相位再解锁；诱导公式配对 | 图像/符号联结易断；避免只记“左加右减” |

> 备选（跨板块）：**反例猎手**——给定一个“看起来成立”的命题，学生拖图找反例/边界情形；找到后必须写出代数反例。它直接对冲“图形直觉替代证明”的风险。

## 7. 桥接假设与反例条件（5 条）

- **H1 步骤门控假设**：图形只在学生做出预测/解释后揭示，能减少 split attention 与“看动画”式被动，提升近迁移。反例条件：图形常驻、自动播放、无预测，学生只看热闹。
- **H2 单参数隔离 + 渐隐假设**：一次只变一个参数，并同步数值/代数读数，再逐步撤掉图形支架，能建立“参数→图像”的因果映射并促进抽象。反例条件：多参数同时变、无读数、图形支架一直不撤，学生依赖视觉 [Fyfe et al. 2014, 系统综述，具体→抽象渐隐，边界条件多]。
- **H3 证明义务假设**：每次拖动验证后强制写“为什么对所有点成立”，能保住证明能力。反例条件：只考选择题/只要求“看图判断”，远迁移下降。
- **H4 学生控制 3D 假设**：学生自己旋转、切截面、展开，比自动旋转更能提升空间可视化。反例条件：自动旋转+装饰，学生被动观看；或截面变化太快无法追踪。
- **H5 输入降摩擦假设**：手写/草图 + 即时可编辑 LaTeX 预览，能降低输入成本而不增加认知负荷。反例条件：识别错误多、无法改、提交后丢失，反而增加负荷。

## 8. 与仓库现有能力的落地映射

- `frontend/src/components/chat/MathFigure.vue` 已有 `step_no`、帧渐进揭示、`可拖动` 开关、`FigureConicInteractive`、`MathFigure3D`；可在现有 figure 合同上加 `stepGate`/`predict` 字段，不新建图形内核。
- `frontend/src/components/chat/FigureConicInteractive.vue` 已实现“拖 M 沿曲线滑动，焦半径与定义式读数实时联动”；下一步加 a/b/p/e 滑杆与“先预测 e 的临界值”步骤，复用现有 SVG 投影，不引入新依赖。
- `frontend/src/components/chat/MathFigure3D.vue` 已有 three.js + OrbitControls 的旋转/缩放/平移/重置/网格/导出；可加“截面平面拖拽 + 展开/折叠”，保持学生控制，不做自动旋转。
- `frontend/src/features/teacher-prep-center/math/ellipseSync.ts` 已有确定性 `a/b → c → LaTeX` 同步、非法参数拒绝、教师公式不被覆盖；可把同一合同扩展到双曲线/抛物线，保持“公式=图形=落库”同源。
- `frontend/src/components/mathx/MathField.vue`（MathLive）可做“输入即预览 + LaTeX 规范化”；但 MathLive 不是手写识别器，手写需另接 ink 识别，且必须允许改回 LaTeX 再提交。

## 9. 来源链接清单

**产品**
- GeoGebra：https://www.geogebra.org/
- GeoGebra Classroom 教程：https://www.geogebra.org/m/tbnfksx5
- GeoGebra Classroom 中文教程：https://www.geogebra.org/m/q7uttg3y
- GeoGebra 条件显示：https://wiki.geogebra.org/en/Conditional_Visibility
- GeoGebra 圆锥曲线命令：https://wiki.geogebra.org/en/Ellipse_Command
- GeoGebra 3D：https://www.geogebra.org/3d
- Desmos 计算器：https://www.desmos.com/calculator
- Desmos CL 文档：https://classroom.amplify.com/computation-layer/documentation
- Desmos 关于/Classroom：https://www.desmos.com/about
- Desmos 活动组件示例（Sketch/MCQ/排序）：https://www.hkedcity.net/goelearning/resource/625e696baee1be776ceffe78
- Geometer's Sketchpad：https://www.keycurriculum.com/
- GSP 词条：https://en.wikipedia.org/wiki/The_Geometer%27s_Sketchpad
- Z+Z 超级画板：http://nercel.ccnu.edu.cn/en/info/1047/1322.htm
- Khayyam 传记（MacTutor）：https://mathshistory.st-andrews.ac.uk/Biographies/Khayyam/
- Khayyam 几何代数：https://www.researchgate.net/publication/344289727_Omar_Khayyam_Geometric_Algebra_and_Cubic_Equations

**论文/元分析**
- Chan & Leung 2014：https://doi.org/10.2190/EC.51.3.C
- Ji, Guo & Song 2024：https://doi.org/10.1177/07356331241226594
- Zhang et al. 2023：https://doi.org/10.1080/15391523.2023.2250886
- Juandi et al. 2021：https://doi.org/10.1016/j.heliyon.2021.e06953
- Chechan et al. 2023：https://doi.org/10.29333/ejmste/13540
- Desmos 大学代数研究：https://xueshu.baidu.com/usercenter/paper/show?paperid=166206g0pk2a0080v63q0eb0j1062651
- Berney & Bétrancourt 2016：https://doi.org/10.1016/j.compedu.2016.06.005
- Höffler & Leutner 2007：https://doi.org/10.1016/j.learninstruc.2007.09.013
- Anthony, Yang & Koedinger 2012：https://doi.org/10.1016/j.ijhcs.2012.04.003
- Forbus et al. 2020：https://doi.org/10.1609/aimag.v41i1.5189
- Bokosmaty, Mavilidi & Paas 2017：https://doi.org/10.1016/j.compedu.2017.06.008
- Fyfe et al. 2014（具体→抽象渐隐综述）：https://doi.org/10.1007/s10648-014-9249-3
- Sweller, van Merriënboer & Paas 2019（CLT）：https://doi.org/10.1007/s10648-019-09465-5
- 台湾 GeoGebra 85 人研究：https://doi.org/10.6571/CETE.2017.05.25
- GeoGebra 向量硕士论文：https://wap.cnki.net/touch/web/Dissertation/Article/10997-1023046812.nh.html
- GeoGebra 物理眼动硕士论文：https://d.wanfangdata.com.cn/thesis/Y4095235
- AR 数学绘本（CL 证据）：https://doi.org/10.1007/s10639-024-12768-y
- Amplify/WestEd 厂商声明：https://m.hstong.com/news/detail/24082122330010713
