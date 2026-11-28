"""离线评测：题目 → 课标概念标注（kb-problem-linking Task 10）。

对一批带 gold `topicId` 的高中题目调用现有的 `tag_problem`，把每题的候选
按置信度排序后计算 recall@1/3/5、MRR 与平均耗时，输出 JSON 报告。

约束：
- 复用 `app.services.curriculum_topic_linker.tag_problem`，
  不新建第二套召回 / 标注；
- 整个评测共用**一个**数据库 session，结束后无条件 `rollback()`：
  题目缓存写入只发生在 savepoint 内，绝不 commit，
  除 `--out` 文件外不产生任何持久化；
- 纯函数（指标 / 过滤 / 读取 / 排名 / 汇总）不依赖数据库或 LLM，
  可单独测试。

用法（在 services/api 下）：
    .venv/Scripts/python.exe scripts/eval_curriculum_linking.py \
        --questions "$TEMP/taxonomy_questions.json" \
        --topics "$TEMP/topics.json" \
        --limit 200 \
        --out eval.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.curriculum_topic_linker import (
    DEFAULT_TAXONOMY_VERSION,
    FEWSHOT_TOPIC_CODES,
    MAX_CANDIDATES,
    STATUS_EMPTY,
    STATUS_ERROR,
    TopicTagResult,
    tag_problem,
)

MATH_PREFIX = "cnm_"
# 高中数学：课标 topics.json 里 10–14 为高中年级组（含高考复习层）。
HIGH_SCHOOL_GRADES = frozenset({10, 11, 12, 13, 14})
RECALL_KS = (1, 3, 5)
# tagger 明确表示“没召回/调用失败”的状态：
# 分数 0 不能当作真实评测结果。
UNUSABLE_STATUSES = frozenset({STATUS_EMPTY, STATUS_ERROR})

# main 退出码：0 = 可用评测；2 = 没有可用样本（报告仍会写出）。
EXIT_OK = 0
EXIT_UNUSABLE = 2

_TEXT_FIELDS = ("prompt", "question", "stem", "text")
_TOPIC_FIELDS = ("topicId", "topic_id")
_WRAPPER_KEYS = ("questions", "items", "data")

ChatFnFactory = Callable[[int], Callable[..., Awaitable[str]]]
Tagger = Callable[..., Awaitable[TopicTagResult]]


# --------------------------------------------------------------------------- #
# 数据契约
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class GoldQuestion:
    """一条评测样本：题面 + gold 课标 code。"""

    text: str
    topic_id: str


@dataclass
class EvalSample:
    """单题评测结果：排好序的候选、gold、耗时、tagger 状态。"""

    ranked: list[str] = field(default_factory=list)
    gold: str = ""
    latency_ms: float = 0.0
    status: str = ""


@dataclass
class EvalOutcome:
    """JSON 报告 + 只用于 stderr 诊断的样本元信息（不写进报告）。"""

    report: dict[str, Any]
    n: int
    status_counts: dict[str, int]
    empty_ranked: int
    unusable: int
    fewshot_skipped: int = 0


# --------------------------------------------------------------------------- #
# 纯函数：指标
# --------------------------------------------------------------------------- #


def recall_at_k(ranked: list[str], gold: str, k: int) -> float:
    """gold 是否出现在前 k 个候选；缺失 gold / k<=0 记 0.0。"""
    if not gold or k <= 0:
        return 0.0
    return 1.0 if gold in ranked[:k] else 0.0


def mrr(ranked: list[str], gold: str) -> float:
    """gold 首次出现位置的倒数排名；缺失 gold / 未命中记 0.0。"""
    if not gold:
        return 0.0
    for index, code in enumerate(ranked):
        if code == gold:
            return 1.0 / (index + 1)
    return 0.0


def _grade_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def high_school_codes(topics: list[Any]) -> set[str]:
    """从课标 topics.json 中取高中（grade 10–14）数学（`cnm_`）topic code。"""
    codes: set[str] = set()
    for item in topics:
        if not isinstance(item, dict):
            continue
        code = item.get("id")
        if not isinstance(code, str) or not code.startswith(MATH_PREFIX):
            continue
        grade = _grade_number(item.get("grade"))
        if grade in HIGH_SCHOOL_GRADES:
            codes.add(code)
    return codes


def _first_text(item: dict, fields: tuple[str, ...]) -> str:
    for key in fields:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def load_questions(path: str | Path) -> list[GoldQuestion]:
    """读取 gold 题目：支持 JSON 数组或带 questions/items/data 的包装对象。

    跳过不是对象、缺可用 `topicId`、或没有题面的条目。
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        items: list[Any] = data
    elif isinstance(data, dict):
        items = []
        for key in _WRAPPER_KEYS:
            value = data.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            raise ValueError(
                f"questions file has no question list ({', '.join(_WRAPPER_KEYS)}): {path}"
            )
    else:
        raise ValueError(f"questions file must be a JSON array or object: {path}")

    questions: list[GoldQuestion] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        topic_id = _first_text(item, _TOPIC_FIELDS)
        text = _first_text(item, _TEXT_FIELDS)
        if not topic_id or not text:
            continue
        questions.append(GoldQuestion(text=text, topic_id=topic_id))
    return questions


