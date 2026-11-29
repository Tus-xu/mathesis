"""学生端默认工具目录。

Task 3 只建立目录骨架：工具实现分别落在 ``learner.py`` / ``knowledge.py`` /
``practice.py`` / ``errors.py`` / ``tutor.py`` / ``tasks.py`` / ``learning.py``
（计划 Task 5–8、14）。后续 Task 把实现追加进 :data:`DEFAULT_TOOLS`（或由
调用方显式传入 ``tools=``），本模块不自行创建空壳工具，避免“能力看起来存在
但未实现”（§8 UI Reality Contract）。

目录与模型可见性由 :class:`app.agent.tools.base.StudentToolRegistry` 统一裁决：
``kind="internal"`` 永不进入 ``all_schemas()``。
"""

from __future__ import annotations

from collections.abc import Iterable

from app.agent.tools.base import StudentTool, StudentToolRegistry
from app.agent.tools.errors import ErrorSave
from app.agent.tools.graph import KnowledgePrerequisites
from app.agent.tools.knowledge import KnowledgeRetrieve
from app.agent.tools.learner import LearnerGetProfile
from app.agent.tools.learning import LearningRecordEvidence
from app.agent.tools.platform import PlatformOpenPage
from app.agent.tools.practice import PracticeGenerateVariant
from app.agent.tools.problem import ProblemInspect
from app.agent.tools.tasks import ClassroomCreate, LessonDeckGenerate
from app.agent.tools.tutor import TutorContinue, TutorStart
from app.agent.tools.video import VideoRecommend

#: 默认注册的工具实例。
#: Task 5 首批只读工具：learner.get_profile / knowledge.retrieve / problem.inspect；
#: Task 6 写工具：error.save（需确认 + DB 幂等）；
#: Task 7 internal 工具：learning.record_evidence（仅经 event_bus.emit 单一入口写，
#: ``kind="internal"`` → 不进入 ``all_schemas()``，模型不可见）。
#: Task 8 委托工具：tutor.start / tutor.continue（委托 socratic 轮次，只转交
#: card/figure/action/status 事件，kind="read" 视角）。
#: Task 14 任务工具：classroom.create（kind=task，真实建 classroom.session 任务行）；
#: lesson.deck.generate（占位能力，恒返回 unavailable，绝不伪造 PPTX）。
#: 后续 Task 继续追加；无功能空壳（§8 UI Reality Contract）——未实现能力如实 unavailable。
DEFAULT_TOOLS: tuple[StudentTool, ...] = (
    LearnerGetProfile(),
    KnowledgeRetrieve(),
    KnowledgePrerequisites(),
    ProblemInspect(),
    PracticeGenerateVariant(),
    PlatformOpenPage(),
    VideoRecommend(),
    ErrorSave(),
    LearningRecordEvidence(),
    TutorStart(),
    TutorContinue(),
    ClassroomCreate(),
    LessonDeckGenerate(),
)


def build_default_registry(*, tools: Iterable[StudentTool] | None = None) -> StudentToolRegistry:
    """构造学生工具注册表。

    Args:
        tools: 显式指定的工具集合；缺省使用 :data:`DEFAULT_TOOLS`。
            显式传入主要用于测试与按场景装配（例如 readiness 检查）。
    """
    registry = StudentToolRegistry()
    for tool in DEFAULT_TOOLS if tools is None else tools:
        registry.register(tool)
    return registry


__all__ = ["DEFAULT_TOOLS", "build_default_registry"]
