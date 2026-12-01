"""版式完整性回归：列表条目只允许**全部落位**或显式 LayoutFitError。

背景（2026-12-01 真实导出）：definition supporting 只渲染前 2-5 条、derivation
只渲染前 6 条、takeaway 每列只渲染 6 条，其余被静默丢弃；页图/PPTX 看起来正常，
但“五个关键点”只剩 2-3 条，QA 也未拦截。本测试锁定：所有条目必须出现在元素中。
"""
from __future__ import annotations

import pytest

from presenton_adapter.engine.layout_resolver import (
    LayoutFitError,
    prim_definition,
    prim_derivation,
    prim_prompt,
    prim_takeaway,
)


def _texts(els) -> str:
    return "\n".join(str(e.text) for e in els)


def test_definition_supporting_places_every_item() -> None:
    supporting = [f"第{i}条关键点：x={i}" for i in range(1, 12)]
    els = prim_definition("定义横幅", supporting, 0.9, 1.5, 11.5, 4.9, {})
    body = _texts(els)
    for item in supporting:
        assert item in body, f"definition supporting 丢了条目: {item}"


def test_takeaway_places_every_item_in_two_columns() -> None:
    items = [f"要点 {i}：这是用于检验完整落位的文本" for i in range(1, 13)]
    els = prim_takeaway(items, 0.9, 1.5, 11.5, 4.9, {}, n_cols=2)
    body = _texts(els)
    for item in items:
        assert item in body, f"takeaway 丢了条目: {item}"


def test_derivation_places_every_step() -> None:
    steps = [f"第 {i} 步：完成一个推导动作" for i in range(1, 15)]
    els = prim_derivation(steps, 0.9, 1.5, 11.5, 4.9, {})
    body = _texts(els)
    for i, item in enumerate(steps, start=1):
        assert item in body, f"derivation 丢了步骤: {item}"
        assert f"{i}. {item}" in body


def test_prompt_places_every_hint() -> None:
    hints = [f"提示 {i}：先观察再归纳" for i in range(1, 9)]
    els = prim_prompt("题干", hints, 0.9, 1.5, 11.5, 4.9, {})
    body = _texts(els)
    for item in hints:
        assert item in body, f"prompt 丢了提示: {item}"


def test_impossible_layout_raises_instead_of_dropping() -> None:
    impossible = [f"超长条目 {i}：" + "很长的内容" * 8 for i in range(30)]
    with pytest.raises(LayoutFitError):
        prim_takeaway(impossible, 0.9, 1.5, 11.5, 0.6, {}, n_cols=1)


def test_derivation_does_not_double_number() -> None:
    steps = ["1. 列表：取五个关键点", "2. 描点：描出五个点", "3. 连线：光滑曲线连接"]
    els = prim_derivation(steps, 0.9, 1.5, 11.5, 4.9, {})
    body = _texts(els)
    assert "1. 1." not in body
    assert "2. 2." not in body
    assert "1. 列表：取五个关键点" in body
