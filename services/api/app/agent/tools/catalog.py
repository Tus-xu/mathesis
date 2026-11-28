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

#: 默认注册的工具实例。Task 5+ 在此追加真实实现（当前为空，无占位空壳）。
DEFAULT_TOOLS: tuple[StudentTool, ...] = ()


def build_default_registry(
    *, tools: Iterable[StudentTool] | None = None
) -> StudentToolRegistry:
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