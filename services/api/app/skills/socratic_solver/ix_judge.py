"""免打字交互形式的确定性判定器（CHAIN-DESIGN §5.1-5.9 / B2）

九种交互形式（annotate/triage/restate_check/sequence/route_commit/assemble/
cloze/errorhunt/selfex）各一个同步纯函数判定器，产物与 _judge 的 judge dict
**九字段同构**（verdict/misconception/feedback_hint/error_move/evidence_quote/
probe_question/uptake/hypothesis_kp/via）——汇入 main._on_attempt 既有分流后，
假设队列、学情回写、错题本、轮次预算、bypass、progress 卡全部零改动复用。

纪律：
- 判定器只消费 spec（后端留存完整版，含 `_` 前缀私有答案键）与 payload（学生回传）；
- 下发前端的 spec 由 main 剥离 `_` 前缀键（防作弊，与「选项正确项不下发」同款纪律）；
- 全部确定性（零 LLM 零 DB）；assemble 的 sympy 异步升级与 lasso 多模态判定在
  main._on_interact 层做（判定器返回 needs_symbolic 标记）；
- 任何解析异常 → verdict="clarification"（退文本通道，永不白屏）。
"""

from __future__ import annotations

from typing import Any

from app.skills.socratic_solver.mathcheck import first_divergence
from app.skills.socratic_solver.parsing import normalize_for_compare


def _base(verdict: str, *, via: str, **extra: Any) -> dict:
    """_judge 九字段同构基座（缺省 None 与 _parse_judge 对齐）"""
    d = {
        "verdict": verdict,
        "misconception": None,
        "feedback_hint": None,
        "error_move": None,
        "evidence_quote": None,
        "probe_question": None,
        "uptake": None,
        "hypothesis_kp": None,
        "via": via,
        "form_detail": {},
    }
    d.update(extra)
    return d


def _clarification(via: str, note: str) -> dict:
    return _base("clarification", via=via, feedback_hint=note)


def _interval_f1(selected: list, targets: list) -> float:
    """区间集合 F1（tokens 模式 annotate：选中区间 vs 标准区间）"""
    sel = {tuple(x) for x in selected if isinstance(x, (list, tuple)) and len(x) == 2}
    tgt = {tuple(x) for x in targets if isinstance(x, (list, tuple)) and len(x) == 2}
    if not sel and not tgt:
        return 1.0
    if not sel or not tgt:
        return 0.0
    tp = len(sel & tgt)
    p = tp / len(sel)
    r = tp / len(tgt)
    return 2 * p * r / (p + r) if (p + r) else 0.0


# ========== §5.1 annotate 圈点标注 ==========


def judge_annotate(spec: dict, payload: dict) -> dict:
    mode = str(spec.get("mode") or "tokens")
    if mode == "lasso":
        # 多模态判定在 main 层（LLM 15s 超时回落 clarification）；此处只报「待异步」
        return _clarification("ix_annotate", "lasso 圈画需多模态判定，转异步通道")
    targets = spec.get("_targets") or []
    if mode == "figure":
        picked = {str(x) for x in (payload.get("picked_regions") or [])}
        tgt_ids = {str(t.get("id")) for t in targets if isinstance(t, dict)}
        if not tgt_ids:
            return _clarification("ix_annotate", "无命中区域标准，转文本核对")
        hits = picked & tgt_ids
        # 召回优先（漏标是主要失败形态）；precision 高但 recall 低仍算 partial
        recall = len(hits) / len(tgt_ids)
        precision = len(hits) / len(picked) if picked else 0.0
        if recall >= 0.99:
            return _base("correct", via="ix_annotate", uptake="absorbed")
        if recall >= 0.5 and precision > 0:
            missing = sorted(tgt_ids - picked)
            return _base(
                "partial",
                via="ix_annotate",
                misconception=None,
                feedback_hint="还有条件没圈全，追问漏掉的那类",
                probe_question="题干里还有一个关键条件没被你圈到，再读一遍找找？",
                form_detail={"missing_regions": missing},
            )
        return _base(
            "wrong",
            via="ix_annotate",
            misconception="reading",
            feedback_hint="圈点未命中关键条件，读题不完整",
            form_detail={"missing_regions": sorted(tgt_ids - picked)},
        )
    # tokens 模式（确定性 F1）
    f1 = _interval_f1(payload.get("selected_tokens") or [], targets)
    if f1 >= 0.9:
        return _base("correct", via="ix_annotate", uptake="absorbed")
    if f1 >= 0.5:
        return _base(
            "partial",
            via="ix_annotate",
            feedback_hint="划选部分命中，漏了一类条件",
            probe_question="你划的条件里还漏了一类，是哪一类？",
            form_detail={"f1": round(f1, 3)},
        )
    return _base(
        "wrong",
        via="ix_annotate",
        misconception="reading",
        feedback_hint="划选与关键条件基本不重合（审题遗漏）",
        form_detail={"f1": round(f1, 3)},
    )