def load_topics(path: str | Path) -> list[Any]:
    """读取课标 topics.json：JSON 数组或带 `topics` 键的包装对象。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("topics"), list):
        return data["topics"]
    raise ValueError(f"topics file must be a JSON array or {{'topics': [...]}}: {path}")


def _confidence(topic: Any) -> float:
    try:
        value = float(topic.confidence)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return value


def rank_topics(
    result: TopicTagResult, valid_codes: set[str] | None = None
) -> list[str]:
    """按 confidence 降序排名，同分按 code 升序。

    空 code / valid_codes 之外的 code 丢弃；重复 code 只留最高置信度。
    """
    best: dict[str, float] = {}
    for topic in result.topics:
        code = str(getattr(topic, "code", "") or "").strip()
        if not code:
            continue
        if valid_codes is not None and code not in valid_codes:
            continue
        confidence = _confidence(topic)
        if code not in best or confidence > best[code]:
            best[code] = confidence
    return [code for code, _ in sorted(best.items(), key=lambda item: (-item[1], item[0]))]


def summarize(samples: list[EvalSample], *, taxonomy_version: str) -> dict[str, Any]:
    """汇总为固定键的报告；n=0 时所有指标与耗时均为 0.0。"""
    n = len(samples)
    if n == 0:
        return {
            "taxonomy_version": taxonomy_version,
            "n": 0,
            "recall@1": 0.0,
            "recall@3": 0.0,
            "recall@5": 0.0,
            "mrr": 0.0,
            "latency_ms": 0.0,
        }

    report: dict[str, Any] = {"taxonomy_version": taxonomy_version, "n": n}
    for k in RECALL_KS:
        report[f"recall@{k}"] = round(
            sum(recall_at_k(sample.ranked, sample.gold, k) for sample in samples) / n, 4
        )
    report["mrr"] = round(sum(mrr(sample.ranked, sample.gold) for sample in samples) / n, 4)
    report["latency_ms"] = round(sum(sample.latency_ms for sample in samples) / n, 2)
    return report


def diagnose(samples: list[EvalSample]) -> dict[str, Any]:
    """统计样本可用性。

    空/error 状态或没有任何候选的题目不能当作真实失败。
    返回 `{n, status_counts, empty_ranked, unusable}`；`unusable` 是
    “status ∈ {empty, error} 或 ranked 为空”的样本数。
    """
    status_counts: dict[str, int] = {}
    empty_ranked = 0
    unusable = 0
    for sample in samples:
        status_counts[sample.status] = status_counts.get(sample.status, 0) + 1
        ranked_empty = not sample.ranked
        if ranked_empty:
            empty_ranked += 1
        if ranked_empty or sample.status in UNUSABLE_STATUSES:
            unusable += 1
    return {
        "n": len(samples),
        "status_counts": status_counts,
        "empty_ranked": empty_ranked,
        "unusable": unusable,
    }


# --------------------------------------------------------------------------- #
# 评测与 CLI
# --------------------------------------------------------------------------- #


async def run_eval(
    questions: list[GoldQuestion],
    *,
    valid_codes: set[str],
    taxonomy_version: str,
    limit: int,
    chat_fn_factory: ChatFnFactory,
    session_factory: Callable[[], Any],
    tagger: Tagger | None = None,
) -> EvalOutcome:
    """过滤高中题 → 逐题 tag → 排名计分。

    整个评测共用一个 session，finally 无条件回滚。few-shot 示例使用的 topic
    按 spec §6.4 做 topic 隔离：这些 gold 题直接跳过（不计入 n，聚合在
    ``fewshot_skipped``）。
    """
    eligible = [question for question in questions if question.topic_id in valid_codes]
    fewshot_skipped = sum(
        1 for question in eligible if question.topic_id in FEWSHOT_TOPIC_CODES
    )
    selected = [
        question for question in eligible if question.topic_id not in FEWSHOT_TOPIC_CODES
    ][: max(limit, 0)]
    tag = tagger if tagger is not None else tag_problem
    samples: list[EvalSample] = []

    async with session_factory() as db:
        try:
            for index, question in enumerate(selected):
                chat_fn = chat_fn_factory(index)
                started = time.perf_counter()
                result = await tag(
                    db,
                    chat_fn,
                    question.text,
                    taxonomy_version=taxonomy_version,
                    limit=MAX_CANDIDATES,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                samples.append(
                    EvalSample(
                        ranked=rank_topics(result, valid_codes),
                        gold=question.topic_id,
                        latency_ms=elapsed_ms,
                        status=str(getattr(result, "status", "") or ""),
                    )
                )
        finally:
            # 缓存写入只在 savepoint 内；统一回滚保证除输出文件外零持久化。
            await db.rollback()

    return EvalOutcome(
        report=summarize(samples, taxonomy_version=taxonomy_version),
        fewshot_skipped=fewshot_skipped,
        **diagnose(samples),
    )


def _default_chat_fn_factory() -> ChatFnFactory:
    from app.providers.router import get_model_router

    router = get_model_router()

    def factory(index: int) -> Callable[..., Awaitable[str]]:
        async def chat_fn(messages, *, temperature, max_tokens, thinking, scene) -> str:
            result = await router.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=thinking,
                request_id=f"curriculum-eval-{index}",
                scene=scene,
            )
            return result["content"]

        return chat_fn

    return factory


def main(
    argv: list[str] | None = None,
    *,
    chat_fn_factory: ChatFnFactory | None = None,
    session_factory: Callable[[], Any] | None = None,
    tagger: Tagger | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate problem → curriculum topic tagging against gold topicIds"
    )
    parser.add_argument("--questions", required=True, help="gold questions JSON")
    parser.add_argument("--topics", required=True, help="taxonomy topics.json")
    parser.add_argument(
        "--limit", type=int, default=200, help="max high-school questions to evaluate"
    )
    parser.add_argument("--out", required=True, help="path to write the JSON report")
    parser.add_argument(
        "--taxonomy-version",
        default=DEFAULT_TAXONOMY_VERSION,
        help=f"taxonomy version used for tagging/cache (default: {DEFAULT_TAXONOMY_VERSION})",
    )
    args = parser.parse_args(argv)
    if args.limit <= 0:
        parser.error("--limit must be >= 1")

    valid_codes = high_school_codes(load_topics(args.topics))
    questions = load_questions(args.questions)
    if chat_fn_factory is None:
        chat_fn_factory = _default_chat_fn_factory()
    if session_factory is None:
        from app.models.database import async_session_factory

        session_factory = async_session_factory

    outcome = asyncio.run(
        run_eval(
            questions,
            valid_codes=valid_codes,
            taxonomy_version=args.taxonomy_version,
            limit=args.limit,
            chat_fn_factory=chat_fn_factory,
            session_factory=session_factory,
            tagger=tagger,
        )
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(outcome.report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(outcome.report, ensure_ascii=False))

    if outcome.fewshot_skipped:
        print(
            f"info: skipped {outcome.fewshot_skipped} high-school gold questions whose "
            "topic is used by few-shot examples (topic isolation)",
            file=sys.stderr,
        )

    if outcome.n == 0:
        print(
            "error: no high-school gold questions were evaluated "
            "(check --questions, --topics and --limit); report is not meaningful",
            file=sys.stderr,
        )
        return EXIT_UNUSABLE

    if outcome.unusable:
        print(
            "warning: "
            f"{outcome.unusable}/{outcome.n} samples had no usable candidates "
            f"(status_counts={json.dumps(outcome.status_counts, ensure_ascii=False)}, "
            f"empty_ranked={outcome.empty_ranked}); 0.0 may reflect missing taxonomy, "
            "provider failure or empty recall, not a genuine tagger miss",
            file=sys.stderr,
        )
        if outcome.unusable == outcome.n:
            print(
                "error: every evaluated sample was empty/error; report is not meaningful",
                file=sys.stderr,
            )
            return EXIT_UNUSABLE

    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
