"""Provider 工具调用 id 与 tool 消息透传（设计 §3.11 R1）单元测试。

覆盖点：
1. ``parse_tool_calls`` 保留 ``tool_calls[].id``（当前实现会丢弃）。
2. ``ChatMessage`` 声明 ``tool_call_id`` / ``tool_calls`` 字段，可作为 ``role="tool"``
   消息序列化进请求 payload。
3. ``deepseek.py`` / ``spark.py`` 组装 payload 时映射 assistant ``tool_calls`` 与
   ``role="tool"`` 消息（内部 ``{id,name,arguments:dict}`` → OpenAI 兼容
   ``{id,type:function,function:{name,arguments:<json str>}}``）。
4. ``ModelRouter.chat`` 非流式透传 ``functions`` 与工具消息，并回传带 ``id`` 的
   ``tool_calls``。
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.providers.base import (
    ChatMessage,
    ChatResult,
    build_openai_messages,
    parse_tool_calls,
)
from app.providers.deepseek import DeepSeekProvider
from app.providers.router import ModelRouter
from app.providers.spark import SparkProvider

# OpenAI 兼容响应里的 assistant message（含两个带 id 的 tool_call）
_RAW_ASSISTANT_MESSAGE = {
    "content": None,
    "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "x", "arguments": "{}"}},
        {
            "id": "call_2",
            "type": "function",
            "function": {"name": "y", "arguments": '{"a": 1}'},
        },
    ],
}


# ========== 1. parse_tool_calls 保留 id ==========


def test_parse_tool_calls_keeps_id():
    calls = parse_tool_calls(_RAW_ASSISTANT_MESSAGE)
    assert calls is not None
    assert [c["id"] for c in calls] == ["call_1", "call_2"]
    assert calls[0]["name"] == "x"
    assert calls[0]["arguments"] == {}
    assert calls[1]["arguments"] == {"a": 1}


def test_parse_tool_calls_no_calls_returns_none():
    assert parse_tool_calls({"content": "hello"}) is None


# ========== 2. ChatMessage 支持 tool 字段 ==========


def test_chat_message_declares_tool_fields():
    annotations = ChatMessage.__annotations__
    assert "tool_call_id" in annotations
    assert "tool_calls" in annotations


def test_chat_message_tool_role_serializes_into_payload():
    msg = ChatMessage(role="tool", tool_call_id="call_1", content="{}")
    payload_messages = build_openai_messages([msg, {"role": "user", "content": "hi"}])
    assert payload_messages[0]["role"] == "tool"
    assert payload_messages[0]["tool_call_id"] == "call_1"
    assert payload_messages[0]["content"] == "{}"
    # 普通消息保持原样，且不带出多余的 tool_call_id
    assert payload_messages[1] == {"role": "user", "content": "hi"}
    assert "tool_call_id" not in payload_messages[1]


def test_build_openai_messages_maps_internal_tool_calls():
    """内部形态 {id,name,arguments:dict} 必须映射为 OpenAI 兼容 function 形态。"""
    internal = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "call_1", "name": "x", "arguments": {"a": 1}}],
    }
    out = build_openai_messages([internal])
    tc = out[0]["tool_calls"][0]
    assert tc["id"] == "call_1"
    assert tc["type"] == "function"
    assert tc["function"]["name"] == "x"
    # OpenAI 协议要求 arguments 为 JSON 字符串
    assert isinstance(tc["function"]["arguments"], str)
    assert json.loads(tc["function"]["arguments"]) == {"a": 1}


def test_build_openai_messages_preserves_already_openai_tool_calls():
    already = {
        "id": "call_9",
        "type": "function",
        "function": {"name": "z", "arguments": '{"b": 2}'},
    }
    out = build_openai_messages(
        [{"role": "assistant", "content": None, "tool_calls": [already]}]
    )
    tc = out[0]["tool_calls"][0]
    assert tc["id"] == "call_9"
    assert tc["function"]["arguments"] == '{"b": 2}'


# ========== 3. DeepSeek / Spark payload 映射工具消息 ==========


def _tool_thread_messages() -> list[dict]:
    """一轮工具往返：assistant 声明 tool_call → tool 回灌结果。"""
    return [
        {"role": "user", "content": "帮我看下这道题"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "call_1", "name": "problem.inspect", "arguments": {"x": 1}}],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": '{"ok": true}'},
    ]


async def _capture_deepseek_payload(messages):
    with patch("app.providers.deepseek.settings") as ms:
        ms.deepseek_api_key = "test-key"
        ms.deepseek_model = "deepseek-v4-flash"
        ms.deepseek_thinking = False
        ms.llm_omit_thinking_field = False

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {},
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.providers.deepseek.get_http", return_value=mock_client):
            provider = DeepSeekProvider()
            await provider.chat(messages, request_id="t", scene="student_agent")
            return mock_client.post.call_args.kwargs["json"]


async def _capture_spark_payload(messages):
    with patch("app.providers.spark.settings") as ms:
        ms.spark_api_password = "test-password"
        ms.spark_model = "spark-ultra"
        ms.spark_base_url = ""
        ms.spark_thinking = False
        ms.llm_omit_thinking_field = False

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {},
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.providers.spark.get_http", return_value=mock_client):
            provider = SparkProvider()
            await provider.chat(messages, request_id="t", scene="student_agent")
            return mock_client.post.call_args.kwargs["json"]


@pytest.mark.parametrize(
    "capture", [_capture_deepseek_payload, _capture_spark_payload], ids=["deepseek", "spark"]
)
async def test_provider_payload_threads_tool_messages(capture):
    payload = await capture(_tool_thread_messages())
    msgs = payload["messages"]

    assistant = msgs[1]
    assert assistant["role"] == "assistant"
    tc = assistant["tool_calls"][0]
    assert tc["id"] == "call_1"
    assert tc["type"] == "function"
    assert tc["function"]["name"] == "problem.inspect"
    assert isinstance(tc["function"]["arguments"], str)
    assert json.loads(tc["function"]["arguments"]) == {"x": 1}

    tool_msg = msgs[2]
    assert tool_msg["role"] == "tool"
    assert tool_msg["tool_call_id"] == "call_1"
    assert tool_msg["content"] == '{"ok": true}'


async def test_provider_chat_keeps_tool_call_id_in_result():
    """provider.chat 返回的 tool_calls 必须带 id（供 loop 回灌）。"""
    with patch("app.providers.deepseek.settings") as ms:
        ms.deepseek_api_key = "test-key"
        ms.deepseek_model = "deepseek-v4-flash"
        ms.deepseek_thinking = False
        ms.llm_omit_thinking_field = False

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "choices": [{"message": _RAW_ASSISTANT_MESSAGE}],
            "usage": {},
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.providers.deepseek.get_http", return_value=mock_client):
            provider = DeepSeekProvider()
            result = await provider.chat(
                [{"role": "user", "content": "hi"}],
                functions=[{"name": "x", "parameters": {}}],
                request_id="t",
                scene="student_agent",
            )

    assert result["tool_calls"] is not None
    assert result["tool_calls"][0]["id"] == "call_1"
    assert result["tool_calls"][1]["id"] == "call_2"


# ========== 4. ModelRouter.chat 透传 ==========


async def test_router_chat_threads_messages_and_functions():
    captured: dict = {}

    async def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        captured["functions"] = kwargs.get("functions")
        return ChatResult(
            content="",
            provider="spark",
            model="spark-ultra",
            input_tokens=0,
            output_tokens=0,
            latency_ms=1,
            tool_calls=[{"id": "call_1", "name": "x", "arguments": {}}],
        )

    spark = MagicMock(spec=SparkProvider)
    spark.available = True
    spark.chat = AsyncMock(side_effect=fake_chat)
    deepseek = MagicMock(spec=DeepSeekProvider)

    router = ModelRouter(spark=spark, deepseek=deepseek)
    msgs = _tool_thread_messages()
    functions = [{"name": "x", "parameters": {}}]
    result = await router.chat(
        msgs, functions=functions, request_id="t", scene="student_agent"
    )

    # 消息原样透传（assistant 的 tool_calls 与 role=tool 都在）
    assert captured["messages"] is msgs
    assert captured["functions"] is functions
    assert result["tool_calls"][0]["id"] == "call_1"