# ========== §5.2 triage 条件分拣 ==========


def judge_triage(spec: dict, payload: dict) -> dict:
    truth = spec.get("_truth") or {}  # {card_id: bin}
    cards = spec.get("cards") or []
    assignment = payload.get("assignment") or {}
    if not truth or not isinstance(assignment, dict):
        return _clarification("ix_triage", "分拣结果缺失，转文本核对")
    distractor_ids = set(spec.get("_distractors") or [])
    per_card: list[dict] = []
    goal_wrong: list[str] = []
    distractor_wrong: list[str] = []
    wrong_others: list[str] = []
    for c in cards:
        cid = str(c.get("id") or "")
        expect = str(truth.get(cid) or "")
        got = str(assignment.get(cid) or "")
        ok = expect == got and expect
        per_card.append({"id": cid, "expected": expect, "got": got, "ok": ok})
        if ok or not expect:
            continue
        if expect == "要求":
            goal_wrong.append(cid)
        elif cid in distractor_ids:
            distractor_wrong.append(cid)
        else:
            wrong_others.append(cid)
    if all(p["ok"] for p in per_card):
        return _base("correct", via="ix_triage", uptake="absorbed")
    if goal_wrong:
        return _base(
            "wrong",
            via="ix_triage",
            misconception="reading",
            feedback_hint="把「要求什么」放错了栏——目标看错是最重的读题误概念",
            probe_question="题目最后一句问的到底是什么量？再放一次这张卡。",
            form_detail={"per_card": per_card, "goal_wrong": goal_wrong},
        )
    if distractor_wrong:
        return _base(
            "partial",
            via="ix_triage",
            misconception="reading",
            feedback_hint="把无关量当成了已知条件（干扰卡入「已知」栏）",
            probe_question="这张卡在题干里真的被用到了吗？再读一遍它的位置。",
            form_detail={"per_card": per_card, "distractor_as_known": distractor_wrong},
        )
    return _base(
        "partial",
        via="ix_triage",
        feedback_hint="个别卡片分错了栏",
        probe_question="有一张卡放错了栏，看看是哪张？",
        form_detail={"per_card": per_card, "wrong": wrong_others},
    )


# ========== §5.3 restate_check 复述-批改反转 ==========


def judge_restate_check(spec: dict, payload: dict) -> dict:
    flaw_index = spec.get("_flaw_index")
    if flaw_index is None:
        # 本次复述没有可安全掺错（flawed=False）：全对按钮才是正确作答；
        # 仍点某句 = 误报，但不定性为数学误概念（reading 幕不计惩罚）。
        if payload.get("all_correct"):
            return _base("correct", via="ix_restate", uptake="absorbed")
        return _base(
            "wrong",
            via="ix_restate",
            feedback_hint="这次复述其实没有读错——你指出的那句是准确的",
            form_detail={"flaw_index": None, "picked": payload.get("bad_sentence")},
        )
    if payload.get("all_correct"):
        # 实际有错却答「全部正确」→ 学生没听出错误 = 自己的理解同款偏差
        return _base(
            "wrong",
            via="ix_restate",
            misconception="reading",
            feedback_hint="复述里其实有一处读错了，学生没听出来（自身同款偏差）",
            form_detail={"flaw_index": flaw_index},
        )
    try:
        picked = int(payload.get("bad_sentence"))
    except (TypeError, ValueError):
        return _clarification("ix_restate", "挑错位置不可解析，转文本核对")
    if picked == int(flaw_index):
        return _base("correct", via="ix_restate", uptake="absorbed")
    return _base(
        "wrong",
        via="ix_restate",
        misconception="reading",
        feedback_hint="挑错挑到了正确句（误读处没被识别）",
        probe_question="再读一遍你圈的那句和它的前一句，哪句才真的读拧了？",
        form_detail={"flaw_index": flaw_index, "picked": picked},
    )


# ========== §5.4 sequence 步骤排序 / 思路地图 ==========


