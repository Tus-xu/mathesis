"""情绪规则内核（kernel/emotion.py）

从已退役的 ``app.kernel.precheck`` 中迁出的纯规则函数：情绪词库检测与连续情绪
轮数统计。零 IO、零模型调用，同句消息结果必然一致。

情绪检测必须保守——含实质任务内容的轻度吐槽（"这题好烦怎么做"）不劫持，
只有强痛苦信号或无任务内容的情绪表达才优先响应。
"""

# 强痛苦信号：命中即最优先响应（即使消息带任务内容，先处理人再处理题）
_STRONG_DISTRESS = (
    "不想学",
    "不想活",
    "放弃学习",
    "想放弃",
    "崩溃了",
    "要崩溃",
    "考砸了",
    "考废了",
    "抑郁",
    "焦虑得",
    "压力好大",
    "受不了了",
    "撑不住",
    "讨厌数学",
    "恨数学",
)

# 轻度受挫：仅当消息无实质任务内容时才判定为情绪求助
# （"这题好烦怎么做"仍走解题——题比情绪具体时先解题）
_MILD_FRUSTRATION = (
    "好烦",
    "烦死",
    "难过",
    "沮丧",
    "心累",
    "emo",
    "学不进去",
    "没信心",
    "自卑",
)

# 情绪标签（供 chat 共情提示与后续 L1-5 干预统计）
_EMOTION_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("挫败", ("学不会", "考砸", "考废", "没信心", "自卑")),
    ("焦虑", ("焦虑", "压力", "撑不住", "受不了")),
    ("厌倦", ("不想学", "讨厌数学", "恨数学", "放弃", "学不进去")),
    ("低落", ("难过", "沮丧", "心累", "emo", "好烦", "烦死", "崩溃", "抑郁", "不想活")),
)

# 正向信号（B8，B-C3「正反馈夸行为不夸人格」）：学生报喜/进步/感谢。
# 与轻度受挫同一护栏：仅当消息无实质任务内容时才判定
# （"我做对了，再出一道更难的"仍走出题——题比情绪具体时先解题）。
_POSITIVE_SIGNALS = (
    "我做对了",
    "做出来了",
    "终于懂了",
    "我懂了",
    "全对",
    "都会了",
    "考好了",
    "进步了",
    "太开心了",
    "好开心",
    "谢谢老师",
)

# 合法情绪标签全集（脏值一律丢弃）
EMOTION_LABELS: frozenset[str] = frozenset([label for label, _ in _EMOTION_LABELS] + ["喜悦"])

# 数学结构字符：出现任一即视为有任务内容（结构性信号，非意图关键词表）
_TASK_SIGNAL_CHARS = ("=", "$", "\\", "√", "π", "≈", "≤", "≥")


def _has_task_substance(text: str) -> bool:
    """消息是否有实质任务内容（情绪词命中前的确定性护栏）。

    只用结构信号，不建意图关键词表：
    去空白后长度 ≥8，或含任一数学结构字符（数字 / = / $ / \\ / √ / π / ≈ / ≤ / ≥）。
    "你好""谢谢"这类无实质内容的消息返回 False → 情绪可优先响应。
    """
    compact = "".join(text.split())
    if len(compact) >= 8:
        return True
    if any(ch.isdigit() for ch in compact):
        return True
    return any(sig in compact for sig in _TASK_SIGNAL_CHARS)


def detect_emotion(message: str) -> str | None:
    """情绪词库检测（规则先行）。返回情绪标签或 None。

    强痛苦信号无条件命中（情绪求助永远最先响应）；
    轻度受挫词只在消息无实质任务内容时命中（避免劫持解题请求）。
    B8：正向信号（报喜/进步/感谢）同样受任务实质护栏约束，命中返回「喜悦」。
    """
    t = "".join((message or "").split())
    if not t:
        return None
    strong = any(w in t for w in _STRONG_DISTRESS)
    mild = any(w in t for w in _MILD_FRUSTRATION)
    if strong or (mild and not _has_task_substance(t)):
        for label, words in _EMOTION_LABELS:
            if any(w in t for w in words):
                return label
        return "低落"
    if any(w in t for w in _POSITIVE_SIGNALS) and not _has_task_substance(t):
        return "喜悦"
    return None


def count_emotion_streak(recent_messages: list[dict] | None) -> int:
    """连续情绪轮数（MultiESC 策略推进的轻量规则版）。

    recent_messages 为 working_memory 的活动线程窗口（含当前消息——主链路中
    当前 user 消息先于 skill 落库）。跳过最新一条 user 消息（本轮已由调用方判定
    为情绪轮），向前数连续命中 detect_emotion 的 user 消息条数，+1 即本轮轮数。
    窗口缺省时按第 1 轮处理（保守走完整三段式）。
    """
    if not recent_messages:
        return 1
    skipped_current = False
    streak = 0
    for m in reversed(recent_messages):
        if m.get("role") != "user":
            continue
        if not skipped_current:
            skipped_current = True
            continue
        if detect_emotion(str(m.get("content") or "")):
            streak += 1
        else:
            break
    return 1 + min(streak, 9)
