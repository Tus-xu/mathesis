"""意图路由决策类型（kernel/router.py）

旧对话编排层（IntentRouter 的 L0/L2/L2b/L3 三路信号合并、slash 命令表、
置信度闸门与 ADR-022 影子评测）已随 retire spike 删除；本模块只保留新旧引擎
共享的 ``RouteDecision`` 数据类。
"""

from dataclasses import dataclass, field


@dataclass
class RouteDecision:
    """路由决策结果"""

    skill_id: str  # 命中的 skill，"chat" 为兜底
    confidence: float  # 0~1
    params: dict = field(default_factory=dict)  # Function Calling 抽出的参数
    need_clarify: bool = False  # True 时主链路转澄清分支
    clarify_question: str = ""
    clarify_options: list[str] = field(default_factory=list)