def _topo_ok(order: list[str], truth_order: list[str], groups: list[list[str]]) -> bool:
    """order 是否为 truth_order 的合法拓扑排列（groups 内成员可互换）"""
    if sorted(order) != sorted(truth_order):
        return False
    # 组约束：组内自由；组间保持 truth_order 中组首次出现的相对顺序
    seq: list[str] = []
    seen: set[str] = set()
    for c in truth_order:
        for g in groups:
            if c in g:
                c = f"grp:{g[0]}"  # noqa: PLW2901 组代表元
                break
        if c not in seen:
            seen.add(c)
            seq.append(c)
    got: list[str] = []
    seen2: set[str] = set()
    for c in order:
        for g in groups:
            if c in g:
                c = f"grp:{g[0]}"  # noqa: PLW2901
                break
        if c not in seen2:
            seen2.add(c)
            got.append(c)
    return got == seq


def judge_sequence(spec: dict, payload: dict) -> dict:
    truth_order = [str(x) for x in spec.get("_truth_order") or []]
    distractors = {str(x) for x in spec.get("_distractors") or []}
    groups = [g for g in (spec.get("_groups") or []) if isinstance(g, list) and len(g) > 1]
    order = [str(x) for x in payload.get("order") or []]
    excluded = {str(x) for x in payload.get("excluded") or []}
    if not truth_order or not order:
        return _clarification("ix_sequence", "排序结果缺失，转文本核对")
    picked_distractors = [c for c in order if c in distractors]
    excluded_ok = excluded == distractors
    if picked_distractors:
        return _base(
            "partial",
            via="ix_sequence",
            misconception="logic",
            feedback_hint="弯路卡被排进了推理链——该步绑定的预设误概念",
            probe_question="你排进去的这张「弯路卡」为什么其实走不通？",
            form_detail={"picked_distractors": picked_distractors, "excluded_ok": excluded_ok},
        )
    if not excluded_ok and distractors:
        return _base(
            "partial",
            via="ix_sequence",
            feedback_hint="干扰卡没有正确识别出来（未排除）",
            probe_question="这堆卡里有一张是弯路，你觉得是哪张？",
            form_detail={"excluded_ok": False, "missing_excluded": sorted(distractors - excluded)},
        )
    if _topo_ok(order, truth_order, groups):
        return _base("correct", via="ix_sequence", uptake="absorbed")
    # 最长正确前缀（拓扑合法意义下：order 前 k 张构成 truth_order 某合法排列的前缀）
    k = 0
    for i in range(min(len(order), len(truth_order))):
        head_ok = _topo_ok(order[: i + 1], truth_order[: i + 1], groups)
        if not head_ok:
            break
        k = i + 1
    if k >= max(1, len(truth_order) - 1):
        return _base(
            "partial",
            via="ix_sequence",
            feedback_hint="最后一张卡位置不对",
            probe_question=f"前 {k} 步都对，最后一张为什么应该放在这里？",
            form_detail={"prefix_ok": k, "n": len(truth_order)},
        )
    if k == 0:
        return _base(
            "wrong",
            via="ix_sequence",
            misconception="logic",
            feedback_hint="第一步推理就排错了（思路链断点在最前面）",
            probe_question="整件事应该先做哪一件？从题目要求倒着推一次。",
            form_detail={"prefix_ok": 0, "n": len(truth_order)},
        )
    return _base(
        "partial",
        via="ix_sequence",
        misconception="logic",
        feedback_hint=f"推理链在第 {k + 1} 张卡处断了",
        probe_question=f"第 {k + 1} 步依赖前面哪一步的结论？把它放到那之后试试。",
        form_detail={"prefix_ok": k, "n": len(truth_order)},
    )


# ========== §5.5 route_commit 押注路线（无对错，记录 + 心智模型编码） ==========


def judge_route_commit(spec: dict, payload: dict) -> dict:
    wager = payload.get("wager")
    routes = spec.get("routes") or []
    route_ids = [str(r.get("id")) for r in routes if isinstance(r, dict)]
    if wager is None or str(wager) not in route_ids:
        return _clarification("ix_route", "押注缺失，转文本核对")
    detail: dict = {"wager": str(wager), "route_ids": route_ids}
    reason_ok = None
    maps_to = None
    reason_options = spec.get("_reason_truth") or []
    if reason_options:
        try:
            ri = int(payload.get("reason"))
            if 0 <= ri < len(reason_options):
                item = reason_options[ri]
                reason_ok = bool(item.get("correct"))
                maps_to = (item.get("maps_to") or {}).get("misconception")
                detail["reason_index"] = ri
        except (TypeError, ValueError):
            detail["reason_missing"] = True
    # 押注本身不判分：no_score 不更新掌握度、不清 stall、不推进步骤。
    # 此前返回 correct 会污染 last_verdict（T3 学生下一步直接撤架成 free_text）。
    return _base(
        "no_score",
        via="ix_route",
        uptake=None,
        form_detail={**detail, "reason_ok": reason_ok, "maps_to": maps_to},
    )


