"""teaching_agent_v1 状态模型与完成闸门测试（Task 1）。

覆盖：占位里程碑、证据写入边界、完成闸门只认必需事实、讲授记录可计入完成但
revealed 不算掌握、持久化载荷形状、公开快照剔除私有交互规格。
"""

import pytest

from app.skills.socratic_solver.teaching_agent.state import (
    ENGINE,
    SCHEMA_VERSION,
    add_evidence,
    display_milestone_label,
    evaluate_finish,
    load_state,
    mark_revealed,
    new_state,
    persist_payload,
    public_snapshot,
    record_step_outcome,
    record_taught,
    set_milestones,
)

QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]


def _state(count: int = 1) -> dict:
    return new_state("已知 f(x)=((sin x−cos x)sin2x)/sin x。", sub_questions=QUESTIONS[:count])


def _seeded(count: int = 1) -> dict:
    st = _state(count)
    milestones = [
        {
            "id": f"m{i + 1}",
            "sub_question_id": f"q{i + 1}",
            "label": f"目标 {i + 1}",
            "required_facts": [fact],
            "source_step_indices": [i],
        }
        for i, fact in enumerate(["x != k*pi", "T = pi"][:count])
    ]
    set_milestones(st, milestones)
    return st


def test_new_state_has_one_placeholder_milestone_per_sub_question():
    st = _state(2)
    assert st["engine"] == ENGINE
    assert st["schema_version"] == SCHEMA_VERSION
    assert st["problem"]["text"].startswith("已知 f(x)")
    assert [q["id"] for q in st["problem"]["sub_questions"]] == ["q1", "q2"]
    assert [m["id"] for m in st["milestones"]] == ["m1", "m2"]
    assert [m["sub_question_id"] for m in st["milestones"]] == ["q1", "q2"]
    for milestone in st["milestones"]:
        assert milestone["status"] == "open"
        assert milestone["required_facts"] == []
        assert milestone["source_step_indices"] == []
    # 未播种参考解时只有一个占位里程碑，也必须拒绝 complete
    single = _state(0)
    assert len(single["milestones"]) == 1
    assert single["milestones"][0]["sub_question_id"] is None
    assert evaluate_finish(single)["allowed"] is False


def test_final_answer_closes_single_remaining_equation_mismatch():
    st = _state(1)
    set_milestones(
        st,
        [
            {"id": "m1", "label": "几何关系", "required_facts": ["|FA|=a+c"]},
            {"id": "m2", "label": "代入求 e", "required_facts": ["3e^2-4e=0"]},
        ],
    )
    add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim="|FA|=a+c",
        kind="fact",
        status="valid",
        verification="student_text",
        assistance="independent",
    )
    add_evidence(
        st,
        message_id="msg-2",
        milestone_id="m2",
        claim="e=4/3",
        kind="fact",
        status="valid",
        verification="student_text",
        assistance="independent",
    )

    # 没有权威最终答案时仍拒绝（不能凭猜测收口）。
    assert evaluate_finish(st)["allowed"] is False
    # 学生写出权威最终答案，只剩一个中间等式未逐字命中：允许收口。
    gate = evaluate_finish(st, final_answer=r"\frac{4}{3}")
    assert gate == {"allowed": True, "status": "complete", "missing": []}

    # 证据未记到 e=4/3，但学生消息本身写了权威答案，同样允许收口。
    st2 = _state(1)
    set_milestones(
        st2,
        [
            {"id": "m1", "label": "几何关系", "required_facts": ["|FA|=a+c"]},
            {"id": "m2", "label": "代入求 e", "required_facts": ["3e^2-4e=0"]},
            {"id": "m3", "label": "最终答案", "required_facts": ["e=4/3"]},
        ],
    )
    add_evidence(
        st2,
        message_id="msg-1",
        milestone_id="m1",
        claim="|FA|=a+c",
        kind="fact",
        status="valid",
        verification="student_text",
        assistance="independent",
    )
    gate2 = evaluate_finish(
        st2,
        final_answer=r"\frac{4}{3}",
        student_message="完整结论：代入得 3e^3+2e^2-5e-4=0，由 e>1 得 e=4/3。",
    )
    assert gate2 == {"allowed": True, "status": "complete", "missing": []}

    # 模型常把 \frac{4}{3} 写成 \frac43；也必须识别为同一答案。
    gate3 = evaluate_finish(
        st2,
        final_answer=r"\frac43",
        student_message="完整结论：F(-c,0)，A(a,0)，|FA|=a+c，|AP|=√3(a+c)，代入得 3e^3+2e^2-5e-4=0，由 e>1 得 e=4/3。",
    )
    assert gate3 == {"allowed": True, "status": "complete", "missing": []}


