"""RV19 · 教育科研后端域（数据集 / 分析 / 发现 / 知识包 / 审核）。

对外入口是 Task 4 的 `education_router`；本包只暴露域模型与输入 schema，
不直接依赖 FastAPI。
"""

from __future__ import annotations

from . import models  # noqa: F401  register tables on import

__all__ = ["models"]
