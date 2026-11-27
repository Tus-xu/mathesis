"""知识图谱服务层（student-guided-solving-v2 DESIGN §4.1）

从 growth_router 抽出的前置链能力，供 growth_router（GraphView 四端点）与
socratic_solver（detour 前置回溯）函数级复用——不建第二套图谱服务（AGENTS.md §2.4）。

- prereq_chain：kp_prerequisites 反向 BFS（深度 ≤4），只消费 status='approved' 边
  （DESIGN §4.2：未审批 draft 边不参与引导回溯）；
- locate_gap：缺口定位（同 growth_router deps/recommend 的 weakest_prereq 口径，
  _MASTERY_LOW=0.4）；**编码空间未对齐时目标 kp 在边表零邻接 → ERROR 告警并返回
  zero_adjacency 标记，调用方（detour）必须降级为强制加档兜底，绝不静默空转**；
- assert_code_alignment：kp_prerequisites 全部 DISTINCT 码对 knowledge_points.code 的
  JOIN 覆盖率（DESIGN §4.2 步骤 2 / A15）——种子脚本 100% 阻断用。

不做一次全图重建；边数据四步走（课标骨架/LLM 提议/审批/行为反推）见 DESIGN §4.2。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.growth import KpPrerequisite
from app.models.knowledge_point import KnowledgePoint

logger = structlog.get_logger(__name__)

# 与 growth_router._MASTERY_LOW 同口径（DESIGN §4.1 缺口定位判据）
MASTERY_LOW = 0.4


@dataclass
class GapResult:
    """locate_gap 结果：gap 为 None 表示链上无 <threshold 祖先（不绕行，强制加档）；
    zero_adjacency=True 表示目标 kp 在前置边表零邻接（编码未对齐/边缺失）——
    必须告警并降级，不得当作「无缺口」静默放行。behavior_signal=True 表示缺口由
    判答行为信号（judge.hypothesis_kp）指定而非静默掌握度（DESIGN §4.4 G3）。"""

    kp_code: str
    chain: list[str] = field(default_factory=list)
    chain_detail: list[dict] = field(default_factory=list)
    gap_kp: str | None = None
    gap_name: str | None = None
    gap_mastery: float | None = None
    zero_adjacency: bool = False
    behavior_signal: bool = False


async def approved_prereq_edges(db: AsyncSession) -> list[tuple[str, str]]:
    """全部已审批前置依赖边 (kp_code, prereq_code)。

    status 列由 sgv2_kp_graph_extension 迁移引入；存量种子边全部 approved。
    测试库由 Base.metadata.create_all 建表，同样带该列。
    """
    rs = await db.execute(
        select(KpPrerequisite.kp_code, KpPrerequisite.prereq_code).where(
            KpPrerequisite.status == "approved"
        )
    )
    return [(a, b) for a, b in rs.all()]


def prereq_chain(edges: list[tuple[str, str]], kp_code: str, max_depth: int = 4) -> list[str]:
    """沿 kp_prerequisites 反向 BFS（深度 ≤4），返回有序去重的前置链（不含起点）。

    逻辑与原 growth_router._prereq_chain 一致（KEEP，router 改薄封装后共用）。
    """
    adj: dict[str, list[str]] = {}
    for code, prereq in edges:
        adj.setdefault(code, []).append(prereq)
    chain: list[str] = []
    visited = {kp_code}
    frontier = [kp_code]
    for _ in range(max_depth):
        nxt = []
        for node in frontier:
            for pre in adj.get(node, []):
                if pre not in visited:
                    visited.add(pre)
                    chain.append(pre)
                    nxt.append(pre)
        if not nxt:
            break
        frontier = nxt
    return chain


def _bounded_prereq_dfs(
    adj: dict[str, list[dict]],
    names: dict[str, str],
    material_codes: set[str],
    root: str,
    *,
    max_depth: int = 3,
    max_paths: int = 48,
    branch: int = 4,
) -> list[list[dict]]:
    """前置 DAG 的有界 DFS（`prereq_paths` 与课标 `curriculum_prereq_paths` 共用）。

    `adj` 是已加载的 code → [{code, confidence, evidence}] 邻接表；只保留在
    `material_codes` 里（有可教学材料）的节点、每跳最多 `branch` 条、总路径
    `max_paths` 条，带环保护。返回项：depth/kp_code/kp_name/confidence/
    evidence/via/has_material；按路径长度与置信度降序取前 `max_paths` 条。
    加载边/名称/材料的查询留在各调用方，不在本函数做 IO。
    """
    paths: list[list[dict]] = []

    def dfs(node: str, path: list[dict], seen: set[str]) -> None:
        if path:
            paths.append(list(path))
            if len(paths) >= max_paths * 4:
                return
        if len(path) >= max_depth:
            return
        cands = [
            edge
            for edge in adj.get(node, [])
            if edge["code"] not in seen
            and edge["code"] != root
            and edge["code"] in material_codes
        ]
        cands.sort(key=lambda edge: (-edge["confidence"], edge["code"]))
        for edge in cands[:branch]:
            item = {
                "depth": len(path) + 1,
                "kp_code": edge["code"],
                "kp_name": names.get(edge["code"]) or edge["code"],
                "confidence": edge["confidence"],
                "evidence": edge["evidence"],
                "via": node,
                "has_material": True,
            }
            dfs(edge["code"], [*path, item], {*seen, edge["code"]})

    dfs(root, [], {root})
    paths.sort(key=lambda p: (len(p), sum(float(x["confidence"]) for x in p)), reverse=True)
    return paths[:max_paths]


async def prereq_paths(
    db: AsyncSession,
    kp_code: str,
    *,
    max_depth: int = 3,
    max_paths: int = 48,
    branch: int = 4,
) -> list[list[dict]]:
    """从目标知识点出发的**连贯**前置路径（每条路径逐跳相连，不跨层拼接）。

    `prereq_layers` 是 BFS 扁平分层：同一深度可能来自不同父节点，取“每层一个”
    会拼出一条并不存在的链。回溯弹层要讲给学生听，必须是真实路径，因此这里
    做有界 DFS（每跳最多 branch 条、总路径 max_paths 条），只保留有教材切片的
    可教学节点。返回项：depth/kp_code/kp_name/confidence/evidence/via。
    """
    from app.models.chunk import Chunk
    from app.models.knowledge_doc import KnowledgeDoc

    edge_rows = (
        await db.execute(
            select(
                KpPrerequisite.kp_code,
                KpPrerequisite.prereq_code,
                KpPrerequisite.confidence,
                KpPrerequisite.evidence,
            ).where(KpPrerequisite.status == "approved")
        )
    ).all()
    adj: dict[str, list[dict]] = {}
    all_codes: set[str] = set()
    for code, pre, conf, evidence in edge_rows:
        adj.setdefault(code, []).append(
            {
                "code": pre,
                "confidence": float(conf or 0.5),
                "evidence": evidence or "",
            }
        )
        all_codes.add(code)
        all_codes.add(pre)
    if not adj:
        return []

    names = await kp_name_map(db, list(all_codes))
    kp_rows = (
        await db.execute(
            select(KnowledgePoint.code, KnowledgePoint.id).where(
                KnowledgePoint.code.in_(list(all_codes))
            )
        )
    ).all()
    code_by_id = {pid: code for code, pid in kp_rows}
    material_ids: set = set()
    chunk_rows = (
        await db.execute(
            select(Chunk.kp_ids)
            .join(KnowledgeDoc, Chunk.doc_id == KnowledgeDoc.id)
            .where(
                Chunk.deleted_at.is_(None),
                KnowledgeDoc.deleted_at.is_(None),
                KnowledgeDoc.source_type == "textbook",
            )
        )
    ).all()
    for (kp_ids,) in chunk_rows:
        for pid in kp_ids or []:
            material_ids.add(pid)
    material_codes = {code_by_id[pid] for pid in material_ids if pid in code_by_id}

    return _bounded_prereq_dfs(
        adj,
        names,
        material_codes,
        kp_code,
        max_depth=max_depth,
        max_paths=max_paths,
        branch=branch,
    )


async def kp_name_map(db: AsyncSession, codes: list[str | None]) -> dict[str, str]:
    """码 → 名称（与 growth 服务同职责的轻量版；None/空码跳过）。"""
    valid = [c for c in codes if c]
    if not valid:
        return {}
    rs = await db.execute(
        select(KnowledgePoint.code, KnowledgePoint.name).where(KnowledgePoint.code.in_(valid))
    )
    return dict(rs.all())


async def load_mastery_by_code(db: AsyncSession, user_id: uuid.UUID) -> dict[str, float | None]:
    """用户全量掌握度 {kp_code: mastery}（复用 growth 服务聚合层的查询口径）。"""
    from app.services import growth as growth_svc

    rows = await growth_svc.load_mastery_rows(db, user_id)
    return {r["kp_code"]: (float(r["mastery"]) if r["mastery"] is not None else None) for r in rows}


async def locate_gap(
    db: AsyncSession,
    user_id: uuid.UUID,
    kp_code: str,
    *,
    threshold: float = MASTERY_LOW,
    exclude: set[str] | None = None,
    prefer_kp: str | None = None,
) -> GapResult:
    """缺口定位（DESIGN §3.5 ① / §4.4 G3 / G10 outer-fringe）。

    - G3 双信号：prefer_kp（判答行为信号 judge.hypothesis_kp 归一后的编码）命中该 kp
      的 approved 前置链且未被排除时，**优先以它为缺口**（行为信号 > 静默掌握度，
      调研 R5——学生这轮恰恰在这里出错）；不在链上则回落静默掌握度口径。
    - G10 outer-fringe（ALEKS ready-to-learn 语义）：候选限定为「自身 <threshold 且
      直接前置（approved 一跳邻域）全部 ≥threshold 或已被 exclude/无前置」的节点，
      平手取 BFS 最近者；无 ready 候选（BFS ≤4 截断导致真根不在链内等）退回旧的
      「最低掌握度、BFS 最近」口径——保证仍可绕行，绝不静默空转。
    - exclude：已试过的缺口 kp 集合（detour 沿链退层重试时排除）。
    - 零邻接（编码空间未对齐/边缺失）→ ERROR 告警（附覆盖率）+ zero_adjacency 标记；
      调用方必须降级为「强制加档」兜底，绝不静默空转冒充已绕行。
    """
    result = GapResult(kp_code=kp_code)
    exclude = exclude or set()
    edges = await approved_prereq_edges(db)
    has_adjacency = any(code == kp_code for code, _ in edges)
    chain_codes = prereq_chain(edges, kp_code)
    result.chain = chain_codes

    if not has_adjacency:
        coverage = await assert_code_alignment(db)
        logger.error(
            "kp_graph.zero_adjacency",
            kp_code=kp_code,
            edge_coverage=coverage.get("coverage"),
            detail="目标知识点在前置边表零邻接（编码空间未对齐或边缺失），detour 必须降级为强制加档",
        )
        result.zero_adjacency = True
        return result

    mastery_by_code = await load_mastery_by_code(db, user_id)
    names = await kp_name_map(db, chain_codes)
    # G3：行为信号命中前置链 → 直接定向该缺口（chain_detail 仍给全链，供微课衔接）
    if prefer_kp and prefer_kp != kp_code and prefer_kp in chain_codes and prefer_kp not in exclude:
        names_all = await kp_name_map(db, [prefer_kp])
        result.gap_kp = prefer_kp
        result.gap_name = names_all.get(prefer_kp) or prefer_kp
        result.gap_mastery = mastery_by_code.get(prefer_kp)
        result.behavior_signal = True
        result.chain_detail = [
            {"kp_code": c, "kp_name": names.get(c), "mastery": mastery_by_code.get(c), "depth": d}
            for d, c in enumerate(chain_codes, start=1)
            if c not in exclude
        ]
        return result

    # 每个节点的直接前置（approved 一跳邻域）——outer-fringe ready 判定用，零新查询
    direct_prereqs: dict[str, list[str]] = {}
    for code, pre in edges:
        direct_prereqs.setdefault(code, []).append(pre)

    def _ready(p: str) -> bool:
        if p in exclude:
            return True  # 已试过补课的前置不再阻塞（退层语义）
        m = mastery_by_code.get(p)
        return m is not None and m >= threshold

    candidates: list[tuple[bool, int, float, str]] = []  # (ready, depth, mastery, code)
    for depth, code in enumerate(chain_codes, start=1):
        if code in exclude:
            continue  # 已试过的缺口不再作为候选（沿链退层重试语义，DESIGN §3.5③）
        m = mastery_by_code.get(code)
        val = m if m is not None else 0.0  # 未学按 0 计（deps 端点同口径）
        result.chain_detail.append(
            {"kp_code": code, "kp_name": names.get(code), "mastery": m, "depth": depth}
        )
        if val < threshold:
            candidates.append(
                (all(_ready(p) for p in direct_prereqs.get(code) or []), depth, val, code)
            )
    if not candidates:
        return result  # 全链达标 → 无缺口
    ready = [c for c in candidates if c[0]]
    if ready:
        # outer-fringe：ready 候选中取 BFS 最近者（weakest_depth 口径不变）
        _, depth, val, code = min(ready, key=lambda t: (t[1], t[2]))
    else:
        # 无 ready 候选（链被 BFS ≤4 截断、真根不在链内等）→ 退回旧口径保证可绕行
        logger.info(
            "kp_graph.outer_fringe_empty_fallback",
            kp_code=kp_code,
            candidates=len(candidates),
        )
        _, depth, val, code = min(candidates, key=lambda t: (t[2], t[1]))
    result.gap_kp = code
    result.gap_name = names.get(code)
    result.gap_mastery = val
    return result


async def assert_code_alignment(db: AsyncSession) -> dict:
    """编码对齐校验（A15）：kp_prerequisites 全部 DISTINCT 码对 knowledge_points.code
    的 JOIN 覆盖率。种子脚本覆盖率 <100% 应 fail 阻断；返回 {total, missing, coverage}。"""
    edge_rs = await db.execute(select(KpPrerequisite.kp_code).distinct())
    edge_codes = {r[0] for r in edge_rs.all()}
    edge_rs2 = await db.execute(select(KpPrerequisite.prereq_code).distinct())
    edge_codes |= {r[0] for r in edge_rs2.all()}
    if not edge_codes:
        return {"total": 0, "missing": [], "coverage": 1.0}
    kp_rs = await db.execute(select(KnowledgePoint.code))
    kp_codes = {r[0] for r in kp_rs.all()}
    missing = sorted(edge_codes - kp_codes)
    coverage = (len(edge_codes) - len(missing)) / len(edge_codes)
    return {"total": len(edge_codes), "missing": missing, "coverage": round(coverage, 4)}


async def prereq_layers(
    db: AsyncSession, kp_code: str, *, max_depth: int = 3
) -> list[dict]:
    """分层前置链（供知识回溯弹层）：返回每个上游节点的深度/边置信度/是否有教材切片。

    与 `locate_gap` 共用 approved 边口径，但不做掌握度筛选——回溯是教学动作，
    目标可以是“学生这次卡住的知识点”的直接前置，而不是只看 mastery<0.4。
    `has_material` 由教材切片（knowledge_docs.source_type='textbook' + chunks.kp_ids）
    决定；没有教材材料的节点不能作为补课层（避免“图谱红点无法教学”）。
    """
    from app.models.chunk import Chunk
    from app.models.knowledge_doc import KnowledgeDoc

    edge_rows = (
        await db.execute(
            select(
                KpPrerequisite.kp_code,
                KpPrerequisite.prereq_code,
                KpPrerequisite.confidence,
                KpPrerequisite.evidence,
            ).where(KpPrerequisite.status == "approved")
        )
    ).all()
    adj: dict[str, list[dict]] = {}
    for code, pre, conf, evidence in edge_rows:
        adj.setdefault(code, []).append(
            {"code": pre, "confidence": float(conf or 0.5), "evidence": evidence or ""}
        )
    # 节点名
    codes: set[str] = set()
    frontier = [kp_code]
    visited = {kp_code}
    levels: list[dict] = []
    for depth in range(1, max_depth + 1):
        nxt: list[str] = []
        for node in frontier:
            for edge in sorted(adj.get(node, []), key=lambda e: (-e["confidence"], e["code"])):
                pre = edge["code"]
                if pre in visited:
                    continue
                visited.add(pre)
                levels.append(
                    {
                        "depth": depth,
                        "kp_code": pre,
                        "confidence": edge["confidence"],
                        "evidence": edge["evidence"],
                        "via": node,
                    }
                )
                codes.add(pre)
                nxt.append(pre)
        if not nxt:
            break
        frontier = nxt
    if not levels:
        return []

    name_rows = (
        await db.execute(
            select(KnowledgePoint.code, KnowledgePoint.name).where(
                KnowledgePoint.code.in_(codes)
            )
        )
    ).all()
    names = {c: n for c, n in name_rows}
    kp_rows = (
        await db.execute(
            select(KnowledgePoint.code, KnowledgePoint.id).where(
                KnowledgePoint.code.in_(codes)
            )
        )
    ).all()
    id_to_code = {pid: code for code, pid in kp_rows}
    material_ids: set = set()
    chunk_rows = (
        await db.execute(
            select(Chunk.kp_ids)
            .join(KnowledgeDoc, Chunk.doc_id == KnowledgeDoc.id)
            .where(
                Chunk.deleted_at.is_(None),
                KnowledgeDoc.deleted_at.is_(None),
                KnowledgeDoc.source_type == "textbook",
            )
        )
    ).all()
    for (kp_ids,) in chunk_rows:
        for pid in kp_ids or []:
            material_ids.add(pid)
    for item in levels:
        code = item["kp_code"]
        pid = next((p for p, c in id_to_code.items() if c == code), None)
        item["kp_name"] = names.get(code) or code
        item["has_material"] = bool(pid and pid in material_ids)
    return levels
