"""任务工具：``classroom.create``（P4）与占位 ``lesson.deck.generate``。

设计约束（计划 Task 14 / AGENTS.md §2.3 §2.4 §19）：

- **只调用现有机制**：本模块是 :mod:`app.services.task_runner` 的薄适配器——用真实的
  ``create_task`` 在库内落 ``classroom.session`` 任务行并 ``spawn`` 现有后台执行流。
  **不新建队列、不新建生成内核**（教学课堂生成内核仍是 ``task_handlers_classroom``）。
- **任务 = 长写操作**：``kind="task"``（映射 butler ``ToolRisk.WRITE`` + 幂等必需），
  ``requires_confirmation=True``。未获用户确认时只返回确认卡，**绝不建任务**。
- **幂等**：``create_task`` 自带幂等键；本工具按
  ``(会话, 用户消息, course_id)`` 派生稳定键，同一回合重放命中已有行、不重复下单。
- **参数不全先澄清**：无 ``course_id`` 时列出该生**可见**课程出澄清卡；一门课都没有（或
  取课程失败）则如实 ``failed``，不编造业务参数。
- **不伪造产物**：``classroom.create`` 只回 ``pending`` + ``task_id``，本期不产出 PPTX；
  ``lesson.deck.generate`` 为占位能力，恒 ``unavailable``，绝不返回任何 PPTX artifact。
- **用户隔离**：建任务前按 ``_course_visibility_clause`` 校验课程对该生可见，他人课程一律拒绝。

``ActorContext`` 不携带 ``client_msg_id``（服务端请求上下文）；本工具经
``args.client_msg_id`` 接收它用于幂等键，缺失时回退 ``ctx.trace_id``。
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.models.database import async_session_factory
from app.services import task_runner

#: 课堂生成任务类型（与 task_handlers_classroom / task_runner._HANDLER_LABELS 对齐）。
CLASSROOM_TASK_KIND = "classroom.session"
#: 任务中心落地页（真实产物生成后由通知 carry 具体 /dual/{id}）。
TASK_JUMP = "/tasks"


def _parse_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


# ====================================================================== #
#  classroom.create
# ====================================================================== #


class ClassroomCreateArgs(BaseModel):
    """``classroom.create`` 输入。

    ``course_id`` 缺省 → 列出可见课程出澄清卡；``topic`` 可选主题；
    ``confirmed`` 由服务端在用户确认后注入；``client_msg_id`` 用于幂等键。
    """

    course_id: str | None = Field(default=None, description="要生成课堂的课程 id（可选）")
    topic: str | None = Field(default=None, max_length=200, description="课堂主题（可选）")
    confirmed: bool = Field(default=False, description="用户是否已明确确认生成课堂")
    client_msg_id: str | None = Field(
        default=None, max_length=128, description="当前用户回合 id（服务端注入，用于幂等）"
    )


class ClassroomCreate:
    """为选定课程创建双师课堂后台任务（任务工具，需确认 + 幂等）。"""

    name = "classroom.create"
    kind = "task"
    requires_confirmation = True
    description = (
        "为某门课程生成双师课堂：course_id=已选课程资料，topic=主题可选；"
        "缺 course_id 会先列出可选课程供澄清；生成在后台进行，完成后通知。"
    )
    input_schema = ClassroomCreateArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession | None = None
    ) -> ToolResult:
        user_uuid = _parse_uuid(getattr(ctx, "user_id", None))
        if user_uuid is None:
            return ToolResult(status="failed", error="invalid_user_id")

        course_id = str(getattr(args, "course_id", "") or "").strip()
        topic = str(getattr(args, "topic", "") or "").strip() or None

        # 无课程：先澄清（列出可见课程）；无课/取课失败则如实 failed。
        if not course_id:
            return await self._clarify_courses(user_uuid, db)

        course_uuid = _parse_uuid(course_id)
        if course_uuid is None:
            return ToolResult(status="failed", error=f"invalid_course_id: {course_id[:60]}")

        async with async_session_factory() as session:
            course = await _get_visible_course(session, course_uuid, user_uuid)
            if course is None:
                return ToolResult(status="failed", error="course_not_found_or_not_visible")

            # 未确认：返回确认卡，绝不建任务。
            if getattr(args, "confirmed", False) is not True:
                return ToolResult(
                    status="pending",
                    data={
                        "requires_confirmation": True,
                        "course_id": str(course_uuid),
                        "course_title": course.title,
                        "topic": topic,
                    },
                    cards=[_confirm_card(course, topic)],
                )

            idempotency_key = _idempotency_key(ctx, args, course_uuid)
            task, created = await task_runner.create_task(
                session,
                user_id=user_uuid,
                role=str(getattr(ctx, "role", None) or "student"),
                kind=CLASSROOM_TASK_KIND,
                payload={"course_id": str(course_uuid), "topic": topic},
                idempotency_key=idempotency_key,
            )
            task_id = str(task.id)
            # create_task 只在业务事务内 flush；必须先 commit 再 spawn（后台 runner 独立会话）。
            await session.commit()
            if created:
                task_runner.spawn(task)

        return ToolResult(
            status="pending",
            data={
                "task_id": task_id,
                "kind": CLASSROOM_TASK_KIND,
                "created": created,
                "jump": TASK_JUMP,
                "course_id": str(course_uuid),
                "topic": topic,
            },
            object_ref={"task_id": task_id},
        )

    async def _clarify_courses(
        self, user_uuid: uuid.UUID, db: AsyncSession | None
    ) -> ToolResult:
        try:
            courses = await _list_visible_courses(db, user_uuid)
        except Exception as exc:  # noqa: BLE001 - 取课失败要如实说明，不伪造课程
            return ToolResult(
                status="failed",
                error=f"course_listing_failed: {type(exc).__name__}",
                data={"message": "暂时无法读取课程列表，请稍后在双师课堂重试。"},
            )

        if not courses:
            return ToolResult(
                status="failed",
                error="no_visible_courses",
                data={"message": "你还没有可用的课程资料，请先在双师课堂上传或选择课程。"},
            )

        items = [
            {"course_id": str(course.id), "title": course.title, "status": course.status}
            for course in courses
        ]
        return ToolResult(
            status="pending",
            data={"requires_clarification": True, "courses": items},
            cards=[_clarify_card(items)],
        )


# ====================================================================== #
#  lesson.deck.generate（占位 · 恒 unavailable）
# ====================================================================== #


class LessonDeckGenerateArgs(BaseModel):
    course_id: str | None = Field(default=None, description="课程 id（可选）")
    topic: str | None = Field(default=None, max_length=200, description="课件主题（可选）")


class LessonDeckGenerate:
    """教学课件生成占位能力：本期未实现，恒返回 ``unavailable``。

    契约已登记但能力未开放，**不得**伪造 completed，也**绝不**返回任何 PPTX artifact。
    """

    name = "lesson.deck.generate"
    kind = "task"
    requires_confirmation = True
    description = (
        "生成教学课件（当前版本未开放，本工具恒返回 unavailable，请勿向用户承诺生成课件）。"
    )
    input_schema = LessonDeckGenerateArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession | None = None
    ) -> ToolResult:  # noqa: ARG002 - 占位能力，忽略入参
        return ToolResult(
            status="unavailable",
            data={"capability": "lesson.deck.generate", "available": False},
            error="lesson_deck_generate_unavailable",
        )


# ====================================================================== #
#  内部工具函数
# ====================================================================== #


def _idempotency_key(ctx: ActorContext, args: BaseModel, course_uuid: uuid.UUID) -> str:
    """任务幂等键：``(会话, 用户消息, course_id)`` 稳定派生，同回合重放命中同一任务。"""
    client_msg_id = str(getattr(args, "client_msg_id", None) or "").strip()
    turn_id = client_msg_id or str(getattr(ctx, "trace_id", None) or "")
    raw = f"classroom.create|{ctx.conversation_id}|{turn_id}|{course_uuid}"
    return ("classroom.create:" + hashlib.sha256(raw.encode("utf-8")).hexdigest())[:160]


def _visible_courses_stmt(user_uuid: uuid.UUID):
    """构造「该生可见课程」查询（复用 course_router 的唯一可见性口径，不复制 SQL）。"""
    from sqlalchemy import select

    from app.domains.classroom.course_router import _course_visibility_clause
    from app.models.course import Course

    return (
        select(Course)
        .where(Course.deleted_at.is_(None), _course_visibility_clause(user_uuid))
        .order_by(Course.created_at.desc())
        .limit(50)
    )


async def _list_visible_courses(db: AsyncSession | None, user_uuid: uuid.UUID) -> list:
    stmt = _visible_courses_stmt(user_uuid)
    if db is not None:
        rows = (await db.execute(stmt)).scalars().all()
        return list(rows)
    async with async_session_factory() as session:
        rows = (await session.execute(stmt)).scalars().all()
        return list(rows)


async def _get_visible_course(
    db: AsyncSession, course_id: uuid.UUID, user_uuid: uuid.UUID
):
    """取该生可见课程；不可见/已删返回 ``None``（用户隔离，不泄漏他人课程）。"""
    from sqlalchemy import select

    from app.domains.classroom.course_router import _course_visibility_clause
    from app.models.course import Course

    return await db.scalar(
        select(Course).where(
            Course.id == course_id,
            Course.deleted_at.is_(None),
            _course_visibility_clause(user_uuid),
        )
    )


def _confirm_card(course: Any, topic: str | None) -> dict[str, Any]:
    """生成课堂的可点击确认卡（携带真实课程标题与主题，不是死卡）。"""
    return {
        "card_type": "classroom_create_confirm",
        "kind": "classroom_create",
        "course_id": str(course.id),
        "course_title": course.title,
        "topic": topic,
        "actions": [
            {"action": "classroom.create.confirm", "label": "生成双师课堂", "style": "primary"},
            {"action": "classroom.create.cancel", "label": "先不生成", "style": "ghost"},
        ],
    }


def _clarify_card(items: list[dict[str, Any]]) -> dict[str, Any]:
    """列出可选课程的澄清卡（真实课程项 + 选择动作，不是死卡）。"""
    return {
        "card_type": "classroom_create_clarify",
        "kind": "classroom_create",
        "message": "请选择要生成双师课堂的课程",
        "courses": items,
        "actions": [
            {"action": "classroom.create.select", "label": "选择课程", "style": "primary"},
        ],
    }


__all__ = [
    "CLASSROOM_TASK_KIND",
    "ClassroomCreate",
    "ClassroomCreateArgs",
    "LessonDeckGenerate",
    "LessonDeckGenerateArgs",
]