def test_display_milestone_label_strips_truncated_tex():
    # 旧 fallback 的 assertion[:40] 会得到未闭合 TeX；展示层只留中文语义。
    assert display_milestone_label(
        r"代入双曲线方程得 $\frac{(a+3c)^2}{4a^2}-...$",
        "第4步",
    ).startswith("代入双曲线方程得")
    assert display_milestone_label("$$((a+3c)/(2a))^", "第4步") == "第4步"
    assert display_milestone_label("确定焦点与离心率定义", "第1步") == "确定焦点与离心率定义"
    # 数学片段被剥掉后只剩连接词/标点：不能当里程碑名。
    assert display_milestone_label("中，故，，从而", "第3步") == "第3步"


def test_add_evidence_requires_existing_milestone_and_real_message_id():
    st = _state(1)
    with pytest.raises(ValueError):
        add_evidence(
            st,
            message_id="",
            milestone_id="m1",
            claim="x ≠ kπ",
            kind="fact",
            status="valid",
            verification="sympy_checked",
            assistance="independent",
        )
    with pytest.raises(ValueError):
        add_evidence(
            st,
            message_id="msg-1",
            milestone_id="m99",
            claim="x ≠ kπ",
            kind="fact",
            status="valid",
            verification="sympy_checked",
            assistance="independent",
        )
    with pytest.raises(ValueError):
        # fact 类证据必须绑定已有里程碑；strategy 才能不绑定
        add_evidence(
            st,
            message_id="msg-1",
            milestone_id=None,
            claim="先展开 sin2x",
            kind="fact",
            status="valid",
            verification="model",
            assistance="independent",
        )
    with pytest.raises(ValueError):
        add_evidence(
            st,
            message_id="msg-1",
            milestone_id="m1",
            claim="x ≠ kπ",
            kind="fact",
            status="guessed",
            verification="model",
            assistance="independent",
        )

    record = add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim="x ≠ kπ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    assert record["id"] == "e1"
    assert record["message_id"] == "msg-1"
    assert record["status"] == "valid"
    assert st["student_evidence"] == [record]

    strategy = add_evidence(
        st,
        message_id="msg-1",
        milestone_id=None,
        claim="先展开 sin2x",
        kind="strategy",
        status="valid",
        verification="model",
        assistance="independent",
    )
    assert strategy["milestone_id"] is None

    # 同一条消息、同 kind、同归一化 claim 去重
    duplicate = add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim=" x  !=  k*pi ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    assert duplicate["id"] == "e1"
    assert len(st["student_evidence"]) == 2


def test_evaluate_finish_rejects_milestones_without_required_facts():
    st = _state(1)
    result = evaluate_finish(st)
    assert result["allowed"] is False
    assert result["status"] == "in_progress"
    assert result["missing"]
    assert "m1" in "".join(result["missing"])

    # 只有部分里程碑播种了事实也不允许完成
    set_milestones(
        st,
        [
            {
                "id": "m1",
                "sub_question_id": "q1",
                "label": "定义域",
                "required_facts": ["x != k*pi"],
                "source_step_indices": [0],
            }
        ],
    )
    add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim="x ≠ kπ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    assert evaluate_finish(st)["allowed"] is True

    st2 = _state(2)
    set_milestones(
        st2,
        [
            {
                "id": "m1",
                "sub_question_id": "q1",
                "label": "定义域",
                "required_facts": ["x != k*pi"],
                "source_step_indices": [0],
            },
            {
                "id": "m2",
                "sub_question_id": "q2",
                "label": "周期",
                "required_facts": [],
                "source_step_indices": [],
            },
        ],
    )
    add_evidence(
        st2,
        message_id="msg-1",
        milestone_id="m1",
        claim="x ≠ kπ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    partial = evaluate_finish(st2)
    assert partial["allowed"] is False
    assert "m2" in "".join(partial["missing"])


def test_evaluate_finish_accepts_all_required_facts_with_valid_evidence():
    st = _seeded(2)
    add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim="x ≠ kπ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    add_evidence(
        st,
        message_id="msg-2",
        milestone_id="m2",
        claim="T = π",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="hinted",
    )
    result = evaluate_finish(st)
    assert result == {"allowed": True, "status": "complete", "missing": []}


def test_taught_claim_counts_for_completion_but_revealed_does_not_master():
    taught = _seeded(1)
    record_taught(taught, message_id="msg-1", milestone_id="m1", claim="x != k*pi")
    assert taught["taught_claims"][0]["claim"] == "x != k*pi"
    assert taught["milestones"][0]["assistance"] == "taught"
    assert evaluate_finish(taught) == {"allowed": True, "status": "complete", "missing": []}

    revealed = _seeded(1)
    add_evidence(
        revealed,
        message_id="msg-1",
        milestone_id="m1",
        claim="x != k*pi",
        kind="fact",
        status="valid",
        verification="solution_shown",
        assistance="revealed",
    )
    hidden = evaluate_finish(revealed)
    assert hidden["allowed"] is False
    assert hidden["status"] == "revealed"

    marked = _seeded(1)
    mark_revealed(marked, ["m1"], "msg-9")
    assert marked["milestones"][0]["assistance"] == "revealed"
    assert marked["disclosure"]["revealed_milestones"] == ["m1"]
    assert evaluate_finish(marked)["status"] == "revealed"


