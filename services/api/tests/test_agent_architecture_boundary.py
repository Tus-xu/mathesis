"""架构边界测试：新 Agent 不得依赖旧"对话编排层"。

这些测试是旧编排层清退（P5）的前置门禁：
- `app/agent/**` 不允许 import `app.kernel.precheck` / `IntentRouter` / `get_intent_router`；
- `knowledge.retrieve` 不允许直接 import `app.kernel.rag`（必须走既有 guided_v4 知识工具箱）；
- SSE 投影只允许一个 `_reply_events`（禁止第二套对话流）。
"""

from __future__ import annotations

import ast
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = API_ROOT / "app" / "agent"


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.append(node.module)
    return out


def _agent_modules() -> list[Path]:
    return [p for p in AGENT_DIR.rglob("*.py") if "__pycache__" not in p.parts]


def test_agent_package_does_not_import_legacy_orchestration():
    forbidden_prefixes = ("app.kernel.precheck", "app.kernel.router")
    offenders: list[str] = []
    for path in _agent_modules():
        for module in _imports(path):
            if module.startswith(forbidden_prefixes):
                offenders.append(f"{path.relative_to(API_ROOT)} -> {module}")
    assert not offenders, f"新 Agent 不得依赖旧编排层: {offenders}"


def test_knowledge_tool_does_not_bypass_existing_knowledge_toolset():
    """knowledge.retrieve 必须走 guided_v4 工具箱，禁止在 Agent 工具内直连 RAG 检索。"""
    path = AGENT_DIR / "tools" / "knowledge.py"
    source = path.read_text(encoding="utf-8")
    assert "guided_v4" in source
    # 允许为工具箱注入 rag 实例，但禁止在 Agent 工具内直接调用 rag/pipeline.retrieve。
    assert "rag.retrieve(" not in source
    assert "pipeline.retrieve(" not in source


def test_single_sse_projection():
    """新旧引擎共用同一个 _reply_events；禁止出现第二套对话流函数。"""
    source = (API_ROOT / "app" / "gateway" / "agent_router.py").read_text(encoding="utf-8")
    assert source.count("async def _reply_events(") == 1
    assert source.count("def _sse(") == 1
