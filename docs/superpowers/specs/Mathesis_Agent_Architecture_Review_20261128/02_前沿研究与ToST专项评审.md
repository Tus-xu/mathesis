# 02｜前沿研究与 ToST 专项评审

## 1. 研究问题与证据口径

我们需要回答的不是“是否使用规则”，而是：对于有较强推理与多模态能力的模型，哪些教学决策适合由模型自主完成，哪些必须依靠外部证据、工具或控制？增加结构是否真正提高教育效果，还是只是让系统显得复杂？

本轮 Undermind 执行三个主题搜索（每组请求 6 条）；Exa 执行三个工程与产品搜索（每组请求 5 条）；另通过公开网页核对 ToST、LearnLM、Bastani 等。候选条数是请求规模，不是独立论文总数。深入阅读 ToST 上传全文，并通过 Undermind 对 StratL、Hey Chat、Assistance Dilemma 进行针对性全文问答；ScaffoldLM、Stepwise Verification 来自同一工作空间前一轮全文研究。其他研究依据摘要或公开材料，不冒充已全文复核。研究日期 2026-11-28。不是系统综述，不保证穷尽。

## 2. ToST：树形思维苏格拉底教学框架

论文：Feng Ling, Heng Yu, *ToST: A Tree-of-Thought Socratic Teaching Framework for Multi-Path Guidance and Parallel Thinking*, arXiv:2608.25775v1, 2026-08-26。[论文](https://arxiv.org/abs/2608.25775)。本次以用户上传的 `arXiv26_ToST.pdf` 21 页 v1 为准。预印本，不将其宣称为同行评审结论。

### 2.1 它真正解决什么问题？

传统导师以一题一解（1P1S）为中心，学生在既定链条某步出错后可能被迫反复修复同一条路径。ToST 转向一题多解（1PMS），维护专家参考路径和学生实际探索路径，通过比较两者识别已掌握、未完成及可复用的步骤，从而决定继续当前解法还是切换到另一条路径。论文 Figure 1（PDF 第2页）用同一道二次方程对照线性指导与多路径指导；Figure 3（第4页）给出教师、学生、专家树、认知管理、路径分析之间的关系。

对 Mathesis 的直接启发：学生选择先展开 sin2x 不应被判错；第二问用相位不等式是有效路线，不应被拉回定义域。系统应理解学生正在做哪一条路径，而非判断是否与教师预先指定的切入方向相同。

### 2.2 PRT、Parallel Sowing 与 MPAG

PRT 在论文中形式化为有根 DAG $T=(V,P,D,C,I)$。每条路径对应完整解法；D 深度、C 复杂性、I 创新性是路径属性。专家树 $T_e$ 保存参考路径，学生树 $T_s$ 从实际对话增量解析。共享节点使跨方法迁移能够继承学生已经正确完成的推理，而不是每次换路径重新开始。

Parallel Sowing 并不要求学生一次完整列出所有解法，而是通过初步直觉、观察、分解思路等诱发不同路径的入口。MPAG 分成两个部分：Tree-based Student Cognitive Manager 进行 PathMatch、NodeMatch 与进度估计；Automatic Path Analyzer 计算候选路径价值并决定继续或切换。

论文式 (1)–(2) 的基本思想是对节点正确性加权，优先较早的节点及可复用节点。式 (3) 把学生当前进展、剩余难度、创新性/复杂性、已有对话投入、深度/认知负担结合起来：

$$H(P_t)=\left[\alpha\,Score_p(t)+\frac{\beta}{1+E(P_t)}\right]\frac{I(P_t)}{C(P_t)}\left(1+\rho\frac{T(P_t)}{T_{max}}\right)\frac{1}{1+\lambda D(P_t)}.$$

式 (4) 使用切换阈值 $\theta_{switch}$：当前路径的价值加惯性阈值不低于最佳替代路径时保持当前路径，否则切换。其目的不是机械地遍历所有解法，而是避免来回切换、复用已有思路。

### 2.3 它并不是纯 Prompt 架构

这点对本项目非常重要。ToST 明确认为仅靠提示词进行多路径指导可能难以追踪并行进展；因此采用显式树结构、路径分数和贪心切换策略。教师使用经过 MPSG-Bench LoRA 指令微调的 Qwen2.5-Math-7B-Instruct，学生模拟采用 GPT-3.5-turbo，树解析由 DeepSeek V3.2 完成（Appendix A）。这意味着实验不是同一个未经微调强模型的“只增加树”和“无树”严格等条件比较。不能把 ToST 当作纯提示词已经足够的证据，也不能据此断言必须引入其全部规则。

### 2.4 结果核对（Table 1，PDF 第6页）

| 数据集 | GPT-5 最终正确率 | ToST 最终正确率 | GPT-5 / ToST 平均轮次 | GPT-5 / ToST 平均尝试方法数 |
|---|---:|---:|---:|---:|
| GSM8K | 98.56% | 98.18% | 1.97 / 1.68 | 2.06 / 2.39 |
| MATH-500 | 98.20% | 99.20% | 1.75 / 1.53 | 1.67 / 2.12 |
| AIME24 | 97.78% | 96.67% | 1.74 / 1.65 | 1.29 / 1.73 |
| AIME25 | 73.13% | 81.25% | 4.18 / 3.89 | 1.45 / 1.79 |

注意论文正文较概括的“全面超过”等措辞不能代替表格：ToST 在 GSM8K、AIME24 的最终正确率略低于 GPT-5，AIME25 高出 8.12 个百分点；四组 TreeAcc-R 和尝试方法数均占优。轮次是论文实验定义下的指导轮次，不能直接视为产品点击次数或实际时延。移除 PS 后 MATH-500 尝试方法数 2.12→1.53；移除 MPAG 后该数据集 TreeAcc 56.01→54.88。消融支持这些组件在该实验条件下的价值，不证明任何一种都适合 Mathesis。

MPSG-Bench 约 31k 多路径教学对话，来自 GSM8K、MATH 等种子题，经模型扩展与教师/学生/专家 Agent 合成；主实验是模拟学生。五维指标：SAS（SOLO 认知结构进步）、TreeAcc（节点/路径/最终答案综合）、DP（诊断精度）、PG（保持路径的收益）、SG（切换路径的收益），TreeAcc-R 衡量单位轮次结构正确性。SAS/DP 等依赖 LLM 评价；与真正的学生学习增益不是同一个估计对象。

小规模真实人类试点（§6.3、Appendix F）：七位数学教学/辅导评审，十位 STEM 本科生以交叉设计体验五个系统；Table 2 的自报帮助度 ToST 4.66 对 DeepSeek V3.2 4.42，理解度 4.89 对 4.92（并非每项最优）。评审的诊断准确性和认知负担也并非 ToST 各项第一（Table 10）。未证明高中真实学生的长期掌握、延迟迁移或复杂几何效果。跨模型树解析一致率（Appendix G, Table 7）PDC 99.23%、NMR 97.69%，一致性也不能等同于数学正确性。

### 2.5 为什么不应直接复制完整 ToST

Appendix B.2、Table 4（PDF 第12页）：对 17,630 个问题，离线构造 PRT 平均每题输入 27,901 tokens、输出 5,884 tokens；Table 5 平均约 5.03 条路径、26.29 节点。论文将其视为可缓存的离线成本。Mathesis 是学生随时上传新题的实时场景，没有现成参考树；若将构造完整树变成首屏必经环节，可能放大等待和成本。论文自己也提到轻量两三路径和自适应扩展。

| ToST 机制 | 采用意见 | 理由 |
|---|---|---|
| 一题多解、尊重学生自选路径 | 现在采纳为提示词原则 | 直接修复实测错误 |
| 可复用的正确步骤 | 现在采纳为轻量数学事实/学生证据 | 复用已做数学工作 |
| Parallel Sowing | 可选教学行为 | 简单题不需要强制多解；复杂/卡住/探索需求时才用 |
| 专家 PRT | 按需研究 | 优先一个可用参考解；必要时扩展候选分支 |
| 学生 PRT 解析 | 后续实验 | 初期自然语言摘要和证据即可，不应默认每轮额外调用 |
| 公式化路径评分和切换阈值 | 暂不实现 | 不经本项目数据校准会形成新规则负担 |
| MPSG-Bench/SOLO | 选择指标做对照 | 不强制把高中学生认知压缩为一个模型判定分数 |
| LoRA 微调与多 Agent 合成 | 后续研究 | 当前强模型能力尚未实测，不先增加训练工程 |

推荐 ToST-lite 的最小形态：`active_method` + `student_supported_facts` + `possible_alternatives`（仅当需要时生成），模型选择保持/切换并说明简短原因。新合法解法不在参考路径中时允许重新求证，不以路径匹配作为正确性的必要条件。是否要升级为显式树，交由实验决定。

## 3. 对“强模型 + Prompt 足够”的支持与反证

| 研究 | 证据与含义 | 局限 / 本项目处理 |
|---|---|---|
| [LearnLM: Improving Gemini for Learning (2024)](https://arxiv.org/abs/2412.16429) | 将教学改进表述为 pedagogical instruction following，经训练后模型能根据系统指令呈现不同教学行为；专家更偏好 LearnLM 相比多个当时模型 | 不代表任何未经教学对齐的强模型仅靠一句角色 prompt 就能教学；采用可版本化教学指令、测试不同模型 |
| [StratL / Productive Failure (2024)](https://doi.org/10.48550/arXiv.2410.03781) | LLM 识别学生状态、专家设计转移图选择 intent，再由短提示引导生成；17 名新加坡九年级学生、两个问题的 15 分钟试点，结构化条件在部分 PF 指标上改善 | 人类试点对比的是无 intent 基线，不是 LLM 自选 intent；后者仅小型模拟（每题每版本 3 次）。不证明硬编码优于强模型。状态追踪 micro-F1 0.77，错误标签也会机械化 |
| [Can LLMs Match ITS Adaptivity? (2025)](https://doi.org/10.48550/arXiv.2504.05570) | 75 个真实 ITS 场景、1,350 个模型教学动作，旧一代模型对学生错误适应有限 | 不外推到 2026 所有模型；用真实学生历史和反事实输入测试当前候选模型是否真在利用上下文 |
| [ScaffoldLM (ACL 2026)](https://doi.org/10.18653/v1/2026.acl-long.325) | 规划子目标与评估驱动记忆分离，使对话随学生状态调整。主评估采用模拟学生，报告较高脚手架/自适应评价 | 参考稳定目标和可更新进度，不强制逐条子问题；外部数学验证与真实学习增益未确立 |
| [Hey Chat, Can You Teach Me? (2026)](https://arxiv.org/abs/2606.11744) | 对最多 100 轮、20 节点的长程课程，LLM-only 在其模拟任务中表现差，PPO+LLM 78–82% 完成率，说明长程状态与策略分工有价值 | 模拟掌握阈值、固定课程图、10 个主题；并非单道高中题，不应直接引入 PPO 或复杂规则 |
| [Stepwise Verification (EMNLP 2024)](https://doi.org/10.48550/arXiv.2407.09136) | 先定位学生错误，再生成反馈；参考解有助于第一错误步定位，详细诊断比宽泛错误类别更有价值 | 诊断仍有误、复杂长链更难；保留 unknown，使用数学工具并测试不同合理解法 |
| [Assistance Dilemma (2026)](https://arxiv.org/abs/2610.06446) | 通过遮蔽导师发言的近迁移测试和数学正确/不交付答案两个奖励门禁训练导师；消融去掉门禁时交付答案 61%，完整方案 31% | 模拟学生、单种子消融；即使有门禁也非零泄题；可借鉴近迁移评估，不先训练模型 |
| [MathTutorBench (2025)](https://doi.org/10.48550/arXiv.2502.18940) / [MRBench (2024)](https://doi.org/10.48550/arXiv.2412.09416) | 专业求解与教学并不等价，提供诊断、脚手架、指导与评价分类 | 外部 benchmark 辅助比较，本地中文高中多模态/多轮数据仍必需 |
| [Bastani et al., PNAS (2025)](https://doi.org/10.1073/pnas.2422633122) | 近千名高中学生的实地实验，直接生成式帮助可能损伤无辅助表现，教师设计的提示约束缓解风险 | 单学校数学任务，非当代所有模型的普遍结论。禁止把短期答对率当学习增益；注意该研究的更正记录 |

## 4. 工程与竞品调研

- [Anthropic, Building effective agents](https://www.anthropic.com/research/building-effective-agents)：区分代码定义路径的 workflow 与模型动态控制工具的 agent；建议从简单 augmented LLM 开始，只有实际评估证明收益才增加复杂度。数学导师的用户交互不可预测，模型应掌握对话策略，权限/状态/工具失败则由工程保障。不是教育有效性的实验证据。
- [Google LearnLM Partner Prompt Guide](https://services.google.com/fh/files/misc/learnlm_prompt_guide.pdf) 与 [Google 教学框架](https://services.google.com/fh/files/misc/googlespedagogicalframework.pdf)：教学角色、适配学生、控制认知负荷、主动学习、元认知；使用教育场景评估提示词。不要把其建议误读为“任何模型都能完全遵从提示词”。
- [Khan Academy 2026 工程报告](https://blog.khanacademy.org/how-khan-academy-is-building-a-better-ai-tutor-our-most-recent-learnings/)：公开报告其生产实验，缩短 math agent 输出平均减少 3 秒，关注学生已做推导而非全部后续解答再减少约 0.4 秒并将提前泄题降低 50%；注入学习历史使下一题独立正确率报告提高 3.4%。这是厂商实验，不是本项目预期数值。值得借鉴按需验证、结构化学习上下文、独立下一题指标。
- [MathDial](https://github.com/eth-nlped/mathdial) 和 [MathTutorBench](https://github.com/eth-lre/mathtutorbench)：可作为测试语料、教学动作与评估标准的来源；不能直接代替中文高中课程实测。
- [ScaffoldLM 实现](https://github.com/BNU-ERC-ITEA/ScaffoldLM)：可以研究上下文记忆与教学策略，不要求替换现有运行时。

## 5. 研究结论

强模型使减少教学规则成为合理工程假设；证据更支持「以模型指令和上下文为中心，按需要引入可验证状态/工具」，而不是从规则系统直接跳到无约束聊天，或为了显得先进实现整套复杂树。ToST 提醒我们支持多解法及路径切换；Khanmigo 提醒我们延迟与独立迁移；StratL/ScaffoldLM/Hey Chat 提醒我们结构可能有价值，但应由最小的证据状态开始。具体采纳深度必须由本项目同模型对照决定。
