"""V4 新形式确定性判定器（student-guided-solving-v4 DESIGN §4.1 / B3）

五种 V4 交互形式各一个同步纯函数判定器，产物与 ix_judge 的 judge dict **九字段
同构**（verdict/misconception/feedback_hint/error_move/evidence_quote/
probe_question/uptake/hypothesis_kp/via + form_detail）——经 ix_judge.judge
合并注册表网关进 _on_interact 既有分流，假设队列/学情回写/轮次预算零改动复用。

纪律（与 ix_judge 同款）：
- 判定器只消费 spec（后端留存完整版，含 `_` 前缀私有答案键）与 payload；
- 全部确定性（零 LLM 零 DB）；
- 任何解析异常 → verdict="clarification"（退文本通道，永不白屏）；
- 本模块自含 _base/_clarification（避免与 ix_judge 循环导入；九字段同构由
  test_sgv4_forms 的同构断言锁定）。
"""

from __future__ import annotations

from typing import Any

from app.skills.socratic_solver.parsing import normalize_for_compare


def _base(verdict: str, *, via: str, **extra: Any) -> dict:
    """_judge 九字段同构基座（与 ix_judge._base 同构，缺省 None 对齐 _parse_judge）"""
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


# ========== binary 二元/三元判断按钮组（R-二元必二元） ==========


def judge_binary(spec: dict, payload: dict) -> dict:
    """spec {question, options:[{id,label,maps_to?}], _correct} → payload {choice}。

    查表判定：命中 _correct → correct+absorbed；命中 maps_to 项 → wrong+该误解
    （hinge 干扰项：每个错误选项绑定一个前置误解，答错即定位该节点）；
    否则 wrong+concept。支持二元/三元（正/负/为零）。"""
    correct_id = spec.get("_correct")
    options = spec.get("options") or []
    choice = payload.get("choice")
    if correct_id is None or not options:
        return _clarification("ix_binary", "判断题标准缺失，转文本判答")
    if choice is None or not isinstance(choice, str):
        return _clarification("ix_binary", "选项缺失，转文本判答")
    choice = str(choice)
    if choice == str(correct_id):
        return _base("correct", via="ix_binary", uptake="absorbed", form_detail={"choice": choice})
    maps_to = None
    label = ""
    for opt in options:
        if not isinstance(opt, dict):
            continue
        if str(opt.get("id") or "") == choice:
            label = str(opt.get("label") or "")
            mt = opt.get("maps_to")
            maps_to = str((mt or {}).get("misconception")) if isinstance(mt, dict) else None
            break
    detail: dict = {"choice": choice, "correct_id": str(correct_id)}
    if maps_to:
        detail["maps_to"] = maps_to
    if label:
        detail["label"] = label
    return _base(
        "wrong",
        via="ix_binary",
        misconception=maps_to or "concept",
        feedback_hint=(
            f"选了「{label or choice}」，与这一步的判断不符" if label else "判断与这一步不符"
        ),
        form_detail=detail,
    )


# ========== numline 数轴（mode=sign 符号段 / mode=drag 定位拖放） ==========


def _canonical_bound(value: Any) -> str:
    """段边界规范化：数值统一 round(3) 后定点化，消除 -2 vs -2.0 / 0 vs -0 /
    1 vs 1.00 的字符串不等；非数值保留原串（不静默丢段）。"""
    try:
        v = round(float(value), 3)
        if v == 0:
            v = 0.0  # -0.0 → 0.0
        return str(v)  # -2 / -2.0 → "-2.0"（同一 canonical，不补零）
    except (TypeError, ValueError):
        return str(value if value is not None else "")