# ========== §5.6 assemble 表达式拼装（确定性优先；sympy 升级在 main 层） ==========


def judge_assemble(spec: dict, payload: dict) -> dict:
    slots = spec.get("slots") or []
    answers = spec.get("_answers") or {}
    distractor_tokens = set(spec.get("_distractor_tokens") or [])
    if not slots or not answers:
        return _clarification("ix_assemble", "拼装答案标准缺失，转文本判答")
    results: list[dict] = []
    all_ok = True
    any_ok = False
    used_distractors: list[str] = []
    for s in slots:
        sid = str(s.get("id") or "")
        got = payload.get(sid) or {}
        latex = str((got.get("latex") if isinstance(got, dict) else got) or "").strip()
        expect = str(answers.get(sid) or "").strip()
        tokens = [str(t) for t in ((got.get("tokens") if isinstance(got, dict) else None) or [])]
        used_distractors += [t for t in tokens if t in distractor_tokens]
        ok = bool(expect) and normalize_for_compare(latex) == normalize_for_compare(expect)
        div = None if ok else first_divergence(expect, latex)
        results.append({"id": sid, "ok": ok, "divergence": div, "got": latex})
        all_ok = all_ok and ok
        any_ok = any_ok or ok
    if used_distractors:
        return _base(
            "wrong",
            via="ix_assemble",
            misconception="concept",
            feedback_hint=f"用到了本步不该出现的符号（{','.join(sorted(set(used_distractors))[:3])}）",
            form_detail={"slots": results, "distractor_used": sorted(set(used_distractors))},
        )
    if all_ok:
        return _base(
            "correct", via="ix_assemble", uptake="absorbed", form_detail={"slots": results}
        )
    if any_ok:
        bad = next(r for r in results if not r["ok"])
        return _base(
            "partial",
            via="ix_assemble",
            misconception="formula",
            feedback_hint=f"槽位 {bad['id']} 拼出的式子与目标有出入",
            form_detail={"slots": results, "needs_symbolic": True},
        )
    return _base(
        "wrong",
        via="ix_assemble",
        misconception="calculation",
        feedback_hint="拼装结果与目标式整体不匹配",
        form_detail={"slots": results, "needs_symbolic": True},
    )


# ========== §5.7 cloze 填空模板（faded worked example） ==========


def judge_cloze(spec: dict, payload: dict) -> dict:
    blanks = spec.get("blanks") or []
    answers = spec.get("_answers") or {}
    if not blanks or not answers:
        return _clarification("ix_cloze", "填空答案标准缺失，转文本判答")
    got = payload.get("blanks") or {}
    results: list[dict] = []
    n_ok = 0
    for b in blanks:
        bid = str(b.get("id") or "")
        expect = str(answers.get(bid) or "").strip()
        actual = str(got.get(bid) or "").strip()
        ok = bool(expect) and (
            normalize_for_compare(actual) == normalize_for_compare(expect)
            or actual.replace(" ", "") == expect.replace(" ", "")
        )
        results.append({"id": bid, "ok": ok, "expected_kind": b.get("answer_kind")})
        n_ok += int(ok)
    if n_ok == len(blanks):
        return _base("correct", via="ix_cloze", uptake="absorbed", form_detail={"blanks": results})
    if n_ok == 0:
        return _base(
            "wrong",
            via="ix_cloze",
            misconception="formula",
            feedback_hint="全部空位都没对上——该步的关键量/关系没有建立",
            form_detail={"blanks": results},
        )
    return _base(
        "partial",
        via="ix_cloze",
        misconception="formula",
        feedback_hint=f"{len(blanks) - n_ok} 个空位没对上（空级定位公式缺口）",
        probe_question="哪个空你觉得最没把握？说说你为什么填它。",
        form_detail={"blanks": results, "wrong_count": len(blanks) - n_ok},
    )


# ========== §5.8 errorhunt 找错批注（双确定性：位置 + 错因） ==========


