"""DeepSeek 官方 profile 单测（2026-12-01，教师端测试链路接入 deepseek-flash）。

覆盖：
- resolve_route：active_profile='deepseek' 时全部用例（含 vision）解析到 model_deepseek；
- _call_kwargs：默认外发 {"thinking":{"type":"disabled"}}，显式开启时 enabled；
- build_router：注册 openai/ 兼容部署且 api_base 指向官方端点。

全部走 FakeBackend / 纯配置，不触网。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.llm.ai_runs import AiRunRecord, AiRunsSink
from app.llm.config import LlmSettings
from app.llm.gateway import AiRunMeta, LlmGateway


class NullSink(AiRunsSink):
    async def write(self, record: AiRunRecord) -> None:
        return None


class FakeBackend:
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


def _settings(**overrides) -> LlmSettings:
    base = dict(
        _env_file=None,  # 隔离机器 .env
        real_router_enabled=False,
        active_profile="deepseek",
        api_key_deepseek="sk-test",
        base_url_deepseek="https://api.deepseek.com",
        model_deepseek="deepseek-flash",
    )
    base.update(overrides)
    return LlmSettings(**base)


def test_deepseek_profile_resolves_all_use_cases_to_flash() -> None:
    settings = _settings()
    assert settings.deepseek_available
    for use_case in (
        "chat",
        "long_form",
        "deck_full",
        "vision",
        "voice_formula",
        "teacher_prep_intent",
        "teacher_prep_blueprint",
        "teacher_prep_diagnostic",
        "teacher_prep_reply",
        "lesson_plan_regen",
        "ppt_regen",
        "deck_enrich",
    ):
        route = settings.resolve_route(use_case)
        assert route.primary == "deepseek-flash", use_case
        assert route.fallback is None, use_case


def test_deepseek_profile_without_key_falls_back_to_matrix() -> None:
    settings = _settings(api_key_deepseek="")
    assert not settings.deepseek_available
    # 无 key 时不得解析到无部署的 deepseek-flash（fail-closed 到矩阵默认路由）
    route = settings.resolve_route("chat")
    assert route.primary != "deepseek-flash"


async def test_deepseek_thinking_disabled_by_default() -> None:
    backend = FakeBackend()
    gateway = LlmGateway(NullSink(), settings=_settings(), backend=backend)
    await gateway.chat([{"role": "user", "content": "hi"}], use_case="chat")
    call = backend.calls[0]
    assert call["model"] == "deepseek-flash"
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}


async def test_deepseek_thinking_enabled_when_configured() -> None:
    backend = FakeBackend()
    gateway = LlmGateway(NullSink(), settings=_settings(deepseek_thinking=True), backend=backend)
    await gateway.chat([{"role": "user", "content": "hi"}], use_case="teacher_prep_blueprint")
    assert backend.calls[0]["extra_body"] == {"thinking": {"type": "enabled"}}


async def test_deepseek_vision_use_case_uses_multimodal_payload() -> None:
    backend = FakeBackend()
    gateway = LlmGateway(NullSink(), settings=_settings(), backend=backend)
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "看图"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }
    ]
    await gateway.chat(messages, use_case="vision", metadata=AiRunMeta(feature="vision"))
    assert backend.calls[0]["model"] == "deepseek-flash"
    assert backend.calls[0]["messages"] == messages


def test_build_router_registers_deepseek_official_endpoint() -> None:
    from app.llm.gateway import build_router

    router = build_router(_settings())
    entries = [
        d
        for d in router.model_list
        if d.get("model_name") == "deepseek-flash"
    ]
    assert entries, "deepseek-flash 部署必须注册"
    params = entries[0]["litellm_params"]
    assert params["model"] == "openai/deepseek-flash"
    assert params["api_base"] == "https://api.deepseek.com"
    assert params["api_key"] == "sk-test"