def _segments_key(segments: Any) -> set[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        try:
            a = _canonical_bound(seg.get("from"))
            b = _canonical_bound(seg.get("to"))
            sign = str(seg.get("sign") or "")
        except Exception:  # noqa: BLE001
            continue
        if not a or not b or not sign:
            continue
        # 区间方向归一：学生把 (hi, k) 写成 (k, hi) 不应判错
        try:
            if float(a) > float(b):
                a, b = b, a
        except (TypeError, ValueError):
            pass
        out.add((a, b, sign))
    return out


def judge_numline(spec: dict, payload: dict) -> dict:
    """mode=sign：spec {axis, prompt, _segments:[{from,to,sign}]} → payload
    {segments:[{from,to,sign}]}——按 tick 粒度比对符号段集合：全中→correct；
    漏段/错段→partial（回传定位）。mode=drag：spec {axis, targets:[{id,x,tol}]} →
    payload {drops:[{id,x}]}——|x-t|≤tol 判定（驻点/零点定位估值）。"""
    mode = str(spec.get("mode") or "sign")
    if mode == "drag":
        targets = spec.get("_targets") or spec.get("targets") or []
        drops = payload.get("drops") or []
        if spec.get("require_moved") and not payload.get("moved"):
            return _clarification("ix_numline", "还没有拖动定位点，先把点放到你估计的位置")
        if not targets or not drops:
            return _clarification("ix_numline", "拖放定位结果缺失，转文本判答")
        results: list[dict] = []
        n_ok = 0
        for t in targets:
            if not isinstance(t, dict):
                continue
            tid = str(t.get("id") or "")
            try:
                tx = float(t.get("x"))
                tol = abs(float(t.get("tol") or 0.3))
            except (TypeError, ValueError):
                continue
            got = next((d for d in drops if isinstance(d, dict) and str(d.get("id")) == tid), None)
            try:
                gx = float((got or {}).get("x"))
            except (TypeError, ValueError):
                gx = None
            ok = gx is not None and abs(gx - tx) <= tol
            results.append({"id": tid, "ok": ok, "expected_x": tx, "got_x": gx})
            n_ok += int(ok)
        if n_ok == len(results) and results:
            return _base(
                "correct", via="ix_numline", uptake="absorbed", form_detail={"drops": results}
            )
        if n_ok == 0:
            return _base(
                "wrong",
                via="ix_numline",
                misconception="calculation",
                feedback_hint="关键点定位都不在容差内",
                form_detail={"drops": results},
            )
        return _base(
            "partial",
            via="ix_numline",
            feedback_hint="部分关键点定位偏差超容差",
            probe_question="重新估一下没对上的那个点的位置",
            form_detail={"drops": results},
        )
    # mode=sign：符号段集合比对
    truth = _segments_key(spec.get("_segments"))
    got = _segments_key(payload.get("segments"))
    if not truth:
        return _clarification("ix_numline", "符号段标准缺失，转文本判答")
    if not got:
        return _clarification("ix_numline", "符号段标注缺失，转文本判答")
    if got == truth:
        return _base(
            "correct", via="ix_numline", uptake="absorbed", form_detail={"segments_ok": True}
        )
    missing = sorted(truth - got)
    extra = sorted(got - truth)
    # 无一段命中 → wrong（概念性），不再把「全错」也记 partial：
    # partial 会累加 stall 并进入换表征/溯源，全错应允许 R15 误概念剧本介入。
    if not (got & truth):
        return _base(
            "wrong",
            via="ix_numline",
            misconception="concept",
            feedback_hint="标出的符号段与正确答案没有一段重合",
            probe_question="先找出式子的零点，再看每个区间里各个因子的正负",
            form_detail={
                "missing_segments": [list(m) for m in missing],
                "wrong_segments": [list(m) for m in extra],
            },
        )
    return _base(
        "partial",
        via="ix_numline",
        feedback_hint="符号段有漏标/错标",
        probe_question="对照你标的区间，逐段检查每个区间里 f(x) 的符号",
        form_detail={
            "missing_segments": [list(m) for m in missing],
            "wrong_segments": [list(m) for m in extra],
        },
    )


# ========== figure_probe 图上点选/glider ==========


def judge_figure_probe(spec: dict, payload: dict) -> dict:
    """spec {figure, mode:point|glider, prompt, targets:[{id,x,y,tol}]} → payload
    {picked:[{x,y}]}——最近目标距离 ≤tol（glider 约束在曲线上滑动，由前端保证）。
    targets 即学生要找的图上对象（极值/交点/区间端点），公差容估值。"""
    targets = spec.get("_targets") or spec.get("targets") or []
    picked = payload.get("picked") or []
    if not targets or not picked:
        return _clarification("ix_figure_probe", "图上点选结果缺失，转文本判答")
    hits: set[str] = set()
    results: list[dict] = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        try:
            tx, ty = float(t.get("x")), float(t.get("y"))
            tol = abs(float(t.get("tol") or 0.5))
        except (TypeError, ValueError):
            continue
        best = None
        for p in picked:
            if not isinstance(p, dict):
                continue
            try:
                px, py = float(p.get("x")), float(p.get("y"))
            except (TypeError, ValueError):
                continue
            d = ((px - tx) ** 2 + (py - ty) ** 2) ** 0.5
            if best is None or d < best:
                best = d
        ok = best is not None and best <= tol
        tid = str(t.get("id") or "")
        results.append({"id": tid, "ok": ok, "dist": round(best, 4) if best is not None else None})
        if ok:
            hits.add(tid)
    if not results:
        return _clarification("ix_figure_probe", "点选坐标不可解析，转文本判答")
    # 多余落点：点到目标 tol 之外的位置（乱点/试探也判对是假阳性）
    extra = 0
    for p in picked:
        if not isinstance(p, dict):
            continue
        try:
            px, py = float(p.get("x")), float(p.get("y"))
        except (TypeError, ValueError):
            continue
        near = False
        for t in targets:
            if not isinstance(t, dict):
                continue
            try:
                tx, ty = float(t.get("x")), float(t.get("y"))
                tol = abs(float(t.get("tol") or 0.5))
            except (TypeError, ValueError):
                continue
            if ((px - tx) ** 2 + (py - ty) ** 2) ** 0.5 <= tol:
                near = True
                break
        if not near:
            extra += 1
    if len(hits) == len(results) and extra == 0:
        return _base(
            "correct", via="ix_figure_probe", uptake="absorbed", form_detail={"targets": results}
        )
    if len(hits) == len(results) and extra > 0:
        return _base(
            "partial",
            via="ix_figure_probe",
            feedback_hint=f"目标点都找到了，但多点了 {extra} 处无关位置",
            probe_question="只保留题目要求的那几个点，多余的先撤销",
            form_detail={"targets": results, "extra_picks": extra},
        )
    if hits:
        return _base(
            "partial",
            via="ix_figure_probe",
            feedback_hint="部分目标点未命中（公差内）",
            probe_question="还有目标没点到，对照题干再看一次图",
            form_detail={"targets": results},
        )
    return _base(
        "wrong",
        via="ix_figure_probe",
        misconception="concept",
        feedback_hint="点选与目标位置都不在公差内（图上对象识别偏差）",
        form_detail={"targets": results},
    )


# ========== figure_slider 滑块参数试探 ==========


def judge_figure_slider(spec: dict, payload: dict) -> dict:
    """spec {figure, sliders:[...], prompt, _answer:{id:{value,tol}}} → payload
    {values:{...}, trials:n}——数值容差判定；trials 试探次数入数据飞轮（R5）。"""
    answer = spec.get("_answer") or {}
    values = payload.get("values") or {}
    if not answer or not isinstance(values, dict):
        return _clarification("ix_figure_slider", "滑块取值缺失，转文本判答")
    results: list[dict] = []
    n_ok = 0
    for sid, want in answer.items():
        if not isinstance(want, dict):
            continue
        try:
            wv = float(want.get("value"))
            tol = abs(float(want.get("tol") or 0.1))
        except (TypeError, ValueError):
            continue
        try:
            gv = float(values.get(sid))
        except (TypeError, ValueError):
            gv = None
        ok = gv is not None and abs(gv - wv) <= tol
        results.append({"id": str(sid), "ok": ok, "expected": wv, "got": gv})
        n_ok += int(ok)
    if not results:
        return _clarification("ix_figure_slider", "滑块标准缺失，转文本判答")
    trials = int(payload.get("trials") or 0)
    if n_ok == len(results):
        return _base(
            "correct",
            via="ix_figure_slider",
            uptake="absorbed",
            form_detail={"sliders": results, "trials": trials},
        )
    return _base(
        "wrong" if n_ok == 0 else "partial",
        via="ix_figure_slider",
        misconception=None if n_ok else "calculation",
        feedback_hint="滑块取值未达到目标区间" if not n_ok else "部分滑块取值偏差超容差",
        form_detail={"sliders": results, "trials": trials},
    )


# ========== expr_input last_resort 结构化表达式输入 ==========


def judge_expr_input(spec: dict, payload: dict) -> dict:
    """spec {prompt, keypad, skeleton?, _answers:{expr}} → payload {latex}。
    normalize_for_compare 全角/×÷−/^2 归一化→相等即对；不等→needs_symbolic=True
    （main._symbolic_upgrade 走 mathcheck.exprs_equivalent sympy 等价升级）。"""
    answers = spec.get("_answers") or {}
    expect = str(answers.get("expr") or "").strip()
    latex = str((payload.get("latex") if isinstance(payload, dict) else "") or "").strip()
    if not expect:
        return _clarification("ix_expr_input", "表达式标准缺失，转文本判答")
    if not latex:
        return _clarification("ix_expr_input", "未输入表达式，转文本判答")
    if normalize_for_compare(latex) == normalize_for_compare(expect):
        return _base(
            "correct", via="ix_expr_input", uptake="absorbed", form_detail={"latex": latex}
        )
    return _base(
        "wrong",
        via="ix_expr_input",
        misconception="calculation",
        feedback_hint="输入的表达式与目标不一致",
        form_detail={"latex": latex, "needs_symbolic": True},
    )


# ========== 注册表（ix_judge.judge 网关合并消费；interactions._merged_judges 同步） ==========

JUDGES_V4: dict[str, Any] = {
    "binary": judge_binary,
    "numline": judge_numline,
    "figure_probe": judge_figure_probe,
    "figure_slider": judge_figure_slider,
    "expr_input": judge_expr_input,
}
