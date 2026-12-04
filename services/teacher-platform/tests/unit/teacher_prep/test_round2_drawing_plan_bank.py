"""Round2 小型回归：绘图目标解析、教案图片 schema、题库映射。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.domains.bank.real_exam_router import _map_item, _map_type
from app.teacher_prep.conversation.drawing_insert import resolve_drawing_target
from app.teacher_prep.specs.lesson_plan_schema import LessonPlanFigure


def _slide(sid: str, title: str):
    return SimpleNamespace(id=sid, title=title, teaching_goal=title)


def test_resolve_drawing_target_prefers_page_number():
    slides = [_slide("s1", "导入"), _slide("s2", "例题"), _slide("s3", "小结")]
    page, slide = resolve_drawing_target("请插到第 2 页例题下方", slides)
    assert page == 2 and slide.id == "s2"


def test_resolve_drawing_target_requires_unique_title():
    slides = [_slide("s1", "例题精讲"), _slide("s2", "例题精讲")]
    assert resolve_drawing_target("放到例题精讲", slides) is None


def test_lesson_plan_figure_validates_anchor_and_sha():
    fig = LessonPlanFigure(
        asset_id="asset-1",
        object_key="lesson-plans/s1/a.png",
        sha256="a" * 64,
        width=1280,
        height=960,
        anchor_stage="example",
        caption="对应 PPT 第 3 页",
    )
    assert fig.anchor_stage == "example"
    with pytest.raises(ValidationError):
        LessonPlanFigure(
            asset_id="asset-1",
            object_key="x",
            sha256="a" * 64,
            width=1,
            height=1,
            anchor_stage="wizard",
        )


def test_real_exam_mapping_preserves_provenance_and_type():
    item = _map_item(
        {
            "id": "q1",
            "stem": "题干",
            "q_type": "blank",
            "difficulty": "hard",
            "source": "2014新课标",
            "year": 2014,
            "is_real_exam": True,
            "kp_codes": ["kp1"],
            "kp_names": ["函数"],
        }
    )
    assert item["id"] == "qb:q1"
    assert item["q_type"] == "fill"
    assert item["year"] == 2014
    assert item["has_image"] is False
    assert _map_type("solution") == "solve"
