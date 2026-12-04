"""RV19 · 教育科研端点集成测试（真实 PostgreSQL + HTTP TestClient）。

覆盖任务书要求的行为：

1. 跨项目 / 跨租户一律 404（与"项目不存在"同形，避免探测）；
2. 数据集 → 分析 → 发现 → 知识包完整创建链，分析结果来自 Task 3 的
   `run_analysis`（`result.status` 决定行 `status`）；
3. 审核：`checks` 必须恰为三项布尔；`approve` 且全 true 才 `approved`，
   任一 false / 缺项 / 多项 → 422；`reject` → `rejected`；
4. 发布：仅 `approved` 可发布；重复发布幂等返回同一行；
5. 列表 / 单条读取。

所有断言走真实 HTTP + 真实库（Alembic `upgrade head`），不是 mock。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from research_vnext.core.db.engine import session_scope
from research_vnext.core.education.models import EducationReviewRow
from tests.conftest import auth_headers, make_access_context

BASE = "/api/research-vnext"

#: 足够让 `run_analysis` 形成结论的聚合（小样本规则 n>=30）。
AGGREGATES = {
    "kps": [
        {"code": "A1", "name": "函数单调性", "mastery": 0.41, "n": 48},
        {"code": "A2", "name": "导数应用", "mastery": 0.77, "n": 52},
    ],
    "errors": [
        {"type": "计算错误", "count": 35},
        {"type": "审题错误", "count": 12},
    ],
    "gaps": [
        {"from": "A1", "to": "A2", "gap": 0.55, "count": 40},
    ],
    "trend": {
        "labels": ["w1", "w2", "w3"],
        "series": [{"name": "平均分", "values": [61.0, 65.5, 68.0]}],
    },
}


def _create_project(client, ctx, name: str = "教育科研测试项目") -> str:
    r = client.post(
        f"{BASE}/projects",
        json={"name": name, "client_request_id": f"rv19-{uuid.uuid4().hex[:12]}"},
        headers=auth_headers(ctx),
    )
    assert r.status_code == 201, r.text
    return r.json()["project"]["id"]


def _create_dataset(client, ctx, project_id, **over):
    payload = {
        "name": "高一单元学情快照",
        "source": "student_learning",
        "window_start": "2026-09-01T00:00:00Z",
        "window_end": "2026-10-01T00:00:00Z",
        "sample_size": 120,
        "record_count": 980,
        "kps_count": 2,
        "variables": [{"name": "mastery", "type": "float", "description": "掌握度"}],
        "aggregates": AGGREGATES,
        "version": "v1",
        "status": "ready",
    }
    payload.update(over)
    return client.post(
        f"{BASE}/projects/{project_id}/edu/datasets",
        json=payload,
        headers=auth_headers(ctx),
    )


def _chain(client, ctx, project_id):
    """建出 dataset → analysis → finding → pack，返回各 id。"""
    d = _create_dataset(client, ctx, project_id)
    assert d.status_code == 201, d.text
    dataset_id = d.json()["dataset"]["id"]

    a = client.post(
        f"{BASE}/projects/{project_id}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "mastery", "params": {}},
        headers=auth_headers(ctx),
    )
    assert a.status_code == 201, a.text
    analysis_id = a.json()["analysis"]["id"]

    f = client.post(
        f"{BASE}/projects/{project_id}/edu/findings",
        json={
            "analysis_id": analysis_id,
            "title": "函数单调性最薄弱",
            "claim": "A1 掌握度显著低于 A2。",
            "evidence": [{"analysis_id": analysis_id, "metric": "mastery", "value": 0.41}],
            "applicability": "高一上学期",
            "suggestions": ["增加单调性变式训练"],
            "limitations": ["相关观察，不构成因果"],
        },
        headers=auth_headers(ctx),
    )
    assert f.status_code == 201, f.text
    finding_id = f.json()["finding"]["id"]

    p = client.post(
        f"{BASE}/projects/{project_id}/edu/knowledge-packs",
        json={
            "finding_id": finding_id,
            "title": "单调性补强知识包",
            "claim": "先补单调性再进入导数应用。",
            "evidence": [{"analysis_id": analysis_id, "metric": "mastery", "value": 0.41}],
            "applicability": "高一上学期",
            "suggestions": ["2 课时变式训练"],
            "limitations": ["基于单校样本"],
        },
        headers=auth_headers(ctx),
    )
    assert p.status_code == 201, p.text
    pack_id = p.json()["pack"]["id"]
    return {
        "dataset_id": dataset_id,
        "analysis_id": analysis_id,
        "finding_id": finding_id,
        "pack_id": pack_id,
    }


@pytest.fixture()
def ctx_a():
    return make_access_context()


@pytest.fixture()
def ctx_b():
    return make_access_context()


@pytest.fixture()
def project_a(client, ctx_a):
    return _create_project(client, ctx_a, "A 项目")


# --------------------------------------------------------------------------
# 隔离：跨项目 / 跨租户 404
# --------------------------------------------------------------------------


def test_cross_project_dataset_returns_404(client, ctx_a, ctx_b, project_a) -> None:
    """他人（不同 tenant / actor）读 A 项目 → 404，与项目不存在同形。"""
    resp = client.get(
        f"{BASE}/projects/{project_a}/edu/datasets",
        headers=auth_headers(ctx_b),
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_dataset_of_other_project_is_404(client, ctx_a, project_a) -> None:
    """同一 owner/tenant 的另一个项目不得读到 A 项目的数据集。"""
    project_b = _create_project(client, ctx_a, "B 项目")
    d = _create_dataset(client, ctx_a, project_a)
    assert d.status_code == 201, d.text
    dataset_id = d.json()["dataset"]["id"]

    resp = client.get(
        f"{BASE}/projects/{project_b}/edu/datasets/{dataset_id}",
        headers=auth_headers(ctx_a),
    )
    assert resp.status_code == 404, resp.text

    # 列表也必须是空的（过滤生效，而不是仅单条查询）
    listing = client.get(
        f"{BASE}/projects/{project_b}/edu/datasets", headers=auth_headers(ctx_a)
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["items"] == []


def test_cross_tenant_write_is_404(client, ctx_a, ctx_b, project_a) -> None:
    resp = _create_dataset(client, ctx_b, project_a)
    assert resp.status_code == 404, resp.text


# --------------------------------------------------------------------------
# 创建链：dataset → analysis → finding → pack
# --------------------------------------------------------------------------


def test_create_chain_and_read_back(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)

    got_ds = client.get(
        f"{BASE}/projects/{project_a}/edu/datasets/{ids['dataset_id']}",
        headers=auth_headers(ctx_a),
    )
    assert got_ds.status_code == 200, got_ds.text
    assert got_ds.json()["dataset"]["status"] == "ready"

    got_an = client.get(
        f"{BASE}/projects/{project_a}/edu/analyses/{ids['analysis_id']}",
        headers=auth_headers(ctx_a),
    )
    assert got_an.status_code == 200, got_an.text
    analysis = got_an.json()["analysis"]
    assert analysis["status"] == "ok"
    assert analysis["result"]["kind"] == "mastery"
    assert [s["code"] for s in analysis["result"]["series"]] == ["A1", "A2"]

    got_pack = client.get(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}",
        headers=auth_headers(ctx_a),
    )
    assert got_pack.status_code == 200, got_pack.text
    assert got_pack.json()["pack"]["status"] == "draft"

    packs = client.get(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs",
        headers=auth_headers(ctx_a),
    )
    assert packs.status_code == 200, packs.text
    assert [p["id"] for p in packs.json()["items"]] == [ids["pack_id"]]

    findings = client.get(
        f"{BASE}/projects/{project_a}/edu/findings",
        headers=auth_headers(ctx_a),
    )
    assert findings.status_code == 200, findings.text
    assert [f["id"] for f in findings.json()["items"]] == [ids["finding_id"]]


def test_analysis_insufficient_when_sample_too_small(client, ctx_a, project_a) -> None:
    d = _create_dataset(
        client,
        ctx_a,
        project_a,
        aggregates={"kps": [{"code": "A1", "name": "函数", "mastery": 0.4, "n": 5}]},
    )
    assert d.status_code == 201, d.text
    dataset_id = d.json()["dataset"]["id"]

    r = client.post(
        f"{BASE}/projects/{project_a}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "mastery", "params": {}},
        headers=auth_headers(ctx_a),
    )
    assert r.status_code == 201, r.text
    assert r.json()["analysis"]["status"] == "insufficient"
    assert r.json()["analysis"]["result"]["series"] == []


def test_list_analyses_empty(client, ctx_a, project_a) -> None:
    resp = client.get(
        f"{BASE}/projects/{project_a}/edu/analyses", headers=auth_headers(ctx_a)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"items": []}


def test_list_analyses_returns_created_rows(client, ctx_a, project_a) -> None:
    ds = _create_dataset(client, ctx_a, project_a)
    dataset_id = ds.json()["dataset"]["id"]

    first = client.post(
        f"{BASE}/projects/{project_a}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "mastery"},
        headers=auth_headers(ctx_a),
    )
    second = client.post(
        f"{BASE}/projects/{project_a}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "errors"},
        headers=auth_headers(ctx_a),
    )
    first_id = first.json()["analysis"]["id"]
    second_id = second.json()["analysis"]["id"]

    resp = client.get(
        f"{BASE}/projects/{project_a}/edu/analyses", headers=auth_headers(ctx_a)
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    # created_at desc：后创建的在前
    assert [it["id"] for it in items] == [second_id, first_id]
    assert {it["kind"] for it in items} == {"mastery", "errors"}


def test_list_analyses_does_not_leak_other_project(client, ctx_a, project_a) -> None:
    ds = _create_dataset(client, ctx_a, project_a)
    dataset_id = ds.json()["dataset"]["id"]
    made = client.post(
        f"{BASE}/projects/{project_a}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "mastery"},
        headers=auth_headers(ctx_a),
    )
    assert made.status_code == 201, made.text

    project_b = _create_project(client, ctx_a, "B 项目")
    resp = client.get(
        f"{BASE}/projects/{project_b}/edu/analyses", headers=auth_headers(ctx_a)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["items"] == []


def test_analysis_unknown_kind_is_422(client, ctx_a, project_a) -> None:
    d = _create_dataset(client, ctx_a, project_a)
    dataset_id = d.json()["dataset"]["id"]
    r = client.post(
        f"{BASE}/projects/{project_a}/edu/analyses",
        json={"dataset_id": dataset_id, "kind": "causal", "params": {}},
        headers=auth_headers(ctx_a),
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "INVALID_INPUT"


def test_finding_with_analysis_from_other_project_is_404(client, ctx_a, project_a) -> None:
    other = _create_project(client, ctx_a, "别处项目")
    ds = _create_dataset(client, ctx_a, other)
    ds_id = ds.json()["dataset"]["id"]
    an = client.post(
        f"{BASE}/projects/{other}/edu/analyses",
        json={"dataset_id": ds_id, "kind": "mastery"},
        headers=auth_headers(ctx_a),
    )
    foreign_analysis = an.json()["analysis"]["id"]

    r = client.post(
        f"{BASE}/projects/{project_a}/edu/findings",
        json={"analysis_id": foreign_analysis, "title": "t", "claim": "c"},
        headers=auth_headers(ctx_a),
    )
    assert r.status_code == 404, r.text


# --------------------------------------------------------------------------
# 审核
# --------------------------------------------------------------------------


def test_review_requires_all_checks(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/review",
        headers=auth_headers(ctx_a),
        json={
            "checks": {
                "authenticity": True,
                "math_correctness": False,
                "applicability": True,
            },
            "decision": "approve",
        },
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "INVALID_INPUT"

    # 失败的审核不得改变包状态或留下审核行
    got = client.get(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}",
        headers=auth_headers(ctx_a),
    )
    assert got.json()["pack"]["status"] == "draft"
    with session_scope() as db:
        rows = db.execute(
            select(EducationReviewRow).where(
                EducationReviewRow.pack_id == uuid.UUID(ids["pack_id"])
            )
        ).scalars().all()
    assert rows == []


@pytest.mark.parametrize(
    "checks",
    [
        # 缺项
        {"authenticity": True, "math_correctness": True},
        # 多项
        {
            "authenticity": True,
            "math_correctness": True,
            "applicability": True,
            "novelty": True,
        },
    ],
)
def test_review_rejects_missing_or_extra_checks(client, ctx_a, project_a, checks) -> None:
    ids = _chain(client, ctx_a, project_a)
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/review",
        headers=auth_headers(ctx_a),
        json={"checks": checks, "decision": "approve"},
    )
    assert resp.status_code == 422, resp.text


def test_review_approve_writes_review_and_approves(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    actor_id = uuid.UUID(ctx_a["actor_id"])
    tenant_id = uuid.UUID(ctx_a["tenant_id"])

    ok_checks = {
        "authenticity": True,
        "math_correctness": True,
        "applicability": True,
    }
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/review",
        headers=auth_headers(ctx_a),
        json={"checks": ok_checks, "decision": "approve", "note": "教研组复核通过"},
    )
    assert resp.status_code == 200, resp.text
    pack = resp.json()["pack"]
    assert pack["status"] == "approved"
    assert pack["review_checks"] == ok_checks
    # 审核人来自网关注入的 AccessContext actor_id（不编造显示名）。
    assert pack["reviewer"] == ctx_a["actor_id"]

    with session_scope() as db:
        rows = db.execute(
            select(EducationReviewRow).where(
                EducationReviewRow.pack_id == uuid.UUID(ids["pack_id"])
            )
        ).scalars().all()
    assert len(rows) == 1
    assert rows[0].tenant_id == tenant_id
    assert rows[0].project_id == uuid.UUID(project_a)
    assert rows[0].actor_id == actor_id
    assert rows[0].decision == "approve"
    assert rows[0].checks == ok_checks


def test_review_reject_sets_rejected(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/review",
        headers=auth_headers(ctx_a),
        json={
            "checks": {
                "authenticity": True,
                "math_correctness": False,
                "applicability": True,
            },
            "decision": "reject",
            "note": "数学正确性不达标",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["pack"]["status"] == "rejected"


# --------------------------------------------------------------------------
# 发布
# --------------------------------------------------------------------------


def test_publish_before_approved_is_409(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/publish",
        headers=auth_headers(ctx_a),
        json={"knowledge_doc_id": str(uuid.uuid4())},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "INVALID_TRANSITION"


def test_publish_requires_knowledge_doc_id(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    _review_all_true(client, ctx_a, project_a, ids["pack_id"])
    resp = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/publish",
        headers=auth_headers(ctx_a),
        json={},
    )
    assert resp.status_code == 422, resp.text


def test_publish_is_idempotent(client, ctx_a, project_a) -> None:
    ids = _chain(client, ctx_a, project_a)
    _review_all_true(client, ctx_a, project_a, ids["pack_id"])
    doc_id = str(uuid.uuid4())

    first = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/publish",
        headers=auth_headers(ctx_a),
        json={"knowledge_doc_id": doc_id},
    )
    assert first.status_code == 200, first.text
    pack = first.json()["pack"]
    assert pack["status"] == "published"
    assert pack["knowledge_doc_id"] == doc_id

    # 重复发布（即使 body 换了 id）也返回原行、保留首次 id
    again = client.post(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{ids['pack_id']}/publish",
        headers=auth_headers(ctx_a),
        json={"knowledge_doc_id": str(uuid.uuid4())},
    )
    assert again.status_code == 200, again.text
    assert again.json()["pack"]["id"] == pack["id"]
    assert again.json()["pack"]["knowledge_doc_id"] == doc_id
    assert again.json()["pack"]["status"] == "published"


def test_get_missing_pack_is_404(client, ctx_a, project_a) -> None:
    resp = client.get(
        f"{BASE}/projects/{project_a}/edu/knowledge-packs/{uuid.uuid4()}",
        headers=auth_headers(ctx_a),
    )
    assert resp.status_code == 404, resp.text


def _review_all_true(client, ctx, project_id, pack_id) -> None:
    resp = client.post(
        f"{BASE}/projects/{project_id}/edu/knowledge-packs/{pack_id}/review",
        headers=auth_headers(ctx),
        json={
            "checks": {
                "authenticity": True,
                "math_correctness": True,
                "applicability": True,
            },
            "decision": "approve",
        },
    )
    assert resp.status_code == 200, resp.text
