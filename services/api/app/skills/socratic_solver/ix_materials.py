"""交互物料生成（CHAIN-DESIGN §5 / B4）——为九种免打字形式产出 spec 与判定留存

纪律（与 _detour_material 同款）：
- 程序化优先：题干切分/分词/挖空/面板/回放全部零 LLM（毫秒级、可确定性单测）；
  LLM 只用于轻标（targets truth / portrait / 干扰卡 / 选项），全部带硬超时与
  程序化兜底，失败 fail-open（返回 None → main 降级 free_text，绝不白屏）；
- 防泄题：一切学生可见文本过 find_leak（对 plan 当前步）——命中即弃料；
- 防作弊：标准答案（targets/truth/flaw/answers/bad_line）只进 `_` 前缀键，
  下发由 ix_judge.strip_private 剥离，前端永远拿不到；
- LLM 调用通过注入的 chat_fn（async callable）完成——本模块不持有 executor，
  测试可注入 Mock。
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any

from app.skills.socratic_solver import prompts
from app.skills.socratic_solver.parsing import (
    extract_unique_math_expr,
    find_leak,
    normalize_for_compare,
)

ChatFn = Callable[..., Awaitable[str | None]]

_TARGET_TAG_TIMEOUT_S = 5.0
_MATERIAL_TIMEOUT_S = 12.0

# 轻标词表（LLM 失败兜底）：已知/要求/限定关键词
_KNOWN_WORDS = ("已知", "设", "若", "如图", "图中", "其中", "记", "满足", "给出", "是定义在")
_GOAL_WORDS = (
    "求",
    "证明",
    "求证",
    "判断",
    "是否",
    "多少",
    "取值",
    "范围",
    "解方程",
    "解不等式",
    "化简",
    "比较",
)
_BINDER_WORDS = ("且", "并且", "则", "那么", "即", "其中")

# 程序化分词：中文按 1-3 字词块 + 数学表达式整体（$...$、根式、字母数字串）。
# 末尾的 `[^\s]` 是保真兜底：任何未命中的可见字符（√、π、±、∞、°…）都必须保留，
# 否则 findall 会静默丢掉它们，把“√7 倍”显示成“7 倍”，题干语义被改写。
_TOKEN_RE = re.compile(
    r"\$[^$]+\$"
    r"|√\s*\d+(?:\.\d+)?"
    r"|[A-Za-z][A-Za-z0-9]*(?:\^\d+)?"
    r"|\d+(?:\.\d+)?"
    r"|[一-鿿]{1,2}"
    r"|[^\s]"
)


def tokenize_question(question: str) -> list[str]:
    """题干程序化分词（tokens 模式 annotate 的画布）"""
    return _TOKEN_RE.findall((question or "").strip())




def _leak_check(text: str, plan: dict, current_step: int) -> bool:
    """学生可见文本泄题检查（True=干净可发）"""
    return find_leak(text or "", plan, current_step) is None


async def _chat_json(
    chat_fn: ChatFn, system: str, user: str, *, timeout: float, max_tokens: int = 400
) -> dict | None:
    """带硬超时的 LLM JSON 调用（失败/超时/解析失败 → None）"""
    try:
        raw = await asyncio.wait_for(
            chat_fn(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
                max_tokens=max_tokens,
                thinking=False,
                scene="socratic_ix_material",
            ),
            timeout=timeout,
        )
    except Exception:
        return None
    if not raw:
        return None
    try:
        text = (raw or "").lstrip()
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        if start < 0:
            return None
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        return obj
    except (json.JSONDecodeError, TypeError):
        return None


# ========== §5.1 annotate（tokens 模式；figure/lasso 模式的 hit_regions 由图形层派生） ==========


def _compact_reading_text(text: str) -> str:
    return "".join((text or "").split())


def _quote_to_token_span(tokens: list[str], quote: str) -> list[int] | None:
    """把 LLM 给的逐字 quote 映射为 token 半开区间 [start, end)。"""
    target = _compact_reading_text(quote)
    if not target:
        return None
    spans: list[tuple[int, int]] = []
    pos = 0
    for tok in tokens:
        c = _compact_reading_text(tok)
        spans.append((pos, pos + len(c)))
        pos += len(c)
    full = "".join(_compact_reading_text(t) for t in tokens)
    idx = full.find(target)
    if idx < 0:
        return None
    end_ch = idx + len(target)
    start_i = next((i for i, (s, e) in enumerate(spans) if s <= idx < e), None)
    end_i = next((i for i, (s, e) in enumerate(spans) if s < end_ch <= e), None)
    if start_i is None or end_i is None or end_i < start_i:
        return None
    return [start_i, end_i + 1]


async def build_annotate_tokens_spec(
    chat_fn: ChatFn,
    question: str,
    *,
    plan: dict,
    current_step: int,
    mode: str = "tokens",
    reading_plan: dict | None = None,
) -> dict | None:
    """第一幕 tokens 划选物料：**LLM 分词 + LLM 读题标注**，正则只做坐标校验。

    tokens 必须按顺序拼回干净题干（忽略空白），targets 用逐字 quote 给出、
    由后端映射成 token 区间。连续两次不合契约就返回 None（上层改走复述卡），
    没有词表兜底，绝不把“已知/求”这类规则词当成对题目的理解。
    """
    if len(_compact_reading_text(question)) < 8:
        return None
    rp = reading_plan or {}
    focus = [str(x)[:24] for x in (rp.get("reading_focus") or []) if str(x).strip()][:3]
    lead = str(rp.get("reading_task") or rp.get("reading_lead") or "")[:120]
    tokens: list[str] = []
    targets: list[list[int]] = []
    labels: list[str] = []
    for attempt in range(2):
        data = await _chat_json(
            chat_fn,
            prompts.ANNOTATE_TARGET_SYSTEM,
            "题干："
            + (question or "")[:800]
            + "\n本题读题重点："
            + json.dumps(focus or ["已知条件", "要求的量"], ensure_ascii=False)
            + ("\n上一次分词拼接与题干不一致或 quote 未命中，请重写。" if attempt else ""),
            timeout=_TARGET_TAG_TIMEOUT_S,
            max_tokens=700,
        )
        if not isinstance(data, dict):
            continue
        candidate_tokens = [
            str(x) for x in (data.get("tokens") or []) if str(x).strip()
        ]
        if not candidate_tokens:
            continue
        if _compact_reading_text("".join(candidate_tokens)) != _compact_reading_text(question):
            continue
        candidate_targets: list[list[int]] = []
        candidate_labels: list[str] = []
        for item in data.get("targets") or []:
            if not isinstance(item, dict):
                continue
            span = _quote_to_token_span(candidate_tokens, str(item.get("quote") or ""))
            if span is None:
                continue
            candidate_targets.append(span)
            label = str(item.get("label") or item.get("kind") or "").strip()
            if label:
                candidate_labels.append(label[:20])
        if candidate_targets:
            tokens = candidate_tokens
            targets = candidate_targets
            labels = candidate_labels
            break
    if not tokens or not targets:
        return None
    return {
        "mode": mode,
        "canvas": {"type": "tokens", "text": question, "tokens": tokens},
        "targets_hint": labels or focus or ["已知条件", "要求的量"],
        "n_expected": len(targets),
        "_targets": targets,
        "prompt_lead": lead,
    }


# ========== §5.2 triage 条件分拣 ==========

_CLAUSE_SPLIT_RE = re.compile(r"[，,。;；:：]|且(?=[一-鿿A-Za-z])")


def split_clauses(question: str) -> list[str]:
    """题干按标点+数学边界程序切分（短语卡）"""
    parts = [p.strip(" 。;；,，") for p in _CLAUSE_SPLIT_RE.split(question or "")]
    return [p for p in parts if len(p) >= 2][:10]


async def build_triage_spec(
    chat_fn: ChatFn,
    question: str,
    *,
    plan: dict,
    current_step: int,
    distractors: int = 1,
    pre_sorted: int = 0,
) -> dict | None:
    """三栏分拣物料：程序切分 + 规则词表 truth（零 LLM 即可运行；干扰卡取「无关」候选）。
    truth 无法判定足够多的卡时降级两栏（去掉「无关」栏，不造无法验证的卡）。"""
    clauses = split_clauses(question)
    if len(clauses) < 3:
        return None
    truth: dict[str, str] = {}
    known_ids: list[str] = []
    goal_ids: list[str] = []
    undetermined: list[str] = []
    cards = []
    for i, c in enumerate(clauses):
        cid = f"c{i + 1}"
        cards.append({"id": cid, "text": c[:40]})
        if any(w in c for w in _GOAL_WORDS) and not goal_ids:
            truth[cid] = "要求"
            goal_ids.append(cid)
        elif any(w in c for w in _KNOWN_WORDS):
            truth[cid] = "已知"
            known_ids.append(cid)
        else:
            undetermined.append(cid)
    # 要求卡必须存在（goal 放错是最重的读题误概念——没有 goal 卡则不可判定）
    if not goal_ids:
        return None
    # 未定卡：两栏降级（不标「无关」，不冒充可判定）；已知/要求两栏分拣仍完整可判
    bins = ["已知", "要求"] if len(undetermined) > 1 else ["已知", "要求", "无关"]
    if len(bins) == 3 and undetermined:
        for cid in undetermined[:2]:
            truth[cid] = "无关"
    distractor_ids = [c for c, b in truth.items() if b == "无关"][:distractors]
    if not all(_leak_check(c["text"], plan, current_step) for c in cards):
        return None
    spec: dict[str, Any] = {
        "cards": cards,
        "bins": bins,
        "_truth": truth,
        "_distractors": distractor_ids,
    }
    if pre_sorted and known_ids:
        spec["pre_sorted"] = known_ids[0]  # T0 示范位：预放 1 张正确卡（fading 首段）
    return spec


# ========== §5.3 restate_check（画像 + 程序注入掺错） ==========


async def build_restate_spec(
    chat_fn: ChatFn,
    question: str,
    student_marks: list[str] | None,
    *,
    plan: dict,
    current_step: int,
    rng_seed: int = 0,
    inject_flaw: bool = True,
) -> dict | None:
    """第二幕「我读到的题意，你来当老师」：LLM 画像（5s）失败→程序化模板；
    掺错由后端程序注入（RESTATE_ERROR_KINDS 抽取，每会话 ≤1 次由 plan.reading 守卫）。"""
    data = await _chat_json(
        chat_fn,
        prompts.PORTRAIT_SYSTEM,
        "题干："
        + (question or "")[:500]
        + (
            "\n学生第一幕划出的条件：" + "、".join((student_marks or [])[:6])
            if student_marks
            else ""
        ),
        timeout=_TARGET_TAG_TIMEOUT_S,
        max_tokens=220,
    )
    first_move = ""
    if isinstance(data, dict) and data.get("known") and data.get("goal"):
        known_text = re.sub(r"^已知[：:]?\s*", "", str(data["known"])).strip()
        goal_text = re.sub(r"^要求[：:]?\s*", "", str(data["goal"])).strip()
        portrait = [
            f"已知：{known_text[:80]}",
            f"要求：{goal_text[:80]}",
        ]
        first_move = str(data.get("first_move_guess") or "")[:80]
    else:
        # 程序化兜底：从分句抽已知/要求（零 LLM 可运行）
        clauses = split_clauses(question)
        known = next(
            (c for c in clauses if any(w in c for w in _KNOWN_WORDS)), clauses[0] if clauses else ""
        )
        goal = next(
            (c for c in clauses if any(w in c for w in _GOAL_WORDS)), "（题目要你求的东西）"
        )
        known_clean = re.sub(r"^已知[：:]?\s*", "", str(known)).strip()
        goal_clean = re.sub(r"^要求[：:]?\s*", "", str(goal)).strip()
        portrait = [f"已知：{known_clean[:80]}", f"要求：{goal_clean[:80]}"]
    flaw_index: int | None = None
    flawed = False
    flaw_desc = ""
    if inject_flaw:
        portrait, flaw_index, flaw_desc = _inject_restate_flaw(portrait, rng_seed)
        flawed = flaw_index is not None
    if not all(_leak_check(s, plan, current_step) for s in portrait):
        return None
    return {
        "portrait": portrait,
        "first_move": first_move,
        "flawed": flawed,
        "flaw_desc": flaw_desc,
        "note": (
            "AI 的复述里有一处读错了——点出那句；如果两句都准确，点「全部正确」"
            if flawed
            else "AI 的复述可能完全正确——确认没有读错就点「全部正确」"
        ),
        "_flaw_index": flaw_index,
    }


# 复述掺错：必须是「可对照原题判定的数学误读」，不是元评论或第一步猜测。
# 只改写 known/goal 两句；无法安全改写时诚实地不掺错（flawed=False）。
_RESTATE_CONDITION_HINTS = (
    "恰有",
    "至少",
    "至多",
    "不超过",
    "不小于",
    "最大值",
    "最小值",
    "区间",
    "交点",
    "整数",
    "且",
    "满足",
    "恒成立",
    "存在",
    "任意",
)


def _inject_restate_flaw(portrait: list[str], rng_seed: int) -> tuple[list[str], int | None, str]:
    """确定性掺错（不引入 LLM 波动）：
    1) 已知句有两个以上分句 → 丢掉一个含条件词的分句（漏条件）；
    2) 要求句含「范围」→ 改成「值」（目标类型读错）；
    3) 已知句含量词 → 任意↔存在 / 至少↔至多；
    4) 都无法安全改写 → 不掺错。
    """
    out = list(portrait)
    known = out[0][3:] if out[0].startswith("已知：") else out[0]
    goal = out[1][3:] if out[1].startswith("要求：") else out[1]

    def _drop_condition(text: str) -> str | None:
        # 保留「已知：」前缀；按中文逗号/分号切分句，优先丢含条件词的最后一个分句
        parts = [p.strip() for p in re.split(r"[，；]", text) if p.strip()]
        if len(parts) < 2:
            return None
        candidates = [
            i for i, p in enumerate(parts) if any(h in p for h in _RESTATE_CONDITION_HINTS)
        ]
        idx = candidates[-1] if candidates else len(parts) - 1
        kept = [p for i, p in enumerate(parts) if i != idx]
        if not kept:
            return None
        return "，".join(kept)

    order = ["condition_drop", "goal_swap", "quantifier"]
    for i in range(len(order)):
        kind = order[(rng_seed + i) % len(order)]
        if kind == "condition_drop":
            mutated = _drop_condition(known)
            if mutated:
                out[0] = f"已知：{mutated}"
                return out, 0, "漏掉了一个条件（对照原题看少了哪一句）"
        elif kind == "goal_swap" and "范围" in goal:
            out[1] = f"要求：{goal.replace('范围', '值')}"
            return out, 1, "把「求范围」读成了「求值」"
        elif kind == "quantifier":
            pairs = (("任意", "存在"), ("至少", "至多"), ("恒成立", "有解"))
            for a, b in pairs:
                if a in known:
                    out[0] = f"已知：{known.replace(a, b, 1)}"
                    return out, 0, f"把「{a}」读成了「{b}」"
                if b in known:
                    out[0] = f"已知：{known.replace(b, a, 1)}"
                    return out, 0, f"把「{b}」读成了「{a}」"
    return portrait, None, ""


# ========== §5.4 sequence 思路地图 ==========


def _slice_card_text(assertion: str, reason: str) -> str:
    """assertion+reason → 「做什么」短句（程序化：剥公式、优先方法名、截断）。

    T05 三轮复审：整步断言都是公式时，旧实现把每个 $...$ 换成 □，卡面只剩
    “□”/“□ 的驻点为 □ 与 □”这类残句，学生无法知道卡片在说什么。断言含
    多个公式或剥掉公式后几乎为空时，改用 reason 首分句（方法名/动作），
    既保留“排步骤”的学习动作，又不展示本步答案式。
    """
    def _mask_formulas(s: str) -> str:
        # 公式→“式”：保留“做什么”的语法，不展示系数/结论（planning 卡不泄题）
        return re.sub(r"\s*\$[^$]*\$\s*", "式", s or "")

    formulas = re.findall(r"\$[^$]*\$", assertion or "")
    text = _mask_formulas(assertion)
    text = re.sub(r"[。；;]", "", text)
    text = re.sub(r"^(所以|因此|则|即|于是|得到|故)", "", text.strip()).strip()
    reason_clean = re.split(r"最终答案|难度", reason or "")[0]
    method = _mask_formulas(re.split(r"[，,。；;]", reason_clean.strip())[0]).strip()[:20]
    if method and (len(text) < 8 or len(formulas) >= 2):
        return method
    return text[:26] or method or "推进这一步"


async def build_sequence_spec(
    chat_fn: ChatFn,
    question: str,
    steps: list[dict],
    *,
    plan: dict,
    current_step: int,
    distractors: int = 1,
) -> dict | None:
    """第三幕 planning：plan.steps 切片为步骤卡 + LLM 干扰卡（失败→只发步骤卡+提示）"""
    if len(steps) < 2:
        return None
    cards = []
    truth_order: list[str] = []
    for i, s in enumerate(steps[:6]):
        kid = f"k{i + 1}"
        text = _slice_card_text(str(s.get("assertion") or ""), str(s.get("reason") or ""))
        cards.append({"id": kid, "text": text})
        truth_order.append(kid)
    distractor_cards: list[dict] = []
    distractor_ids: list[str] = []
    if distractors > 0:
        data = await _chat_json(
            chat_fn,
            prompts.PLANNING_DISTRACTOR,
            "题目："
            + (question or "")[:400]
            + "\n参考步骤："
            + json.dumps(
                [_slice_card_text(str(s.get("assertion") or ""), "") for s in steps[:6]],
                ensure_ascii=False,
            ),
            timeout=_MATERIAL_TIMEOUT_S,
            max_tokens=200,
        )
        if isinstance(data, list):
            for j, item in enumerate(data[:distractors]):
                did = f"d{j + 1}"
                text = str(item or "").strip()[:30]
                if text and _leak_check(text, plan, current_step):
                    distractor_cards.append({"id": did, "text": text})
                    distractor_ids.append(did)
    all_texts = " ".join(c["text"] for c in cards + distractor_cards)
    if not _leak_check(all_texts, plan, current_step):
        return None
    return {
        "cards": cards + distractor_cards,
        "slots": len(truth_order),
        "note": "有弯路卡混在里面——不需要的放进弃置区" if distractor_cards else "把步骤排成推理链",
        "_truth_order": truth_order,
        "_distractors": distractor_ids,
        "_groups": [],
    }


# ========== §5.5 route_commit ==========


async def build_route_commit_spec(
    chat_fn: ChatFn, question: str, *, plan: dict, current_step: int, alt_solution: str = ""
) -> dict | None:
    routes = [{"id": "A", "text": "沿参考解主线走"}]
    data = await _chat_json(
        chat_fn,
        prompts.ROUTE_COMMIT,
        "题目："
        + (question or "")[:400]
        + ("\n参考解主线：" + alt_solution[:200] if alt_solution else ""),
        timeout=_MATERIAL_TIMEOUT_S,
        max_tokens=300,
    )
    if not isinstance(data, dict):
        return None
    raw_routes = data.get("routes") or []
    if isinstance(raw_routes, list) and len(raw_routes) >= 1:
        a = str((raw_routes[0] or {}).get("text") or "")[:34]
        if a:
            routes = [{"id": "A", "text": a}]
        b = str((raw_routes[1] or {}).get("text") or "")[:34] if len(raw_routes) > 1 else ""
        if b:
            routes.append({"id": "B", "text": b})
    if len(routes) < 2:
        return None
    reason_truth: list[dict] = []
    for opt in (data.get("reason_options") or [])[:2]:
        if isinstance(opt, dict) and opt.get("text"):
            reason_truth.append(
                {"text": str(opt["text"])[:34], "correct": bool(opt.get("correct"))}
            )
    if len(reason_truth) < 2:
        return None
    blob = " ".join(r["text"] for r in routes) + " " + " ".join(o["text"] for o in reason_truth)
    if not _leak_check(blob, plan, current_step):
        return None
    return {
        "routes": routes,
        "require_reason": True,
        "reason_options": [{"text": o["text"]} for o in reason_truth],
        "_reason_truth": reason_truth,
    }


# ========== §5.6 assemble 表达式拼装 ==========

# 与前端 frontend/src/components/chat/interaction/ExprAssembler.vue 的
# MAX_TOKENS=12 对齐：exprAssembler 用 countAtoms 统计已拼原子数，达到 12 时
# 锁死符号面板（只能点选、无自由输入），而 submit 只提交拼装栈（不含 seed）。
# 目标式 token 数 > 12 的拼装卡在真实 UI 里永远拼不完，必须返回 None 交
# 调用方降级 free_text（T05 review P1-2）。
_ASSEMBLE_MAX_TOKENS = 12


def build_assemble_spec(
    step: dict,
    prev_step: dict | None,
    *,
    palette_size: int = 8,
    plan: dict | None = None,
    current_step: int = 0,
) -> dict | None:
    """从本步断言抽目标式作 _answers；seed=上一步式；面板=目标式 tokens + 干扰符号。

    T05 P0：多公式断言不能取最后一个片段当拼装目标；无法确定唯一目标时返回 None。
    T05 P1-2：目标式 token 数超过前端 ExprAssembler 上限（12）时返回 None——
    UI 拼不完整张卡，降级 free_text。
    """
    answer = extract_unique_math_expr(str(step.get("assertion") or ""))
    if not answer:
        return None
    seed = ""
    if prev_step is not None:
        seed = extract_unique_math_expr(str(prev_step.get("assertion") or "")) or ""
    from app.skills.socratic_solver.mathcheck import tokenize_expr

    # T05 P1：面板必须包含答案的**全部** token（含 f' 的撇号、负号、数字），
    # 否则 ExprAssembler 只能点选、学生永远拼不出正确式；干扰符不得与答案
    # token 重合（旧实现 ^ 既在答案里又算干扰，正确拼装也会被判 wrong）。
    toks = [t for t in tokenize_expr(answer) if t.strip()]
    # ExprAssembler 每个 palette token = 1 个原子（模板键除外，本 spec 不发模板键），
    # 因此 token 数即可拼完所需的最少点选次数；超过 12 时面板先锁死，卡片不可完成。
    if len(toks) > _ASSEMBLE_MAX_TOKENS:
        return None
    # T05 二轮复审：tokenizer 会丢弃逗号/方括号等字符（如 (1,-4)、区间并集），
    # 面板按答案顺序只能拼出 (1-4)——结构化卡永远做不对。这里要求 token 序列
    # 归一化后能还原答案，否则返回 None 交 T18（expr_input/free_text）。
    if normalize_for_compare("".join(toks)) != normalize_for_compare(answer):
        return None
    answer_tokens = set(toks)
    distractors = [d for d in ("\\frac", "^") if d not in answer_tokens]
    palette = [
        {"t": "num" if t[0].isdigit() else ("var" if t[0].isalpha() else "op"), "v": t}
        for t in dict.fromkeys(toks)
    ]
    for d in distractors:
        palette.append({"t": "op", "v": d})
    # T05 P1：structure_hint 是学生可见的；reason 可能含公式答案
    # （如「多项式求导法则，$(x^3)'=3x^2$…」），只取第一个分句的方法名。
    hint = re.split(r"[，,。;；]", str(step.get("reason") or "").strip())[0].strip()[:40]
    return {
        "seed_latex": seed,
        "slots": [{"id": "s1", "kind": "expr"}],
        "palette": palette[:24],
        "structure_hint": hint,
        "_answers": {"s1": answer},
        "_distractor_tokens": distractors,
    }


# ========== §5.7 cloze 填空模板（程序化挖空：运算符/系数/中间量） ==========


def build_cloze_spec(
    step: dict, *, blanks: int = 2, mode: str = "", plan: dict | None = None, current_step: int = 0
) -> dict | None:
    """从本步断言的数学式程序化挖空：等式右侧作 b1（或关系符作 b2）。
    注：断言是「学生本步要得出的结论」——空位答案取自断言左侧推右侧的**左侧已给量**
    与关系符（右侧即结论会泄题，改用「为什么成立」的理由型空位，答案取 reason 中的
    定理/公式名关键词）。"""
    assertion = str(step.get("assertion") or "")
    reason = str(step.get("reason") or "")
    # T05 P1：solver 可能把“最终答案：… 难度：easy”拼进 reason 尾部；
    # 依据空位不能把它当规则名展示给学生。
    reason = re.split(r"最终答案[：:]?|难度[：:]?", reason)[0].strip()
    # T05 P0：cloze 只考“本步唯一关系式”。多公式/无关系式的断言不再退化成
    # 只考 reason（那会让学生只点依据名就推进整步，且 reason-only 的 □_2 与
    # b1 不一致、前端无法提交）；直接返回 None 交 T18 free_text。
    expr = extract_unique_math_expr(assertion)
    if not expr or not ("=" in expr or "<" in expr or ">" in expr):
        return None
    cloze_items: list[tuple[str, str, list[str], str]] = []
    rel = "=" if "=" in expr else ("<" if "<" in expr else ">")
    cloze_items.append(
        (
            f"这一步的关键关系是{expr.split(rel)[0].strip()} $□_1$ {expr.split(rel)[1].strip()}",
            rel,
            ["=", "<", ">", "≤", "≥"],
            "relation",
        )
    )
    if reason:
        # T05 P1：按分句取依据名，不能先删标点再截 12 字——会把下一分句的
        # “为”切进选项（实测「导数符号为正则函数递增为」）。
        key = re.split(r"[。；;，,]", reason.strip())[0].strip()[:20]
        if key:
            cloze_items.append(
                (
                    "这一步的依据是：$□_2$（定理/公式/规则名）",
                    key,
                    [key, "直接观察图像", "代入特殊值验证"],
                    "word",
                )
            )
    if not cloze_items:
        return None
    cloze_items = cloze_items[: max(1, min(blanks, 2))]
    body = "；".join(c[0] for c in cloze_items)
    if plan is not None and not _leak_check(body, plan, current_step):
        return None
    # T05 P1：answer_kind 必须跟条目走。只有 reason 条目时 b1 是 word，
    # 不能按位置硬判 relation（前端会错误渲染关系面板）。
    blank_defs = [
        {"id": f"b{i + 1}", "answer_kind": c[3]}
        for i, c in enumerate(cloze_items)
    ]
    answers = {f"b{i + 1}": c[1] for i, c in enumerate(cloze_items)}
    # 面板：正确项 + 干扰项（去重）
    palette_by_blank = {
        f"b{i + 1}": list(dict.fromkeys([c[1], *c[2]]))[:5] for i, c in enumerate(cloze_items)
    }
    spec: dict[str, Any] = {
        "body": body,
        "blanks": blank_defs,
        "palette_by_blank": palette_by_blank,
        "_answers": answers,
    }
    if mode:
        spec["mode"] = mode
    return spec


# ========== §5.8 errorhunt（教师卡壳剧场 + 通用找错） ==========


async def build_errorhunt_spec(
    chat_fn: ChatFn,
    *,
    question: str,
    plan: dict,
    current_step: int,
    mode: str = "conflict",
    misconception: str | None = None,
    error_move: str | None = None,
    student_answer: str | None = None,
) -> dict | None:
    """找错物料：教师卡壳（引用学生原式沿错路续演）/ 普通错解（参考解改错）。
    程序校验：卡壳物料第一行必须含学生原错误模式（error_move 关键片段子串），
    不合格重生成一次，再不合格退普通 errorhunt。"""
    if mode == "teacher_stuck" and error_move:
        sys_prompt = prompts.CHALLENGE_STUCK.format(
            misconception_zh=prompts.MISCONCEPTION_NAMES_ZH.get(misconception or "", "计算错误"),
            error_move=error_move,
        )
        user = f"题目：{(question or '')[:300]}\n学生的原式/原结论：{(student_answer or '')[:120]}"
        for _attempt in range(2):
            data = await _chat_json(
                chat_fn, sys_prompt, user, timeout=_MATERIAL_TIMEOUT_S, max_tokens=500
            )
            spec = _parse_errorhunt(data, plan, current_step)
            if spec is not None and _stuck_material_valid(spec, error_move, student_answer):
                spec["mode"] = "teacher_stuck"
                return spec
    data = await _chat_json(
        chat_fn,
        prompts.ERRORHUNT_BUILD,
        f"题目：{(question or '')[:300]}\n本步标准做法：见隐藏参考（不要复述题干以外内容）",
        timeout=_MATERIAL_TIMEOUT_S,
        max_tokens=500,
    )
    spec = _parse_errorhunt(data, plan, current_step)
    if spec is not None:
        spec["mode"] = "conflict"
    return spec


def _stuck_material_valid(spec: dict, error_move: str, student_answer: str | None) -> bool:
    """卡壳物料程序校验：错路必须真实包含学生原错误模式（error_move 或原式片段子串）"""
    first_line = ""
    lines = spec.get("lines") or []
    if lines and isinstance(lines[0], dict):
        first_line = str(lines[0].get("latex") or "") + str(lines[0].get("text") or "")
    probe = (error_move or "").strip()
    if probe and probe[:6] in first_line:
        return True
    sa = (student_answer or "").strip()
    if len(sa) >= 3:
        core = re.sub(r"\s", "", sa)[-8:]
        if core and core in re.sub(r"\s", "", first_line):
            return True
    return False


def _parse_errorhunt(data: Any, plan: dict, current_step: int) -> dict | None:
    if not isinstance(data, dict):
        return None
    lines = data.get("lines")
    bad_index = data.get("bad_line_index")
    causes = data.get("cause_options")
    if (
        not isinstance(lines, list)
        or len(lines) < 2
        or bad_index is None
        or not isinstance(causes, list)
    ):
        return None
    try:
        bad_index = int(bad_index)
    except (TypeError, ValueError):
        return None
    if not 0 <= bad_index < len(lines):
        return None
    norm_lines: list[dict] = []
    correct_idx: int | None = None
    for i, ln in enumerate(lines[:5]):
        if not isinstance(ln, dict):
            return None
        norm_lines.append(
            {
                "id": f"L{i + 1}",
                "latex": str(ln.get("latex") or "")[:80],
                "text": str(ln.get("text") or "")[:60],
            }
        )
    cause_options: list[dict] = []
    for j, c in enumerate(causes[:3]):
        if not isinstance(c, dict) or not c.get("text"):
            continue
        cause_options.append(
            {"text": str(c["text"])[:30], "misconception": str(c.get("misconception") or "")[:16]}
        )
        if c.get("correct") and correct_idx is None:
            correct_idx = j
    if correct_idx is None or len(cause_options) < 2:
        return None
    blob = " ".join(ln["latex"] + ln["text"] for ln in norm_lines) + " ".join(
        c["text"] for c in cause_options
    )
    if not _leak_check(blob, plan, current_step):
        return None
    return {
        "lines": norm_lines,
        "ask": "我从哪一步开始走错了？",
        "cause_options": cause_options,
        "_bad_line": f"L{bad_index + 1}",
        "_cause_correct_index": correct_idx,
    }


# ========== §5.9 selfex 选项 ==========

_CONIC_TERMS = ("双曲线", "椭圆", "抛物线")


def _conic_term_conflict(stem: str, text: str) -> bool:
    """选项不得把题干曲线换成另一种曲线/轴名（双曲线题里出现“椭圆/长轴”）。

    真实会话出现过：双曲线离心率题，正确项被生成成“椭圆离心率定义为
    焦距与长轴长之比”——术语错了，学生选它等于学错。
    """
    for conic in _CONIC_TERMS:
        if conic not in stem:
            continue
        if any(other != conic and other in text for other in _CONIC_TERMS):
            return True
        if conic == "双曲线" and ("长轴" in text or "短轴" in text):
            return True
        if conic == "椭圆" and ("实轴" in text or "虚轴" in text):
            return True
    return False


def _selfex_valid(data: Any, grounding: str) -> bool:
    if not isinstance(data, dict) or not data.get("stem"):
        return False
    options = [
        o for o in (data.get("options") or []) if isinstance(o, dict) and str(o.get("text") or "")
    ]
    correct = [o for o in options if o.get("correct")]
    if len(options) < 2 or len(correct) != 1:
        return False
    # 只校验正确项：干扰项本来就可能故意写错轴名/概念。
    return not _conic_term_conflict(grounding, str(correct[0]["text"]))


async def build_selfex_spec(
    chat_fn: ChatFn,
    *,
    question_stem: str,
    n_options: int = 3,
    plan: dict | None = None,
    current_step: int = 0,
    require_evidence: bool = False,
) -> dict | None:
    steps = (plan or {}).get("steps") or []
    step_assertion = ""
    if 1 <= current_step <= len(steps) and isinstance(steps[current_step - 1], dict):
        step_assertion = str(steps[current_step - 1].get("assertion") or "")
    grounding = f"{question_stem or ''} {step_assertion}"
    data = None
    for _ in range(2):
        candidate = await _chat_json(
            chat_fn,
            prompts.SELFEX_ASK.format(
                question_stem=(question_stem or "")[:200],
                step_assertion=step_assertion[:300] or "（未提供）",
            ),
            "请生成选项。",
            timeout=_TARGET_TAG_TIMEOUT_S,
            max_tokens=260,
        )
        if _selfex_valid(candidate, grounding):
            data = candidate
            break
    if not isinstance(data, dict) or not data.get("stem"):
        return None
    options: list[dict] = []
    correct_index: int | None = None
    for opt in (data.get("options") or [])[:4]:
        if not isinstance(opt, dict) or not opt.get("text"):
            continue
        options.append(
            {
                "text": str(opt["text"])[:36],
                **(
                    {"maps_to": {"misconception": str(opt.get("misconception") or "concept")[:16]}}
                    if not opt.get("correct")
                    else {}
                ),
            }
        )
        if opt.get("correct") and correct_index is None:
            correct_index = len(options) - 1
    if correct_index is None or len(options) < 2:
        return None
    blob = str(data["stem"]) + " ".join(o["text"] for o in options)
    if plan is not None and not _leak_check(blob, plan, current_step):
        return None
    return {
        "stem": str(data["stem"])[:60],
        "options": options[: max(2, n_options)],
        "require_evidence": require_evidence,
        "_correct_index": correct_index,
    }


# ========== W6 reflecting 轨迹回放（程序化数据，禁止套话） ==========


def build_replay_data(plan: dict, session: Any, *, fsrs_days: float | None = None) -> dict | None:
    """回放卡数据 = plan.steps/step_stats/hypotheses/uptakes 的程序化投影；
    无会话数据（零作答零提示零错因）返回 None（该块不渲染——禁套话有测试）。

    W6 排期收口：fsrs_days 来自 learner_snapshot.fsrs_days（内部即 fsrs.days_until
    (max stability)）——回放卡「X 天后复习」与 FSRS 排期同源同值，不另算口径；
    无 FSRS 数据（无关联错题）时不带 review_schedule 键（前端不渲染排期行）。"""
    steps = plan.get("steps") or []
    stats = plan.get("step_stats") or {}
    rows: list[dict] = []
    wrong_total = 0
    hint_total = 0
    hypo_events = 0
    for i, s in enumerate(steps, start=1):
        if not isinstance(s, dict):
            continue
        st = stats.get(str(i)) or {}
        wrong = int(s.get("wrong_count") or 0)
        hypo = s.get("hypotheses") or []
        wrong_total += wrong
        hint_total += int(st.get("hints") or 0)
        hypo_events += sum(int(h.get("count") or 0) for h in hypo if isinstance(h, dict))
        rows.append(
            {
                "no": i,
                "what": _slice_card_text(str(s.get("assertion") or ""), ""),
                "wrong_count": wrong,
                "attempts": int(st.get("attempts") or 0),
                "hints": int(st.get("hints") or 0),
                "scaffold_max": int(s.get("max_scaffold_reached") or 0),
                "misconceptions": sorted(
                    {
                        str(h.get("misconception"))
                        for h in hypo
                        if isinstance(h, dict) and h.get("misconception") not in (None, "null")
                    }
                ),
                "correct_count": int(s.get("correct_count") or 0),
            }
        )
    detours = [d for d in (plan.get("detours") or []) if isinstance(d, dict)]
    interaction_forms = [
        h.get("form") for h in (plan.get("interaction_history") or []) if isinstance(h, dict)
    ]
    # V4（§5.6 数据飞轮可见性）：脆弱点行——routing_state 内 fragile 节点 ×
    # 步 kp_name 列表（「慢而对」不是熟练，回放卡可见）
    fragile_points: list[dict] = []
    routing_state = plan.get("routing_state") if isinstance(plan.get("routing_state"), dict) else {}
    for key, node in routing_state.items():
        if not (isinstance(key, str) and key.startswith("s") and isinstance(node, dict)):
            continue
        if not node.get("fragile"):
            continue
        try:
            sno = int(key[1:])
        except ValueError:
            continue
        step = steps[sno - 1] if 1 <= sno <= len(steps) and isinstance(steps[sno - 1], dict) else {}
        fragile_points.append(
            {"step_no": sno, "kp_name": str(step.get("kp_name") or step.get("kp_code") or "")}
        )
    if (
        wrong_total == 0
        and hint_total == 0
        and hypo_events == 0
        and not detours
        and not fragile_points
    ):
        return None
    out = {
        "steps": rows,
        "totals": {
            "rounds": int(plan.get("rounds_total") or 0),
            "wrong_total": wrong_total,
            "hint_total": hint_total,
            "hypo_events": hypo_events,
            "detours": len(detours),
        },
        "forms_used": sorted({f for f in interaction_forms if f}),
        "tier_path": [
            {"tier": h.get("tier"), "reason": h.get("reason")}
            for h in ((plan.get("tier_state") or {}).get("history") or [])
            if isinstance(h, dict)
        ],
    }
    # V4：脆弱点行（「慢而对」回流可见；空列表不带键防前端渲染空行）
    if fragile_points:
        out["fragile_points"] = fragile_points
    # W6：FSRS 排期（与 fsrs.days_until 同源同值；无数据不带键）
    if fsrs_days is not None:
        try:
            days = round(float(fsrs_days), 1)
        except (TypeError, ValueError):
            days = None
        if days is not None and days >= 0:
            out["review_schedule"] = {"days_until": days}
    return out


# ========== W7 transfer 改条件点选 ==========


async def build_transfer_mods(chat_fn: ChatFn, question: str) -> dict | None:
    data = await _chat_json(
        chat_fn,
        prompts.TRANSFER_POSE,
        "题目：" + (question or "")[:400],
        timeout=_MATERIAL_TIMEOUT_S,
        max_tokens=280,
    )
    if not isinstance(data, dict) or not isinstance(data.get("mods"), list):
        return None
    mods = []
    for m in data["mods"][:3]:
        if isinstance(m, dict) and m.get("target") and isinstance(m.get("options"), list):
            opts = [str(o)[:24] for o in m["options"][:2] if o]
            if len(opts) >= 2:
                mods.append({"target": str(m["target"])[:16], "options": opts})
    return {"mods": mods[:3]} if mods else None


def text_summary(form: str, payload: dict) -> str:
    """交互回传的文本化摘要（历史回显 + LLM 判答兜底双用途，§6.2）"""
    if not isinstance(payload, dict):
        return "[作答]"
    if form == "annotate":
        sel = payload.get("selected_tokens") or payload.get("picked_regions") or []
        return f"[圈画] 选中 {len(sel)} 处"
    if form == "triage":
        a = payload.get("assignment") or {}
        return "[分拣] " + "、".join(f"{k}→{v}" for k, v in list(a.items())[:6])
    if form == "restate_check":
        if payload.get("all_correct"):
            return "[挑错] 我认为全部正确"
        return f"[挑错] 第 {payload.get('bad_sentence')} 句有问题"
    if form == "sequence":
        return "[排序] " + "→".join(payload.get("order") or [])
    if form == "route_commit":
        return f"[押注] 押 {payload.get('wager')}（理由 {int(payload.get('reason') or 0) + 1}）"
    if form == "assemble":
        parts = [
            str((v or {}).get("latex") if isinstance(v, dict) else v) for v in payload.values() if v
        ]
        return "[拼装] " + " ; ".join(parts[:3])
    if form == "cloze":
        b = payload.get("blanks") or {}
        return "[填空] " + "、".join(f"{k}={v}" for k, v in list(b.items())[:4])
    if form == "errorhunt":
        return f"[找错] {payload.get('bad_line')}，错因 {int(payload.get('cause_choice') or 0) + 1}"
    if form == "selfex":
        return f"[解释] 选了 {int(payload.get('chosen') or 0) + 1}"
    if form == "binary":
        return f"[判断] 选了 {payload.get('choice')}"
    if form == "numline":
        return "[数轴标注] " + str(payload.get("segments") or payload.get("drops") or "")[:60]
    if form == "figure_probe":
        return f"[图上点选] {len(payload.get('picked') or [])} 个点"
    if form == "figure_slider":
        return f"[滑块] {payload.get('values')}"
    if form == "expr_input":
        return f"[表达式] {str(payload.get('latex') or '')[:40]}"
    return "[作答] " + str(payload)[:60]


def normalize_expr_for_display(s: str) -> str:
    return normalize_for_compare(s or "")


# ===================================================================== #
#  V4（student-guided-solving-v4 DESIGN §4.3 / B5）：5 新形式程序化物料构建
#  沿 build_assemble_spec/build_cloze_spec 样板：零 LLM 可确定性单测，标准答案
#  只进 `_` 前缀键；学生可见文本过 _leak_check；拿不到物料返回 None（fail-open，
#  main 下发层沿降级链 expr_input → free_text(last_resort)）。
# ===================================================================== #

# 符号判断关键词（与 main._traits_of is_sign_judgment 同词表——单一事实源放此，
# main 引用本常量避免两份漂移）
SIGN_JUDGMENT_RE = re.compile(
    r"单调|递增|递减|符号|正负|取正|取负|大于零|小于零|充要|充分|必要|奇偶"
)
_INTERVAL_SEMANTICS_RE = re.compile(r"区间|∪|\(-∞|-∞<|x<|x>|x≤|x≥|, *[-0-9]")


def is_sign_judgment_step(step: dict) -> bool:
    """步断言/reason 是否符号判断时刻（R-二元必二元的识别器，traits owner）。"""
    blob = str((step or {}).get("assertion") or "") + str((step or {}).get("reason") or "")
    return bool(SIGN_JUDGMENT_RE.search(blob))


def _extract_boundary_points(text: str) -> list[float]:
    """从断言抽取区间端点/临界点（程序化启发式：-∞ 排除；整数/一位小数）。"""
    pts: list[float] = []
    for m in re.finditer(r"-?\d+(?:\.\d)?", text or ""):
        try:
            v = float(m.group(0))
        except ValueError:
            continue
        if abs(v) <= 1000 and v not in pts:
            pts.append(v)
    return pts[:6]


def build_binary_spec(
    step: dict,
    *,
    plan: dict | None = None,
    current_step: int = 0,
    question: str | None = None,
) -> dict | None:
    """binary 判断按钮组物料（R-二元必二元）：从步断言识别正/负/为零语义 →
    三元按钮组；错误项绑定 maps_to 误解（hinge：答错即定位前置误解）。
    无符号判断语义返回 None（fail-open → 下一形式）。"""
    assertion = str((step or {}).get("assertion") or "")
    reason = str((step or {}).get("reason") or "")
    blob = f"{assertion} {reason}"
    if not SIGN_JUDGMENT_RE.search(blob):
        return None
    positive = bool(re.search(r"> ?0|为正|取正|大于零|恒正|递增", blob))
    negative = bool(re.search(r"< ?0|为负|取负|小于零|恒负|递减", blob))
    options: list[dict] = [
        {"id": "pos", "label": "正（> 0）", "maps_to": {"misconception": "concept"}},
        {"id": "neg", "label": "负（< 0）", "maps_to": {"misconception": "sign_flip"}},
        {"id": "zero", "label": "为零（= 0）", "maps_to": {"misconception": "calculation"}},
    ]
    if positive and not negative:
        correct = "pos"
    elif negative and not positive:
        correct = "neg"
    else:
        return None  # 正负语义混同/无法判定 → 不冒充可判
    q = question or f"结合条件判断：{assertion[:40]}——它取正还是取负？"
    if plan is not None and not _leak_check(q, plan, current_step):
        return None
    # 正确项不放 maps_to；干扰项带误解映射
    for opt in options:
        if opt["id"] == correct:
            opt.pop("maps_to", None)
    return {
        "question": q[:120],
        "options": options,
        "_correct": correct,
    }


_NUM_INEQ_RE = re.compile(
    r"(?:x\s*([<>≤≥])\s*(-?\d+(?:\.\d+)?))|(?:(-?\d+(?:\.\d+)?)\s*([<>≤≥])\s*x)"
)


_DERIV_EXPR_RE = re.compile(r"(?:f|g|y|h)\s*['′]\s*\(\s*x\s*\)\s*=\s*([^，。；;\n]+)")


def _sign_table_from_derivative(step: dict) -> dict | None:
    """从 f'(x)=… 用 sympy 求实根并按同一 tick 分区采样定符号。

    这是 A1 的真值来源：不再用正则猜「单断点/两段」，也不会把 3、6 这类
    系数当作断点。解析/求根失败返回 None（调用方不发卡，不伪造真值）。
    """
    assertion = str((step or {}).get("assertion") or "")
    m = _DERIV_EXPR_RE.search(assertion)
    if not m:
        return None
    raw = m.group(1).strip().strip("$").strip()
    raw = raw.replace("\\cdot", "*").replace("\\times", "*").replace("\\,", "")
    raw = re.sub(r"\\left|\\right", "", raw)
    if not raw or len(raw) > 160:
        return None
    try:
        import sympy as sp
        from sympy.parsing.sympy_parser import (
            convert_xor,
            implicit_multiplication_application,
            parse_expr,
            standard_transformations,
        )

        x = sp.Symbol("x")
        trans = standard_transformations + (implicit_multiplication_application, convert_xor)
        expr = parse_expr(raw, transformations=trans, local_dict={"x": x}, evaluate=True)
        roots_set = sp.solveset(expr, x, domain=sp.S.Reals)
        roots = []
        for r in roots_set if hasattr(roots_set, "__iter__") else []:
            if getattr(r, "is_real", False) and getattr(r, "is_number", False):
                roots.append(float(sp.N(r)))
        roots = sorted({round(v, 4) for v in roots})
    except Exception:
        return None
    if not (1 <= len(roots) <= 4):
        return None
    lo = round(roots[0] - 2.0, 4)
    hi = round(roots[-1] + 2.0, 4)
    ticks = sorted({lo, *roots, hi})
    segments: list[dict] = []
    for a, b in zip(ticks, ticks[1:], strict=False):
        mid = (a + b) / 2
        try:
            val = float(sp.N(expr.subs(x, mid)))
        except Exception:
            return None
        if not (val > 0 or val < 0):
            return None
        segments.append({"from": a, "to": b, "sign": "pos" if val > 0 else "neg"})
    if not segments:
        return None
    return {
        "mode": "sign",
        "axis": {"min": lo, "max": hi, "points": ticks},
        "prompt": "在数轴上标出每个区间内导数的符号（正/负）",
        "_segments": segments,
    }


_SIGN_STMT_RE = re.compile(
    r"当\s*([^；;，,。]+?)\s*时\s*[，,]?\s*\$?\s*f\s*['′]\s*\(\s*x\s*\)\s*([<>])\s*0"
)
_SIGN_PART_RE = re.compile(r"x\s*(<|>)\s*(-?\d+(?:\.\d+)?)")
_SIGN_CHAIN_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*<\s*x\s*<\s*(-?\d+(?:\.\d+)?)")


def _parse_sign_statement_intervals(cond: str, sign: str) -> list[tuple[float, float, str]] | None:
    intervals: list[tuple[float, float, str]] = []
    for part in re.split(r"或|,|，", cond):
        part = part.strip()
        if not part:
            continue
        m = _SIGN_CHAIN_RE.search(part)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo < hi:
                intervals.append((lo, hi, sign))
            continue
        m = _SIGN_PART_RE.search(part)
        if m:
            k = float(m.group(2))
            if m.group(1) == "<":
                intervals.append((float("-inf"), k, sign))
            else:
                intervals.append((k, float("inf"), sign))
            continue
        return None
    return intervals or None


def _sign_table_from_sign_statement(step: dict) -> dict | None:
    """解析「当 x<-1 或 x>1 时 f'(x)>0；当 -1<x<1 时 f'(x)<0」型断言。

    真值区间直接来自题面陈述，再按同一 tick 分区采样核对；冲突/缺口→None。
    """
    assertion = str((step or {}).get("assertion") or "")
    matches = list(_SIGN_STMT_RE.finditer(assertion))
    if not matches:
        return None
    intervals: list[tuple[float, float, str]] = []
    for m in matches:
        sign = "pos" if m.group(2) == ">" else "neg"
        parsed = _parse_sign_statement_intervals(m.group(1), sign)
        if not parsed:
            return None
        intervals.extend(parsed)
    finite = [v for lo, hi, _ in intervals for v in (lo, hi) if math.isfinite(v)]
    if not finite:
        return None
    lo_bound = round(min(finite) - 2.0, 4)
    hi_bound = round(max(finite) + 2.0, 4)
    ticks = sorted({lo_bound, *[round(v, 4) for v in finite], hi_bound})
    segments: list[dict] = []
    for a, b in zip(ticks, ticks[1:], strict=False):
        mid = (a + b) / 2
        signs = {sign for lo, hi, sign in intervals if lo < mid < hi}
        if len(signs) != 1:
            return None
        segments.append({"from": a, "to": b, "sign": signs.pop()})
    if not segments:
        return None
    return {
        "mode": "sign",
        "axis": {"min": lo_bound, "max": hi_bound, "points": ticks},
        "prompt": "在数轴上标出每个区间内导数的符号（正/负）",
        "_segments": segments,
    }


def _sign_table_from_assertion(step: dict) -> dict | None:
    return _sign_table_from_derivative(step) or _sign_table_from_sign_statement(step)


def build_numline_spec(
    step: dict,
    *,
    mode: str = "sign",
    plan: dict | None = None,
    current_step: int = 0,
) -> dict | None:
    """numline 数轴物料（R-区间答案不让学生打字：解集/符号表一律 numline）。
    mode=sign：从断言抽区间边界与正负语义 → 符号段标准（_segments）；
    mode=drag：边界点作拖放定位目标（驻点/零点估值）。
    抽取失败返回 None。"""
    assertion = str((step or {}).get("assertion") or "")
    reason = str((step or {}).get("reason") or "")
    blob = f"{assertion} {reason}"
    pts = _extract_boundary_points(blob)
    if not pts:
        return None
    lo = min(pts) - 2
    hi = max(pts) + 2
    ticks = sorted({round(v, 2) for v in ([lo] + pts + [hi])})
    if mode == "drag":
        # 答案坐标放 _targets（下发层剥离）；公开 targets 只给标签，
        # 前端初始位置不取答案（防「不动即对」）。
        targets = [{"id": f"t{i + 1}", "label": f"点{i + 1}"} for i in range(len(pts[:3]))]
        answer_targets = [{"id": f"t{i + 1}", "x": v, "tol": 0.5} for i, v in enumerate(pts[:3])]
        prompt = "把关键点（零点/驻点）拖到数轴上大致的位置"
        if plan is not None and not _leak_check(prompt, plan, current_step):
            return None
        return {
            "mode": "drag",
            "axis": {"min": lo, "max": hi, "points": ticks},
            "prompt": prompt,
            "targets": targets,
            "require_moved": True,
            "_targets": answer_targets,
        }
    # mode=sign：优先从 f'(x)=… 用 sympy 生成多段真值（A1 主路径）。
    table = _sign_table_from_assertion(step)
    if table is not None:
        if plan is not None and not _leak_check(table["prompt"], plan, current_step):
            return None
        return table
    # 退化路径：只支持「单断点 + 两侧符号相反」。
    # 真值与前端分段必须用同一 tick 分区（P6 E1 B2/E3 E3-06）：
    # 解析不出唯一断点 / 同时出现递增+递减 → 返回 None，不发全轴单段骗卡。
    positive = bool(re.search(r"为正|取正|大于零|递增", blob))
    negative = bool(re.search(r"为负|取负|小于零|递减", blob))
    if not (positive ^ negative):
        return None
    m = _NUM_INEQ_RE.search(blob)
    if not m:
        return None
    op, right, left, op2 = m.groups()
    try:
        k = float(right if right is not None else left)
    except (TypeError, ValueError):
        return None
    sign = "pos" if positive else "neg"
    other = "neg" if sign == "pos" else "pos"
    sign_lo = min(k - 2, k)
    sign_hi = max(k + 2, k)
    ticks = [sign_lo, k, sign_hi]
    if (op or op2) in ("<", "≤"):
        segments = [
            {"from": sign_lo, "to": k, "sign": sign},
            {"from": k, "to": sign_hi, "sign": other},
        ]
    else:
        segments = [
            {"from": sign_lo, "to": k, "sign": other},
            {"from": k, "to": sign_hi, "sign": sign},
        ]
    prompt = "在数轴上标出每个区间内式子的符号（正/负）"
    if plan is not None and not _leak_check(prompt, plan, current_step):
        return None
    return {
        "mode": "sign",
        "axis": {"min": sign_lo, "max": sign_hi, "points": ticks},
        "prompt": prompt,
        "_segments": segments,
    }


def figure_plan_parts(figure: dict | None) -> list[dict]:
    """figure plan 的多层 params 展开（step.figure 常为 {"params": {type, params:{...}}}）"""
    if not isinstance(figure, dict):
        return []
    parts = [figure]
    cur = figure
    for _ in range(2):
        nxt = cur.get("params") if isinstance(cur, dict) else None
        if not isinstance(nxt, dict):
            break
        parts.append(nxt)
        cur = nxt
    return parts


def figure_kind_of(figure: dict | None) -> str:
    for part in figure_plan_parts(figure):
        kind = part.get("type")
        if isinstance(kind, str) and kind:
            return kind
    return ""


def figure_probe_points(figure: dict | None) -> list[dict]:
    """可点目标：在 figure plan 各层里找带 x/y 的点对象（points/objects/elements）。"""
    for part in figure_plan_parts(figure):
        for key in ("points", "objects", "elements"):
            val = part.get(key)
            if isinstance(val, list):
                pts = [p for p in val if isinstance(p, dict) and {"x", "y"} <= set(p.keys())]
                if pts:
                    return pts
    return []


def build_figure_probe_spec(
    step: dict,
    figure: dict | None,
    *,
    plan: dict | None = None,
    current_step: int = 0,
) -> dict | None:
    """figure_probe 图上点选物料：消费 plan.steps[].figure 现有 plan JSON
    （MathFigure 渲染底座），从图对象中取可点目标（标记点/极值点）。
    无 figure plan 或图内无点对象 → None（无图题自动不命中，DESIGN §12.4）。"""
    if not isinstance(figure, dict):
        return None
    if figure_kind_of(figure) != "function":
        return None  # FigureProbe 只采样 function 曲线（Critic §1.2）
    raw_points = figure_probe_points(figure)
    if not raw_points:
        return None
    targets = [
        {"id": str(p.get("id") or f"p{i + 1}"), "x": float(p["x"]), "y": float(p["y"]), "tol": 0.5}
        for i, p in enumerate(raw_points[:3])
    ]
    prompt = str((step or {}).get("assertion") or "")[:60] or "在图上点出题目要求的关键点"
    if plan is not None and not _leak_check(prompt, plan, current_step):
        return None
    # 泄题纪律：目标坐标放 _targets（下发层剥离）；渲染用 figure 去掉 points，
    # 否则「点出交点」时交点已画在图上，退化成点可见点。
    view_figure = copy.deepcopy(figure)
    for part in figure_plan_parts(view_figure):
        part.pop("points", None)
    return {
        "figure": view_figure,
        "mode": "point",
        "prompt": prompt,
        "_targets": targets,
    }


def build_figure_slider_spec(
    step: dict,
    figure: dict | None,
    *,
    plan: dict | None = None,
    current_step: int = 0,
) -> dict | None:
    """figure_slider 滑块参数试探物料：从 figure plan 抽参数化对象（含 a/b/k 等
    参数键）→ 滑块组；_answer 由断言中的参数值给出。抽不到 → None。"""
    if not isinstance(figure, dict):
        return None
    params = figure.get("params") if isinstance(figure.get("params"), dict) else None
    if not params:
        return None
    sliders = []
    answers: dict[str, dict] = {}
    for k, v in list(params.items())[:3]:
        try:
            val = float(v)
        except (TypeError, ValueError):
            continue
        sliders.append({"id": str(k), "min": val - 3, "max": val + 3, "step": 0.5, "value": val})
        answers[str(k)] = {"value": val, "tol": 0.5}
    if not sliders:
        return None
    prompt = str((step or {}).get("assertion") or "")[:60] or "拖动滑块，让图与题目条件一致"
    if plan is not None and not _leak_check(prompt, plan, current_step):
        return None
    return {
        "figure": figure,
        "sliders": sliders,
        "prompt": prompt,
        "_answer": answers,
    }


_DEFAULT_KEYPAD = ["x", "^2", "(", ")", "/", "√", "π", "+", "-"]


def build_expr_input_spec(
    step: dict,
    *,
    plan: dict | None = None,
    current_step: int = 0,
    prompt: str | None = None,
) -> dict | None:
    """expr_input（last_resort 专用，非裸 LaTeX 文本框）：从本步断言提目标式作
    _answers.expr；keypad 按题裁剪（目标式 tokens + 基础键）。

    T05 P0：只接受「显式 answer/expr」或**恰好一个**行内公式的断言。多公式断言
    （如 `f'(x)=0` 的根 + 三个区间）不能取最后一个片段当标准答案——真实结论会被
    判 wrong；此时返回 None，由 T18 降级 free_text（LLM 按完整断言判答）。
    """
    step = step or {}
    # T05 P1：不信任任何外部/未来的 step.answer 显式字段——当前没有生产者，
    # 若被写入片段会绕过唯一性守卫。目标式只从断言唯一结论推导。
    answer = extract_unique_math_expr(str(step.get("assertion") or ""))
    if not answer:
        return None
    from app.skills.socratic_solver.mathcheck import tokenize_expr

    toks = [t for t in tokenize_expr(answer) if t.strip()]
    keypad = list(dict.fromkeys([t for t in toks if len(t) <= 4] + _DEFAULT_KEYPAD))[:14]
    lead = prompt or "写出这一步的完整式子（点选面板输入）"
    if plan is not None and not _leak_check(lead, plan, current_step):
        return None
    return {
        "prompt": lead[:120],
        "keypad": keypad,
        "_answers": {"expr": answer},
    }


def build_step_substeps(
    step: dict,
    prev_step: dict | None = None,
    *,
    plan: dict | None = None,
    current_step: int = 0,
) -> list[dict] | None:
    """L3 当前步拆解（DESIGN §5.5）：把当前步拆为 2-3 个结构化子交互
    （做选择而非写答案）：binary 符号判断 → cloze 关系空位 → assemble 终式。
    程序化从断言提取；可拆的子交互 <2 → None（退 L2 概念卡）。"""
    substeps: list[dict] = []
    binary = build_binary_spec(step, plan=plan, current_step=current_step)
    if binary is not None:
        substeps.append({"form": "binary", "spec": binary, "lead": "先判断这一步的符号方向"})
    cloze = build_cloze_spec(step, blanks=1, mode="imitate", plan=plan, current_step=current_step)
    if cloze is not None:
        substeps.append({"form": "cloze", "spec": cloze, "lead": "补上这一步的关键关系"})
    if len(substeps) < 2:
        # T05 review：无行内公式的符号型断言（如「当 x<-1 时 f'(x) 恒为负」）
        # 无法走 cloze/assemble，但 binary + numline 都是程序化可建的合法子交互；
        # 旧链只试到 assemble，导致这类步骤拆解失败退回 L2。
        numline = build_numline_spec(step, mode="sign", plan=plan, current_step=current_step)
        if numline is not None:
            substeps.append({"form": "numline", "spec": numline, "lead": "把符号变化标在数轴上"})
    if len(substeps) < 2:
        assemble = build_assemble_spec(
            step, prev_step, plan=plan, current_step=current_step, palette_size=6
        )
        if assemble is not None:
            substeps.append({"form": "assemble", "spec": assemble, "lead": "拼出这一步的式子"})
    if len(substeps) < 2:
        return None
    return substeps[:3]


async def build_transfer_check_spec(
    chat_fn: ChatFn,
    *,
    question: str,
    check_question: str,
    check_answer: str,
    plan: dict,
    current_step: int,
) -> dict | None:
    """平行迁移题物料（§7.3）：以检验题为模板**同构不同数**——LLM 生成 +
    程序校验（答案必须与原检验题不同但结构同存），过泄题检查；失败返回 None
    （迁移是巩固不是第二道门，调用方 fail-open 直接 bridge）。"""
    data = await _chat_json(
        chat_fn,
        prompts.TRANSFER_MATERIAL_SYSTEM,
        "原检验小题："
        + (check_question or "")[:200]
        + "\n原检验答案形态（仅参考结构，禁止原样复用数值）："
        + (check_answer or "")[:60]
        + "\n原题背景（禁止泄入小题）："
        + (question or "")[:200],
        timeout=_MATERIAL_TIMEOUT_S,
        max_tokens=400,
    )
    if not isinstance(data, dict):
        return None
    tq = str(data.get("question") or "").strip()
    ta = str(data.get("answer") or "").strip()
    if not tq or not ta:
        return None
    if normalize_for_compare(ta) == normalize_for_compare(check_answer):
        return None  # 同数不算迁移题
    if not _leak_check(tq, plan, current_step):
        return None
    return {"question": tq[:300], "answer": ta[:200]}


async def build_probe_spec(
    chat_fn: ChatFn,
    *,
    gap_kp_name: str,
    misconception: str | None,
    mastery_desc: str,
    plan: dict,
    current_step: int,
) -> dict | None:
    """probe 探测题物料（§7.1）：gap KP 不在原题 plan 内、无断言可程序化提取——
    LLM 单题生成（~30 秒可答的判断/快筛题 + 2-3 选项含 maps_to），包装为 binary
    spec。生成失败 → None（fail-open：跳过 probe 直接 teach，probe 是证实根因的
    手段不是闸门）。泄题拦截由 main._detour_material_leak 扩列 probe_question 承担。"""
    data = await _chat_json(
        chat_fn,
        prompts.PROBE_MATERIAL_SYSTEM,
        prompts.PROBE_MATERIAL_USER.format(
            kp_name=gap_kp_name,
            misconception_zh=prompts.MISCONCEPTION_NAMES_ZH.get(misconception or "", "未定位"),
            mastery_desc=mastery_desc,
        ),
        timeout=_MATERIAL_TIMEOUT_S,
        max_tokens=300,
    )
    if not isinstance(data, dict):
        return None
    q = str(data.get("question") or "").strip()
    if not q:
        return None
    options: list[dict] = []
    correct_id: str | None = None
    for i, opt in enumerate((data.get("options") or [])[:3]):
        if not isinstance(opt, dict) or not opt.get("text"):
            continue
        oid = f"o{i + 1}"
        item: dict = {"id": oid, "label": str(opt["text"])[:30]}
        if not opt.get("correct"):
            item["maps_to"] = {"misconception": str(opt.get("misconception") or "concept")[:16]}
        else:
            correct_id = oid
        options.append(item)
    if correct_id is None or len(options) < 2:
        return None
    return {"question": q[:160], "options": options, "_correct": correct_id}


# ========== V4 RC4/A8：T9/L4 同构不同数孪生题（确定性程序化换数，零 LLM） ==========

_TWIN_FUNC_DEF_RE = re.compile(r"([a-zA-Z]\w*)\(\s*([a-zA-Z])\s*\)\s*=\s*([^，。；,;\n$]+)")
_TWIN_EVAL_POINT_RE = re.compile(r"([a-zA-Z]\w*)\(\s*(-?\d+(?:\.\d+)?)\s*\)")
_TWIN_INLINE_MATH_RE = re.compile(r"\$([^$]+)\$")
_TWIN_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _latex_expr_to_python(tex: str) -> str | None:
    """受限 LaTeX→Python 表达式转换（幂/分数/根号/乘号/隐式乘法）；
    转换异常返回 None（调用方诚实降级，不硬猜）。"""
    try:
        s = str(tex or "").strip()
        if not s:
            return None
        s = re.sub(r"\\left|\\right", "", s)
        s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\div", "/")
        s = re.sub(r"\\d?frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", s)
        s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
        s = s.replace("^", "**")
        s = re.sub(r"\\[a-zA-Z]+", "", s)  # 残余 LaTeX 命令剥离（转不出的形态交给 sympy 失败）
        s = re.sub(r"[{}$]", "", s)
        s = re.sub(r"(\d)([a-zA-Z(])", r"\1*\2", s)
        s = re.sub(r"([a-zA-Z)])(\()", r"\1*\2", s)
        s = re.sub(r"\)(\d|[a-zA-Z])", r")*\1", s)
        return s
    except Exception:  # noqa: BLE001
        return None


def _twin_sample_point(original_numbers: set[str], seed: str) -> int | None:
    """确定性采样新代入点：md5(seed) 决定候选遍历序，避开原题全部数字（「与原题
    不同数」的程序保证）；1-12 全部撞上才返回 None。"""
    import hashlib

    digest = hashlib.md5(str(seed).encode()).hexdigest()
    order = sorted(range(1, 13), key=lambda i: digest[i % len(digest)])
    num_set: set[float] = set()
    for n in original_numbers:
        try:
            num_set.add(float(n))
        except ValueError:
            continue
    for cand in order:
        if float(cand) not in num_set:
            return cand
    return None


async def build_twin_check_spec(
    *,
    check_question: str,
    check_answer: str,
    plan: dict,
    current_step: int,
    seed: str,
) -> dict | None:
    """T9/L4 同构不同数孪生题（RC4/A8；确定性程序化，零 LLM——rt_twin 不再复用
    detour 状态机的 LLM 补课链）。源 = detour 检验题（已下发给学生的公开物料，
    无泄题面）。构造 = **代入求值型换数**：对题干中的赋值点「x=a」换确定性采样
    点 t（md5(seed) 定序、避开原题全部数字），函数式经受限 LaTeX→Python 转换后
    sympy 沙箱程序化重算答案——同构（同一函数式/同一方法）、不同数（t 与重算
    答案均 ≠ 原值）、确定性（零 LLM）。
    题干不是可重算形态（无赋值点 / 函数式多变量 / 转换或求值失败）→ 返回 None
    （调用方显式降级为 nudge 卡收尾，绝不静默冒充换数）。"""
    question = str(check_question or "").strip()
    if not question:
        return None
    # 函数定义式（f(x)=3x^2-2x+1）：inline math 段优先，退回全文匹配
    func_def = None
    for seg in [m.strip() for m in _TWIN_INLINE_MATH_RE.findall(question)] + [question]:
        m = _TWIN_FUNC_DEF_RE.search(seg)
        if m is not None:
            func_def = m
            break
    if func_def is None:
        return None
    fname, var, rhs = func_def.group(1), func_def.group(2), func_def.group(3).strip()
    if not rhs:
        return None
    # 求值点（f(2)）：须与函数定义同名（「求 f(2) 的值」形态）
    eval_points = [(m.group(1), m.group(2)) for m in _TWIN_EVAL_POINT_RE.finditer(question)]
    if not any(fn == fname for fn, _v in eval_points):
        return None
    # 变量唯一性：函数式自由变量（排除函数名 token）必须恰为定义变量
    from app.skills.socratic_solver.mathcheck import FN_TOKENS

    letters = set(re.findall(r"[a-zA-Z]+", rhs)) - set(FN_TOKENS) - {fname}
    if letters != {var}:
        return None
    nums = set(_TWIN_NUMBER_RE.findall(question)) | set(
        _TWIN_NUMBER_RE.findall(str(check_answer or ""))
    )
    t = _twin_sample_point(nums, seed)
    if t is None:
        return None
    py_expr = _latex_expr_to_python(rhs)
    if not py_expr:
        return None
    from app.providers.sandbox import run_sandbox

    code = (
        "from sympy import *\n"
        "x = symbols('x')\n"
        f"val = ({py_expr}).subs(x, {t})\n"
        "print(nsimplify(val))\n"
    )
    try:
        res = await run_sandbox(code, timeout_ms=4000)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(res, dict) or res.get("exec_status") != "pass":
        return None
    stdout = str(res.get("stdout") or "").strip()
    answer = stdout.splitlines()[-1].strip() if stdout else ""
    if not answer or len(answer) > 24:
        return None
    twin_question = (
        f"同款方法，换一组数再练一次：已知 ${fname}({var}) = {rhs}$，求 ${fname}({t})$ 的值。"
    )
    if not _leak_check(twin_question, plan, current_step):
        return None
    return {"question": twin_question, "answer": answer, "mode": "substitution", "sample_point": t}