def test_persist_payload_is_engine_and_ta_only():
    st = _state(1)
    payload = persist_payload(st)
    assert payload == {
        "engine": ENGINE,
        "ta": st,
        "stage": "",
        "phase": "guiding",
    }


def test_public_snapshot_strips_private_interaction_spec():
    st = _seeded(1)
    st["pending_interaction"] = {
        "form": "choice",
        "prompt": "下面哪个等式成立？",
        "spec": {
            "options": [
                {"id": "a", "text": "sin2x = sin x"},
                {"id": "b", "text": "sin2x = 2sinxcosx"},
            ],
            "correct_ids": ["b"],
            "_correct": "b",
        },
        "allow_text_fallback": True,
        "private": {"correct_ids": ["b"], "rubric": "内部评分说明"},
    }
    st["milestones"][0]["source_step_indices"] = [0, 2]
    snapshot = public_snapshot(st)
    assert snapshot["engine"] == ENGINE
    interaction = snapshot["pending_interaction"]
    assert interaction["form"] == "choice"
    assert interaction["prompt"] == "下面哪个等式成立？"
    assert [option["id"] for option in interaction["spec"]["options"]] == ["a", "b"]
    assert "private" not in interaction
    assert "correct_ids" not in interaction["spec"]
    assert "_correct" not in interaction["spec"]
    assert all("source_step_indices" not in milestone for milestone in snapshot["milestones"])
    assert all("required_facts" not in milestone for milestone in snapshot["milestones"])


def test_load_state_backfills_defaults_and_does_not_trust_status_values():
    raw = {
        "engine": ENGINE,
        "ta": {
            "problem": {"text": "题目", "sub_questions": [{"id": "q1", "label": "第(1)问"}]},
            "milestones": [
                {
                    "id": "m1",
                    "sub_question_id": "q1",
                    "label": "定义域",
                    "required_facts": ["x != k*pi"],
                    "status": "mastered",
                    "assistance": "teleported",
                }
            ],
            "student_evidence": [
                {
                    "id": "e1",
                    "message_id": "msg-1",
                    "milestone_id": "m1",
                    "claim": "x ≠ kπ",
                    "kind": "fact",
                    "status": "totally_valid",
                    "verification": "model",
                    "assistance": "independent",
                }
            ],
        },
    }
    st = load_state(raw)
    assert st["milestones"][0]["status"] == "open"
    assert st["milestones"][0]["assistance"] == "independent"
    assert st["student_evidence"] == []
    assert st["budget"]["turns_limit"] == 30
    assert st["disclosure"] == {"revealed_milestones": [], "blocked_leaks": 0}
    assert load_state(None)["engine"] == ENGINE


def test_last_interaction_round_trips_for_designer_dedupe():
    st = new_state("题目")
    st["last_interaction"] = {"form": "expr_input", "prompt": "第(1)问收尾：写出 P", "step_no": 11}
    restored = load_state(persist_payload(st))
    assert restored["last_interaction"] == {
        "form": "expr_input",
        "prompt": "第(1)问收尾：写出 P",
        "step_no": 11,
    }


def test_record_step_outcome_counts_same_step_and_resets_on_valid():
    st = new_state("题目")
    first = record_step_outcome(st, key="微步骤A", verdict="invalid")
    second = record_step_outcome(st, key="微步骤A", verdict="partial")
    other = record_step_outcome(st, key="微步骤B", verdict="invalid")
    valid = record_step_outcome(st, key="微步骤B", verdict="valid")

    assert first["failures"] == 1
    assert second["failures"] == 2
    assert other["failures"] == 1  # 换步骤重新计数
    assert valid["failures"] == 0

    st["step_attempts"] = second
    restored = load_state(persist_payload(st))
    assert restored["step_attempts"]["failures"] == 2
    assert restored["step_attempts"]["last_verdict"] == "partial"


def test_step_attempts_streak_survives_micro_step_renames():
    st = new_state("题目")
    record_step_outcome(st, key="微步骤A", verdict="invalid")
    second = record_step_outcome(st, key="微步骤B", verdict="invalid")
    third = record_step_outcome(st, key="微步骤C", verdict="invalid")
    assert second["failures"] == 1
    assert third["streak"] == 3
    assert third["last_verdict"] == "invalid"