def judge_errorhunt(spec: dict, payload: dict) -> dict:
    bad_line = spec.get("_bad_line")
    if bad_line is None:
        return _clarification("ix_errorhunt", "预埋错行缺失，转文本判答")
    cause_truth = spec.get("_cause_correct_index")
    try:
        picked_line = str(payload.get("bad_line"))
    except (TypeError, ValueError):
        return _clarification("ix_errorhunt", "行选择不可解析，转文本核对")
    if picked_line != str(bad_line):
        return _base(
            "wrong",
            via="ix_errorhunt",
            misconception="logic",
            feedback_hint="找错位置不对（再读那两步）",
            probe_question="把你选的那行和它的上一行连起来读一遍，推理还在吗？",
            form_detail={"bad_line": bad_line, "picked_line": picked_line},
        )
    if cause_truth is None:
        return _base(
            "correct", via="ix_errorhunt", uptake="absorbed", form_detail={"bad_line": picked_line}
        )
    try:
        cause = int(payload.get("cause_choice"))
    except (TypeError, ValueError):
        return _base(
            "partial",
            via="ix_errorhunt",
            feedback_hint="找到了错行，但错因还没选",
            probe_question="这行错在哪个动作上？从错因面板里选一个。",
            form_detail={"bad_line": picked_line, "cause_missing": True},
        )
    if cause == int(cause_truth):
        return _base(
            "correct",
            via="ix_errorhunt",
            uptake="absorbed",
            form_detail={"bad_line": picked_line, "cause_ok": True},
        )
    cause_options = spec.get("cause_options") or []
    wrong_cause = None
    if isinstance(cause_options, list) and 0 <= cause < len(cause_options):
        opt = cause_options[cause]
        if isinstance(opt, dict):
            wrong_cause = opt.get("misconception")
    return _base(
        "partial",
        via="ix_errorhunt",
        misconception=wrong_cause or None,
        feedback_hint="错行找对了，但错因选偏",
        probe_question="行对了。这一行真正出问题的动作是什么？",
        form_detail={"bad_line": picked_line, "cause_ok": False},
    )


# ========== §5.9 selfex 自我解释选择（查表；错选不进惩罚路径由 main 处理） ==========


def judge_selfex(spec: dict, payload: dict) -> dict:
    correct_index = spec.get("_correct_index")
    if correct_index is None:
        return _clarification("ix_selfex", "选项标准缺失，转文本判答")
    try:
        chosen = int(payload.get("chosen"))
    except (TypeError, ValueError):
        return _clarification("ix_selfex", "选择不可解析，转文本核对")
    options = spec.get("options") or []
    if chosen == int(correct_index):
        detail: dict = {"chosen": chosen}
        ev = payload.get("evidence_span")
        if spec.get("require_evidence"):
            detail["evidence_ok"] = bool(ev)
        return _base("correct", via="ix_selfex", uptake="absorbed", form_detail=detail)
    maps_to = None
    if 0 <= chosen < len(options) and isinstance(options[chosen], dict):
        maps_to = (options[chosen].get("maps_to") or {}).get("misconception")
    return _base(
        "wrong",
        via="ix_selfex",
        misconception=maps_to,
        feedback_hint="自我解释选偏（选项对应一种已知误概念）",
        form_detail={"chosen": chosen, "maps_to": maps_to, "no_penalty": True},
    )


# ========== 判定器注册表（interaction form → 判定器；choice 走既有选项比对） ==========

JUDGES: dict[str, Any] = {
    "annotate": judge_annotate,
    "triage": judge_triage,
    "restate_check": judge_restate_check,
    "sequence": judge_sequence,
    "route_commit": judge_route_commit,
    "assemble": judge_assemble,
    "cloze": judge_cloze,
    "errorhunt": judge_errorhunt,
    "selfex": judge_selfex,
}


def strip_private(spec: dict) -> dict:
    """下发前剥离 `_` 前缀答案键（targets/truth/flaw_index/_answers 等永不到前端）"""
    return {k: v for k, v in (spec or {}).items() if not str(k).startswith("_")}


def judge(form: str, spec: dict, payload: dict) -> dict:
    """判定网关统一入口：异常兜底 clarification（退文本通道，永不白屏）。
    V4（DESIGN §4.3）：查合并注册表 JUDGES ∪ JUDGES_V4（import 放函数内避免环）。"""
    fn = JUDGES.get(form)
    if fn is None:
        try:
            from app.skills.socratic_solver import ix_judge_v4

            fn = ix_judge_v4.JUDGES_V4.get(form)
        except Exception:  # noqa: BLE001 网关兜底永不白屏
            fn = None
    if fn is None:
        return _clarification("ix_unknown", f"未知交互形式 {form}，转文本判答")
    try:
        out = fn(spec or {}, payload or {})
    except Exception:  # noqa: BLE001 判定器异常永不白屏
        return _clarification("ix_error", "结构化判定异常，退文本判答")
    if not isinstance(out, dict) or not out.get("verdict"):
        return _clarification("ix_error", "结构化判定产物异常，退文本判答")
    return out
