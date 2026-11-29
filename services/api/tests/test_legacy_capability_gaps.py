"""旧编排层退休后的能力缺口回归哨兵（capability gaps）。

删除旧 ``precheck`` / ``IntentRouter`` 后，平台页面直达与对话内视频推荐在
**student_agent 引擎**下出现真实能力缺口（不是测试问题）：

1. 页面直达：旧预检把「打开错题本 / 练题中心」确定性翻译为 ``action(open_page)``；
   student_agent 默认工具目录（``app/agent/tools/catalog.py``）没有页面跳转工具，
   只能靠模型自由文本，无法保证真实跳转。
2. 视频推荐：``ChatSkill`` 有 bilibili 检索 + ``video_cards`` 产卡能力，但
   student_agent 默认工具目录没有视频检索工具，新引擎下无法产卡。

平台地图（``app/services/platform_context.match_platform_item``）本身仍完好，
所以保留下面的通过用例；真正缺失的 agent 接线用 ``xfail(strict=True)`` 冻结：
能力一旦补齐，严格 xfail 会转为失败，提醒更新这两个哨兵（而不是静默删除）。
"""

import pytest

from app.agent.tools.catalog import build_default_registry
from app.services.platform_context import match_platform_item


def _public_tool_names() -> set[str]:
    return {schema["function"]["name"] for schema in build_default_registry().all_schemas()}


def test_platform_map_still_resolves_error_book_and_practice():
    """平台地图映射仍可用（chat/butler 侧数据源未丢）。"""
    error_book = match_platform_item("打开错题本")
    assert error_book is not None and error_book["key"] == "error-book"
    assert error_book["to"] == "/student/error-book"

    practice = match_platform_item("打开练题中心")
    assert practice is not None and practice["key"] == "lab"
    assert practice["to"] == "/student/practice-lab"


@pytest.mark.xfail(
    strict=True,
    reason="capability gap：student_agent 默认工具目录缺页面跳转工具，"
    "「打开错题本/练题中心」无法在 agent 引擎下产出真实 open_page action",
)
def test_student_agent_exposes_page_navigation_tool():
    names = _public_tool_names()
    assert any("navigate" in name or "open_page" in name for name in names), names


@pytest.mark.xfail(
    strict=True,
    reason="capability gap：student_agent 默认工具目录缺视频检索/推荐工具，"
    "新 agent 引擎下无法产出 video_cards（ChatSkill 的产卡能力未被 agent 复用）",
)
def test_student_agent_exposes_video_recommendation_tool():
    names = _public_tool_names()
    assert any("video" in name or "bilibili" in name for name in names), names
