"""AIPlatformAdapter 跟随平台 LLM profile（Task 5 / S5）。

背景：平台 .env 已切 ``LLM_ACTIVE_PROFILE=deepseek``（deepseek-flash，OpenAI 兼容官方
端点、原生图片输入），但 ppt_v2 adapter 历史上把文本/视觉钉死到 spark/xfyun pin 通道，
导致 PPT/教案的 regen/enrich/vision 仍走旧通道。本测试钉死新契约：

- 调用方未显式传 key + profile=deepseek → 文本/视觉都走 deepseek-flash（含
  ``{"thinking":{"type":"disabled"}}``），不再落回 spark/xfyun；
- profile=matrix → 使用平台 settings 的冻结矩阵路由（不再强制 spark）；
- 显式传 text_key 的旧路径仍是 spark pin（回归，spark 兼容分支不变）。

全部 FakeBackend / 纯配置，不触网。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm.ai_runs import MemoryAiRunsSink
from app.llm.gateway import AiRunMeta
from app.ppt_v2.adapters.ai import MODEL_TEXT, AIPlatformAdapter


class _FakeBackend:
    """记录每次外发参数；返回最小 OpenAI 形状响应。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def acompletion(self, *, model, messages, stream=False, **kw):
        self.calls.append({"model": model, "messages": messages, "stream": stream, **kw})
        message = SimpleNamespace(content="OK", reasoning_content=None, tool_calls=None)
        choice = SimpleNamespace(message=message, finish_reason="stop")
        return SimpleNamespace(
            choices=[choice],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=1),
            model=model,
        )


def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path, profile: str) -> None:
    """隔离机器 .env / 残留 LLM_* 环境，只保留测试显式设置。"""
    monkeypatch.chdir(tmp_path)  # LlmSettings env_file 是相对 CWD 的 .env
    for name in (
        "LLM_ACTIVE_PROFILE",
        "LLM_API_KEY_DEEPSEEK",
        "LLM_BASE_URL_DEEPSEEK",
        "LLM_MODEL_DEEPSEEK",
        "LLM_DEEPSEEK_THINKING",
        "LLM_THINKING_EXTRA_BODY",
        "LLM_OMIT_THINKING_EXTRA_BODY",
        "LLM_API_KEY_SPARK",
        "LLM_BASE_URL_SPARK",
        "LLM_MODEL_SPARK",
        "LLM_MODEL_LONGFORM",
        "MODEL_API_KEY",
        "VISION_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_ACTIVE_PROFILE", profile)


async def test_chat_follows_deepseek_platform_profile(monkeypatch, tmp_path) -> None:
    _isolate_env(monkeypatch, tmp_path, "deepseek")
    monkeypatch.setenv("LLM_API_KEY_DEEPSEEK", "sk-test")
    backend = _FakeBackend()
    ai = AIPlatformAdapter(backend=backend)

    await ai.chat([{"role": "user", "content": "hi"}], use_case="deck_enrich")

    call = backend.calls[0]
    assert call["model"] == "deepseek-flash"
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}


async def test_vision_follows_deepseek_platform_profile(monkeypatch, tmp_path) -> None:
    _isolate_env(monkeypatch, tmp_path, "deepseek")
    monkeypatch.setenv("LLM_API_KEY_DEEPSEEK", "sk-test")
    backend = _FakeBackend()
    ai = AIPlatformAdapter(backend=backend)

    text = await ai.vision("data:image/png;base64,AAAA", "看图")

    assert text == "OK"
    call = backend.calls[0]
    assert call["model"] == "deepseek-flash"
    # 原图原样传递（deepseek-flash 原生图片输入，不替换为 OCR 通道）
    content = call["messages"][0]["content"]
    assert content[1]["image_url"]["url"] == "data:image/png;base64,AAAA"


async def test_matrix_profile_uses_platform_settings(monkeypatch, tmp_path) -> None:
    _isolate_env(monkeypatch, tmp_path, "matrix")
    monkeypatch.setenv("LLM_API_KEY_DEEPSEEK", "sk-test")
    backend = _FakeBackend()
    ai = AIPlatformAdapter(backend=backend)

    await ai.chat([{"role": "user", "content": "hi"}], use_case="ppt_regen")

    call = backend.calls[0]
    # matrix = §2 冻结矩阵（deepseek 主/qwen 备），不再被 spark pin 截走
    assert call["model"] == "deepseek/deepseek-chat"
    assert "extra_body" not in call


async def test_explicit_text_key_keeps_spark_pin(monkeypatch, tmp_path) -> None:
    """回归：显式传 text_key 的旧路径仍 pin spark（平台 deepseek profile 不得改写）。"""
    _isolate_env(monkeypatch, tmp_path, "deepseek")
    monkeypatch.setenv("LLM_API_KEY_DEEPSEEK", "sk-test")
    backend = _FakeBackend()
    ai = AIPlatformAdapter(backend=backend, text_key="explicit-spark-key")

    await ai.chat([{"role": "user", "content": "hi"}], use_case="deck_enrich")

    call = backend.calls[0]
    assert call["model"] == MODEL_TEXT
    assert call["extra_body"] == {"enable_thinking": False}


async def test_run_meta_feature_and_prompt_are_recorded(monkeypatch, tmp_path) -> None:
    _isolate_env(monkeypatch, tmp_path, "deepseek")
    monkeypatch.setenv("LLM_API_KEY_DEEPSEEK", "sk-test")
    sink = MemoryAiRunsSink()
    ai = AIPlatformAdapter(
        backend=_FakeBackend(),
        runs_sink=sink,
        run_meta=AiRunMeta(feature="ppt_v2_regen", prompt_name="regen"),
    )

    await ai.chat([{"role": "user", "content": "hi"}], use_case="ppt_regen")

    record = sink.records[0]
    assert record.feature == "ppt_v2_regen"
    assert record.prompt_name == "regen"
    assert record.model == "deepseek-flash"
