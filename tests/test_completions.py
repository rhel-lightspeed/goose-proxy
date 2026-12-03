"""
DEPRECATED: tests for the temporary Chat Completions translation layer (goose_proxy.completions).

Delete this file together with ``src/goose_proxy/completions.py`` and the ``/v1/chat/completions``
route. See docs/chat-completions-removal.md.

The model, request, response and streaming tests below were restored unchanged (only the imports differ)
from the tests removed in "Replace urllib-based backend client with raw httpx passthrough (#96)":
tests/test_models.py and tests/translators/test_{request,response,streaming}.py.
"""

import json
import typing as t

from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import httpx
import pytest

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from goose_proxy.app import app
from goose_proxy.completions import ChatCompletionMessageToolCall
from goose_proxy.completions import ChatCompletionRequest
from goose_proxy.completions import ChatMessage
from goose_proxy.completions import Function
from goose_proxy.completions import parse_stream_event
from goose_proxy.completions import Response
from goose_proxy.completions import ResponseCompletedEvent
from goose_proxy.completions import ResponseCreatedEvent
from goose_proxy.completions import ResponseFunctionCallArgumentsDeltaEvent
from goose_proxy.completions import ResponseFunctionToolCall
from goose_proxy.completions import ResponseOutputItemAddedEvent
from goose_proxy.completions import ResponseOutputMessage
from goose_proxy.completions import ResponseOutputText
from goose_proxy.completions import ResponseTextDeltaEvent
from goose_proxy.completions import ResponseUsage
from goose_proxy.completions import Tool
from goose_proxy.completions import ToolFunction
from goose_proxy.completions import translate_chat_request
from goose_proxy.completions import translate_chat_response
from goose_proxy.completions import translate_request
from goose_proxy.completions import translate_response
from goose_proxy.completions import translate_stream
from goose_proxy.completions import translate_stream_bytes
from goose_proxy.exceptions import CertificateInitializationError


# =============================================================================
# Restored: models (was tests/test_models.py)
# =============================================================================


class TestResponseDropUnknownOutputTypes:
    def test_keeps_known_types(self):
        resp = Response(
            id="r1",
            created_at=0,
            model="m",
            object="response",
            output=[
                {
                    "type": "message",
                    "id": "msg_1",
                    "content": [],
                    "role": "assistant",
                    "status": "completed",
                },
            ],
            status="completed",
        )
        assert len(resp.output) == 1

    def test_drops_unknown_types(self):
        resp = Response(
            id="r1",
            created_at=0,
            model="m",
            object="response",
            output=[
                {
                    "type": "mcp_list_tools",
                    "id": "mcp_1",
                },
                {
                    "type": "message",
                    "id": "msg_1",
                    "content": [],
                    "role": "assistant",
                    "status": "completed",
                },
            ],
            status="completed",
        )
        assert len(resp.output) == 1
        assert resp.output[0].type == "message"

    def test_all_unknown_types_results_in_empty(self):
        resp = Response(
            id="r1",
            created_at=0,
            model="m",
            object="response",
            output=[
                {"type": "mcp_list_tools", "id": "x"},
                {"type": "some_other", "id": "y"},
            ],
            status="completed",
        )
        assert resp.output == []

    def test_empty_output(self):
        resp = Response(
            id="r1",
            created_at=0,
            model="m",
            object="response",
            output=[],
            status="completed",
        )
        assert resp.output == []

    def test_keeps_function_call_type(self):
        resp = Response(
            id="r1",
            created_at=0,
            model="m",
            object="response",
            output=[
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "fn",
                    "arguments": "{}",
                    "status": "completed",
                },
            ],
            status="completed",
        )
        assert len(resp.output) == 1
        assert resp.output[0].type == "function_call"


class TestParseStreamEvent:
    def test_response_created(self):
        data = {
            "type": "response.created",
            "response": {
                "id": "r1",
                "created_at": 0,
                "model": "m",
                "object": "response",
                "output": [],
                "status": "in_progress",
            },
            "sequence_number": 0,
        }
        event = parse_stream_event(data)
        assert event is not None
        assert event.type == "response.created"

    def test_text_delta(self):
        data = {
            "type": "response.output_text.delta",
            "delta": "Hello",
            "content_index": 0,
            "item_id": "msg_1",
            "output_index": 0,
            "sequence_number": 1,
        }
        event = parse_stream_event(data)
        assert event is not None
        assert event.delta == "Hello"

    def test_function_call_arguments_delta(self):
        data = {
            "type": "response.function_call_arguments.delta",
            "delta": '{"key":',
            "item_id": "fc_1",
            "output_index": 0,
            "sequence_number": 2,
        }
        event = parse_stream_event(data)
        assert event is not None
        assert event.delta == '{"key":'

    def test_output_item_added_message(self):
        data = {
            "type": "response.output_item.added",
            "item": {
                "type": "message",
                "id": "msg_1",
                "content": [],
                "role": "assistant",
                "status": "in_progress",
            },
            "output_index": 0,
            "sequence_number": 1,
        }
        event = parse_stream_event(data)
        assert event is not None
        assert event.type == "response.output_item.added"

    def test_output_item_added_function_call(self):
        data = {
            "type": "response.output_item.added",
            "item": {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "fn",
                "arguments": "",
                "status": "in_progress",
            },
            "output_index": 0,
            "sequence_number": 1,
        }
        event = parse_stream_event(data)
        assert event is not None

    def test_output_item_added_unknown_type_returns_none(self):
        data = {
            "type": "response.output_item.added",
            "item": {"type": "mcp_list_tools", "id": "x"},
            "output_index": 0,
            "sequence_number": 1,
        }
        event = parse_stream_event(data)
        assert event is None

    def test_unknown_event_type_returns_none(self):
        data = {"type": "response.something_unknown", "foo": "bar"}
        event = parse_stream_event(data)
        assert event is None

    def test_missing_type_returns_none(self):
        data = {"foo": "bar"}
        event = parse_stream_event(data)
        assert event is None

    def test_response_completed(self):
        data = {
            "type": "response.completed",
            "response": {
                "id": "r1",
                "created_at": 0,
                "model": "m",
                "object": "response",
                "output": [],
                "status": "completed",
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                },
            },
            "sequence_number": 10,
        }
        event = parse_stream_event(data)
        assert event is not None
        assert event.type == "response.completed"
        assert event.response.usage.total_tokens == 15


# =============================================================================
# Restored: Chat Completions -> Responses API request translation
# (was tests/translators/test_request.py)
# =============================================================================


@pytest.fixture
def simple_chat_request():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[ChatMessage(role="user", content="Hello, world!")],
    )


@pytest.fixture
def chat_request_with_system():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[
            ChatMessage(role="system", content="You are a helpful assistant."),
            ChatMessage(role="user", content="What is Python?"),
        ],
    )


@pytest.fixture
def chat_request_with_tools():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[ChatMessage(role="user", content="What is the weather?")],
        tools=[
            Tool(
                function=ToolFunction(
                    name="get_weather",
                    description="Get the current weather",
                    parameters={
                        "type": "object",
                        "properties": {
                            "location": {"type": "string"},
                        },
                        "required": ["location"],
                    },
                )
            )
        ],
        tool_choice="auto",
    )


@pytest.fixture
def chat_request_with_tool_results():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[
            ChatMessage(role="user", content="What is the weather in London?"),
            ChatMessage(
                role="assistant",
                content=None,
                tool_calls=[
                    ChatCompletionMessageToolCall(
                        id="call_abc123",
                        type="function",
                        function=Function(
                            name="get_weather",
                            arguments='{"location": "London"}',
                        ),
                    )
                ],
            ),
            ChatMessage(
                role="tool",
                tool_call_id="call_abc123",
                content='{"temperature": 15, "condition": "cloudy"}',
            ),
        ],
        tools=[
            Tool(
                function=ToolFunction(
                    name="get_weather",
                    description="Get the current weather",
                    parameters={
                        "type": "object",
                        "properties": {"location": {"type": "string"}},
                        "required": ["location"],
                    },
                )
            )
        ],
    )


@pytest.fixture
def full_conversation_request():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[
            ChatMessage(role="system", content="You are a helpful assistant."),
            ChatMessage(role="user", content="What is the weather in London?"),
            ChatMessage(
                role="assistant",
                content=None,
                tool_calls=[
                    ChatCompletionMessageToolCall(
                        id="call_abc123",
                        type="function",
                        function=Function(
                            name="get_weather",
                            arguments='{"location": "London"}',
                        ),
                    )
                ],
            ),
            ChatMessage(
                role="tool",
                tool_call_id="call_abc123",
                content='{"temperature": 15, "condition": "cloudy"}',
            ),
            ChatMessage(
                role="assistant",
                content="The weather in London is 15C and cloudy.",
            ),
            ChatMessage(role="user", content="And in Paris?"),
        ],
        tools=[
            Tool(
                function=ToolFunction(
                    name="get_weather",
                    description="Get the current weather",
                    parameters={
                        "type": "object",
                        "properties": {"location": {"type": "string"}},
                        "required": ["location"],
                    },
                )
            )
        ],
    )


@pytest.fixture
def streaming_chat_request():
    return ChatCompletionRequest(
        model="rhel-lightspeed/goose",
        messages=[ChatMessage(role="user", content="Hello!")],
        stream=True,
        stream_options={"include_usage": True},
    )


# --- Message translation ---


class TestUserMessages:
    def test_simple_user_message(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert result["input"] == [
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Hello, world!"}],
            }
        ]

    def test_user_message_empty_content(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="")],
        )
        result = translate_request(req)
        assert result["input"][0]["content"][0]["text"] == ""

    def test_user_message_array_content_text_only(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(
                    role="user",
                    content=[{"type": "text", "text": "What is this?"}],
                )
            ],
        )
        result = translate_request(req)
        assert result["input"][0]["content"] == [{"type": "input_text", "text": "What is this?"}]

    def test_user_message_array_content_with_image(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(
                    role="user",
                    content=[
                        {"type": "text", "text": "Describe this image"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,abc123"},
                        },
                    ],
                )
            ],
        )
        result = translate_request(req)
        content = result["input"][0]["content"]
        assert len(content) == 2
        assert content[0] == {"type": "input_text", "text": "Describe this image"}
        assert content[1] == {
            "type": "input_image",
            "image_url": "data:image/png;base64,abc123",
        }

    def test_user_message_array_content_none(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content=None)],
        )
        result = translate_request(req)
        assert result["input"][0]["content"] == [{"type": "input_text", "text": ""}]


class TestSystemMessages:
    def test_system_message_dropped(self, chat_request_with_system):
        result = translate_request(chat_request_with_system)
        assert "instructions" not in result
        assert all(item.get("role") != "system" for item in result["input"])

    def test_multiple_system_messages_dropped(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="system", content="Be helpful."),
                ChatMessage(role="system", content="Be concise."),
                ChatMessage(role="user", content="Hi"),
            ],
        )
        result = translate_request(req)
        assert "instructions" not in result
        assert len(result["input"]) == 1

    def test_system_messages_interleaved_dropped(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="system", content="First."),
                ChatMessage(role="user", content="Hi"),
                ChatMessage(role="system", content="Second."),
                ChatMessage(role="user", content="Hello"),
            ],
        )
        result = translate_request(req)
        assert "instructions" not in result
        assert len(result["input"]) == 2

    def test_no_system_messages(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert "instructions" not in result


class TestAssistantMessages:
    def test_assistant_text_message(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(role="assistant", content="Hello there!"),
            ],
        )
        result = translate_request(req)
        assert result["input"][1] == {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Hello there!"}],
        }

    def test_assistant_message_no_content(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(role="assistant", content=None),
            ],
        )
        result = translate_request(req)
        # No content, no tool calls -> no items added for this assistant message
        assert len(result["input"]) == 1

    def test_assistant_with_single_tool_call(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ChatCompletionMessageToolCall(
                            id="call_1",
                            type="function",
                            function=Function(name="fn", arguments='{"a": 1}'),
                        )
                    ],
                ),
            ],
        )
        result = translate_request(req)
        assert result["input"][1] == {
            "type": "function_call",
            "call_id": "call_1",
            "name": "fn",
            "arguments": '{"a": 1}',
        }

    def test_assistant_with_multiple_tool_calls(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(
                    role="assistant",
                    content=None,
                    tool_calls=[
                        ChatCompletionMessageToolCall(
                            id="call_1",
                            type="function",
                            function=Function(name="fn1", arguments="{}"),
                        ),
                        ChatCompletionMessageToolCall(
                            id="call_2",
                            type="function",
                            function=Function(name="fn2", arguments="{}"),
                        ),
                    ],
                ),
            ],
        )
        result = translate_request(req)
        fc_items = [i for i in result["input"] if i.get("type") == "function_call"]
        assert len(fc_items) == 2
        assert fc_items[0]["call_id"] == "call_1"
        assert fc_items[1]["call_id"] == "call_2"

    def test_assistant_with_content_and_tool_calls(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(
                    role="assistant",
                    content="Let me check.",
                    tool_calls=[
                        ChatCompletionMessageToolCall(
                            id="call_1",
                            type="function",
                            function=Function(name="fn", arguments="{}"),
                        )
                    ],
                ),
            ],
        )
        result = translate_request(req)
        # Should have: user message, assistant message, function_call
        assert len(result["input"]) == 3
        assert result["input"][1]["role"] == "assistant"
        assert result["input"][1]["content"][0]["text"] == "Let me check."
        assert result["input"][2]["type"] == "function_call"


class TestToolMessages:
    def test_tool_message_to_function_call_output(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(
                    role="tool",
                    tool_call_id="call_1",
                    content='{"result": 42}',
                ),
            ],
        )
        result = translate_request(req)
        assert result["input"][1] == {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": '{"result": 42}',
        }

    def test_tool_message_content_preserved(self):
        content = "Some tool output with special chars: <>&"
        req = ChatCompletionRequest(
            model="m",
            messages=[
                ChatMessage(role="user", content="Hi"),
                ChatMessage(role="tool", tool_call_id="c1", content=content),
            ],
        )
        result = translate_request(req)
        assert result["input"][1]["output"] == content


class TestConversationOrder:
    def test_multi_turn_conversation_order(self, full_conversation_request):
        result = translate_request(full_conversation_request)
        input_items = result["input"]
        # user, function_call, function_call_output, assistant, user
        assert input_items[0]["role"] == "user"
        assert input_items[1]["type"] == "function_call"
        assert input_items[2]["type"] == "function_call_output"
        assert input_items[3]["role"] == "assistant"
        assert input_items[4]["role"] == "user"

    def test_multi_turn_with_tool_round_trip(self, chat_request_with_tool_results):
        result = translate_request(chat_request_with_tool_results)
        input_items = result["input"]
        assert input_items[0]["role"] == "user"
        assert input_items[1]["type"] == "function_call"
        assert input_items[1]["call_id"] == "call_abc123"
        assert input_items[2]["type"] == "function_call_output"
        assert input_items[2]["call_id"] == "call_abc123"


# --- Tool translation ---


class TestToolTranslation:
    def test_tools_flattened(self, chat_request_with_tools):
        result = translate_request(chat_request_with_tools)
        tool = result["tools"][0]
        assert tool["type"] == "function"
        assert tool["name"] == "get_weather"
        assert "function" not in tool

    def test_tool_with_description(self, chat_request_with_tools):
        result = translate_request(chat_request_with_tools)
        assert result["tools"][0]["description"] == "Get the current weather"

    def test_tool_with_parameters(self, chat_request_with_tools):
        result = translate_request(chat_request_with_tools)
        params = result["tools"][0]["parameters"]
        assert params["type"] == "object"
        assert "location" in params["properties"]

    def test_tool_without_optional_fields(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tools=[Tool(function=ToolFunction(name="bare_fn"))],
        )
        result = translate_request(req)
        tool = result["tools"][0]
        assert tool["name"] == "bare_fn"
        assert "description" not in tool
        assert "parameters" not in tool

    def test_multiple_tools(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tools=[
                Tool(function=ToolFunction(name="fn1", description="First")),
                Tool(function=ToolFunction(name="fn2", description="Second")),
            ],
        )
        result = translate_request(req)
        assert len(result["tools"]) == 2
        assert result["tools"][0]["name"] == "fn1"
        assert result["tools"][1]["name"] == "fn2"

    def test_no_tools(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert "tools" not in result


# --- Tool choice translation ---


class TestToolChoiceTranslation:
    def test_tool_choice_auto(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tool_choice="auto",
        )
        result = translate_request(req)
        assert result["tool_choice"] == "auto"

    def test_tool_choice_required(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tool_choice="required",
        )
        result = translate_request(req)
        assert result["tool_choice"] == "required"

    def test_tool_choice_none(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tool_choice="none",
        )
        result = translate_request(req)
        assert result["tool_choice"] == "none"

    def test_tool_choice_specific_function(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            tool_choice={"type": "function", "function": {"name": "my_fn"}},
        )
        result = translate_request(req)
        assert result["tool_choice"] == {"type": "function", "name": "my_fn"}

    def test_tool_choice_not_set(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert "tool_choice" not in result


# --- Field mapping ---


class TestFieldMapping:
    def test_model_not_sent(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert not result["model"]

    def test_max_tokens_to_max_output_tokens(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            max_tokens=1024,
        )
        result = translate_request(req)
        assert result["max_output_tokens"] == 1024
        assert "max_tokens" not in result

    def test_max_tokens_none(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert "max_output_tokens" not in result

    def test_temperature_passed(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            temperature=0.5,
        )
        result = translate_request(req)
        assert result["temperature"] == 0.5

    def test_temperature_zero(self):
        req = ChatCompletionRequest(
            model="m",
            messages=[ChatMessage(role="user", content="Hi")],
            temperature=0.0,
        )
        result = translate_request(req)
        assert result["temperature"] == 0.0

    def test_temperature_none(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert "temperature" not in result

    def test_stream_passed(self, streaming_chat_request):
        result = translate_request(streaming_chat_request)
        assert result["stream"] is True

    def test_store_always_false(self, simple_chat_request):
        result = translate_request(simple_chat_request)
        assert result["store"] is False

    def test_stream_options_ignored(self, streaming_chat_request):
        result = translate_request(streaming_chat_request)
        assert "stream_options" not in result


# =============================================================================
# Restored: Responses API -> Chat Completions response translation
# (was tests/translators/test_response.py)
# =============================================================================


def _make_usage(input_tokens=10, output_tokens=5, total_tokens=15):
    return ResponseUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
    )


def _make_response(output=None, usage=None, status="completed", response_id="resp_1"):
    return Response(
        id=response_id,
        created_at=1700000000,
        model="rhel-lightspeed/vertex",
        object="response",
        output=output or [],
        status=status,
        usage=usage,
    )


def _make_message_output(text="Hello!", msg_id="msg_1", status="completed"):
    return ResponseOutputMessage(
        id=msg_id,
        content=[ResponseOutputText(annotations=[], text=text, type="output_text")],
        role="assistant",
        status=status,
        type="message",
    )


def _make_function_call_output(
    name="get_weather",
    arguments='{"location": "London"}',
    call_id="call_1",
    fc_id="fc_1",
    status="completed",
):
    return ResponseFunctionToolCall(
        arguments=arguments,
        call_id=call_id,
        name=name,
        type="function_call",
        id=fc_id,
        status=status,
    )


@pytest.fixture
def text_response():
    return _make_response(
        output=[_make_message_output("Hello!")],
        usage=_make_usage(),
    )


@pytest.fixture
def tool_call_response():
    return _make_response(
        output=[
            _make_function_call_output(
                name="get_weather",
                arguments='{"location": "London"}',
                call_id="call_abc",
            )
        ],
        usage=_make_usage(),
    )


@pytest.fixture
def mixed_response():
    return _make_response(
        output=[
            _make_message_output("Let me check the weather."),
            _make_function_call_output(
                name="get_weather",
                arguments='{"location": "London"}',
                call_id="call_abc",
            ),
        ],
        usage=_make_usage(),
    )


@pytest.fixture
def multi_tool_call_response():
    return _make_response(
        output=[
            _make_function_call_output(
                name="get_weather",
                arguments='{"location": "London"}',
                call_id="call_1",
                fc_id="fc_1",
            ),
            _make_function_call_output(
                name="get_weather",
                arguments='{"location": "Paris"}',
                call_id="call_2",
                fc_id="fc_2",
            ),
        ],
        usage=_make_usage(),
    )


@pytest.fixture
def no_usage_response():
    return _make_response(
        output=[_make_message_output("Hello!")],
        usage=None,
    )


@pytest.fixture
def empty_output_response():
    return _make_response(output=[], usage=_make_usage())


@pytest.fixture
def incomplete_response():
    return _make_response(
        output=[_make_message_output("Partial answer...")],
        usage=_make_usage(),
        status="incomplete",
    )


# --- Content extraction ---


class TestContentExtraction:
    def test_simple_text_response(self, text_response):
        result = translate_response(text_response, "m")
        assert result.choices[0].message.content == "Hello!"

    def test_multiple_output_text_parts(self):
        msg = ResponseOutputMessage(
            id="msg_1",
            content=[
                ResponseOutputText(annotations=[], text="Hello ", type="output_text"),
                ResponseOutputText(annotations=[], text="world!", type="output_text"),
            ],
            role="assistant",
            status="completed",
            type="message",
        )
        resp = _make_response(output=[msg], usage=_make_usage())
        result = translate_response(resp, "m")
        assert result.choices[0].message.content == "Hello world!"

    def test_empty_content(self):
        msg = ResponseOutputMessage(
            id="msg_1",
            content=[],
            role="assistant",
            status="completed",
            type="message",
        )
        resp = _make_response(output=[msg], usage=_make_usage())
        result = translate_response(resp, "m")
        assert result.choices[0].message.content is None

    def test_response_with_no_output(self, empty_output_response):
        result = translate_response(empty_output_response, "m")
        assert result.choices[0].message.content is None


# --- Tool call mapping ---


class TestToolCallMapping:
    def test_single_tool_call(self, tool_call_response):
        result = translate_response(tool_call_response, "m")
        tc = result.choices[0].message.tool_calls
        assert tc is not None
        assert len(tc) == 1
        assert tc[0].id == "call_abc"
        assert tc[0].function.name == "get_weather"
        assert tc[0].function.arguments == '{"location": "London"}'
        assert tc[0].type == "function"

    def test_multiple_tool_calls(self, multi_tool_call_response):
        result = translate_response(multi_tool_call_response, "m")
        tc = result.choices[0].message.tool_calls
        assert tc is not None
        assert len(tc) == 2
        assert tc[0].id == "call_1"
        assert tc[1].id == "call_2"

    def test_tool_call_arguments_preserved(self):
        args = '{"complex": {"nested": [1, 2, 3]}, "key": "value"}'
        fc = _make_function_call_output(arguments=args, call_id="c1")
        resp = _make_response(output=[fc], usage=_make_usage())
        result = translate_response(resp, "m")
        assert result.choices[0].message.tool_calls[0].function.arguments == args


# --- Mixed output ---


class TestMixedOutput:
    def test_text_and_tool_calls(self, mixed_response):
        result = translate_response(mixed_response, "m")
        msg = result.choices[0].message
        assert msg.content == "Let me check the weather."
        assert msg.tool_calls is not None
        assert len(msg.tool_calls) == 1

    def test_tool_calls_only_no_text(self, tool_call_response):
        result = translate_response(tool_call_response, "m")
        msg = result.choices[0].message
        assert msg.content is None
        assert msg.tool_calls is not None


# --- Finish reason ---


class TestFinishReason:
    def test_finish_reason_stop(self, text_response):
        result = translate_response(text_response, "m")
        assert result.choices[0].finish_reason == "stop"

    def test_finish_reason_tool_calls(self, tool_call_response):
        result = translate_response(tool_call_response, "m")
        assert result.choices[0].finish_reason == "tool_calls"

    def test_finish_reason_length(self, incomplete_response):
        result = translate_response(incomplete_response, "m")
        assert result.choices[0].finish_reason == "length"


# --- Usage mapping ---


class TestUsageMapping:
    def test_usage_tokens_mapped(self, text_response):
        result = translate_response(text_response, "m")
        assert result.usage is not None
        assert result.usage.prompt_tokens == 10
        assert result.usage.completion_tokens == 5

    def test_usage_total_tokens(self, text_response):
        result = translate_response(text_response, "m")
        assert result.usage.total_tokens == 15

    def test_usage_none(self, no_usage_response):
        result = translate_response(no_usage_response, "m")
        assert result.usage is None


# --- Response metadata ---


class TestResponseMetadata:
    def test_id_from_response(self, text_response):
        result = translate_response(text_response, "m")
        assert result.id == "resp_1"

    def test_created_from_response(self, text_response):
        result = translate_response(text_response, "m")
        assert result.created == 1700000000

    def test_model_uses_original(self, text_response):
        result = translate_response(text_response, "original-model")
        assert result.model == "original-model"

    def test_object_is_chat_completion(self, text_response):
        result = translate_response(text_response, "m")
        assert result.object == "chat.completion"

    def test_single_choice_index_zero(self, text_response):
        result = translate_response(text_response, "m")
        assert len(result.choices) == 1
        assert result.choices[0].index == 0


# =============================================================================
# Restored: stream translation (was tests/translators/test_streaming.py)
# =============================================================================


@pytest.fixture
def base_response():
    def _base_response(response_id="resp_1", status="in_progress", output=None, usage=None):
        return Response(
            id=response_id,
            created_at=1700000000,
            model="rhel-lightspeed/vertex",
            object="response",
            output=output or [],
            status=status,
            usage=usage,
        )

    return _base_response


@pytest.fixture
def response_usage():
    return ResponseUsage(
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
    )


@pytest.fixture
def parse_sse_line():
    def _parse_sse_line(line: str) -> t.Any:
        assert line.startswith("data: ")
        payload = line.removeprefix("data: ").strip()
        if payload == "[DONE]":
            return "[DONE]"

        return json.loads(payload)

    return _parse_sse_line


@pytest.fixture
def collect_chunks():
    def _collect_chunks(events, model="rhel-lightspeed/vertex"):
        return list(translate_stream(iter(events), model))

    return _collect_chunks


# --- Text streaming ---


class TestTextStreaming:
    def test_initial_role_chunk(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[0])

        assert data["choices"][0]["delta"] == {"role": "assistant"}

    def test_text_delta_chunks(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Hello",
                item_id="msg_1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[1])

        assert data["choices"][0]["delta"] == {"content": "Hello"}

    def test_multiple_text_deltas(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Hel",
                item_id="m1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="lo!",
                item_id="m1",
                output_index=0,
                sequence_number=2,
                type="response.output_text.delta",
            ),
        ]

        chunks = collect_chunks(events)

        assert parse_sse_line(chunks[1])["choices"][0]["delta"]["content"] == "Hel"
        assert parse_sse_line(chunks[2])["choices"][0]["delta"]["content"] == "lo!"

    def test_empty_text_delta(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="",
                item_id="m1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[1])

        assert data["choices"][0]["delta"]["content"] == ""


# --- Tool call streaming ---


class TestToolCallStreaming:
    def test_function_call_added(self, base_response, collect_chunks, parse_sse_line):
        fc = ResponseFunctionToolCall(
            arguments="",
            call_id="call_1",
            name="get_weather",
            type="function_call",
            id="fc_1",
            status="in_progress",
        )
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseOutputItemAddedEvent(
                item=fc,
                output_index=0,
                sequence_number=1,
                type="response.output_item.added",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[1])
        tc = data["choices"][0]["delta"]["tool_calls"][0]

        assert tc["id"] == "call_1"
        assert tc["type"] == "function"
        assert tc["function"]["name"] == "get_weather"
        assert tc["function"]["arguments"] == ""
        assert tc["index"] == 0

    def test_function_call_arguments_delta(self, base_response, collect_chunks, parse_sse_line):
        fc = ResponseFunctionToolCall(
            arguments="",
            call_id="call_1",
            name="fn",
            type="function_call",
            id="fc_1",
            status="in_progress",
        )
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseOutputItemAddedEvent(
                item=fc,
                output_index=0,
                sequence_number=1,
                type="response.output_item.added",
            ),
            ResponseFunctionCallArgumentsDeltaEvent(
                delta='{"loc',
                item_id="fc_1",
                output_index=0,
                sequence_number=2,
                type="response.function_call_arguments.delta",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[2])
        tc = data["choices"][0]["delta"]["tool_calls"][0]

        assert tc["function"]["arguments"] == '{"loc'
        assert tc["index"] == 0

    def test_multiple_function_calls_indexed(self, base_response, collect_chunks, parse_sse_line):
        fc1 = ResponseFunctionToolCall(
            arguments="",
            call_id="call_1",
            name="fn1",
            type="function_call",
            id="fc_1",
            status="in_progress",
        )
        fc2 = ResponseFunctionToolCall(
            arguments="",
            call_id="call_2",
            name="fn2",
            type="function_call",
            id="fc_2",
            status="in_progress",
        )
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseOutputItemAddedEvent(
                item=fc1,
                output_index=0,
                sequence_number=1,
                type="response.output_item.added",
            ),
            ResponseOutputItemAddedEvent(
                item=fc2,
                output_index=1,
                sequence_number=2,
                type="response.output_item.added",
            ),
        ]

        chunks = collect_chunks(events)
        tc1 = parse_sse_line(chunks[1])["choices"][0]["delta"]["tool_calls"][0]
        tc2 = parse_sse_line(chunks[2])["choices"][0]["delta"]["tool_calls"][0]

        assert tc1["index"] == 0
        assert tc2["index"] == 1

    def test_function_call_then_text(self, base_response, collect_chunks, parse_sse_line):
        fc = ResponseFunctionToolCall(
            arguments="",
            call_id="call_1",
            name="fn",
            type="function_call",
            id="fc_1",
            status="in_progress",
        )
        msg = ResponseOutputMessage(
            id="msg_1",
            content=[],
            role="assistant",
            status="in_progress",
            type="message",
        )
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseOutputItemAddedEvent(
                item=fc,
                output_index=0,
                sequence_number=1,
                type="response.output_item.added",
            ),
            ResponseOutputItemAddedEvent(
                item=msg,
                output_index=1,
                sequence_number=2,
                type="response.output_item.added",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Hi",
                item_id="msg_1",
                output_index=1,
                sequence_number=3,
                type="response.output_text.delta",
            ),
        ]

        chunks = collect_chunks(events)
        tc_data = parse_sse_line(chunks[1])
        text_data = parse_sse_line(chunks[2])

        # role, tool_call, text, [DONE]
        # (message added event doesn't emit a new chunk when role already sent)
        assert "tool_calls" in tc_data["choices"][0]["delta"]
        assert text_data["choices"][0]["delta"]["content"] == "Hi"


# --- Stream lifecycle ---


class TestStreamLifecycle:
    def test_stream_starts_with_role(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[0])

        assert data["choices"][0]["delta"]["role"] == "assistant"

    def test_stream_ends_with_done(self, base_response, response_usage, collect_chunks):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=1,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)

        assert chunks[-1] == "data: [DONE]\n\n"

    def test_finish_reason_stop_in_final(self, base_response, response_usage, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Hi",
                item_id="m1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=2,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[-2])

        assert data["choices"][0]["finish_reason"] == "stop"

    def test_finish_reason_tool_calls_in_final(self, base_response, response_usage, collect_chunks, parse_sse_line):
        fc = ResponseFunctionToolCall(
            arguments="",
            call_id="call_1",
            name="fn",
            type="function_call",
            id="fc_1",
            status="in_progress",
        )
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseOutputItemAddedEvent(
                item=fc,
                output_index=0,
                sequence_number=1,
                type="response.output_item.added",
            ),
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=2,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[-2])

        assert data["choices"][0]["finish_reason"] == "tool_calls"

    def test_finish_reason_length_when_incomplete(self, base_response, response_usage, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Partial",
                item_id="m1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
            ResponseCompletedEvent(
                response=base_response(status="incomplete", usage=response_usage),
                sequence_number=2,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[-2])

        assert data["choices"][0]["finish_reason"] == "length"

    def test_usage_in_completed_event(self, base_response, response_usage, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=1,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[-2])

        assert data["usage"]["prompt_tokens"] == 10
        assert data["usage"]["completion_tokens"] == 5
        assert data["usage"]["total_tokens"] == 15


# --- SSE format ---


class TestSSEFormat:
    def test_chunk_format(self, base_response, collect_chunks):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
        ]

        chunks = collect_chunks(events)

        for chunk in chunks:
            assert chunk.startswith("data: ")
            assert chunk.endswith("\n\n")

    def test_chunk_json_valid(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            ResponseTextDeltaEvent(
                content_index=0,
                delta="Hi",
                item_id="m1",
                output_index=0,
                sequence_number=1,
                type="response.output_text.delta",
            ),
        ]

        chunks = collect_chunks(events)

        for chunk in chunks:
            parsed = parse_sse_line(chunk)
            if parsed == "[DONE]":
                continue
            assert isinstance(parsed, dict)

    def test_chunk_object_type(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
        ]

        chunks = collect_chunks(events)
        data = parse_sse_line(chunks[0])

        assert data["object"] == "chat.completion.chunk"

    def test_chunk_model_preserved(self, base_response, collect_chunks, parse_sse_line):
        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
        ]

        chunks = collect_chunks(events, model="my-model")
        data = parse_sse_line(chunks[0])

        assert data["model"] == "my-model"


# --- Edge cases ---


class TestEdgeCases:
    def test_unknown_event_ignored(self, base_response, response_usage, collect_chunks):
        class UnknownEvent:
            type = "response.unknown_event"

        events = [
            ResponseCreatedEvent(
                response=base_response(),
                sequence_number=0,
                type="response.created",
            ),
            UnknownEvent(),
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=2,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)

        # Should still get: role chunk, completed chunk, [DONE]
        assert len(chunks) == 3

        """Stream with only completed event produces minimal output."""

    def test_empty_stream(self, base_response, response_usage, collect_chunks):
        events = [
            ResponseCompletedEvent(
                response=base_response(status="completed", usage=response_usage),
                sequence_number=0,
                type="response.completed",
            ),
        ]

        chunks = collect_chunks(events)

        # completed chunk + [DONE]
        assert len(chunks) == 2
        assert chunks[-1] == "data: [DONE]\n\n"


# =============================================================================
# New: translate_chat_request and the /v1/chat/completions route
# =============================================================================


def _make_request(body):
    """Build a Starlette request carrying ``body`` as its JSON payload."""
    payload = json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/chat/completions",
        "headers": [],
        "query_string": b"",
    }
    return Request(scope, receive)


class TestTranslateChatRequest:
    async def test_responses_body_is_returned_untouched(self):
        """A body without ``messages`` is already a Responses body, so the same request comes back."""
        request = _make_request({"input": "Hello"})

        assert await translate_chat_request(request) is request

    async def test_chat_body_is_translated_to_responses_body(self):
        """A Chat Completions body comes back as a request carrying the translated Responses body."""
        messages = [{"role": "user", "content": "Hello"}]
        request = _make_request({"model": "RHEL-command-line-assistant", "messages": messages})

        translated = await translate_chat_request(request)
        body = await translated.json()

        expected = translate_request(
            ChatCompletionRequest(model="RHEL-command-line-assistant", messages=[ChatMessage(**messages[0])])
        )
        assert translated is not request
        assert body == expected
        assert "messages" not in body

    async def test_invalid_chat_body_raises_validation_error(self):
        """A Chat Completions body that fails validation (here: no model) raises RequestValidationError."""
        request = _make_request({"messages": [{"role": "user", "content": "Hello"}]})

        with pytest.raises(RequestValidationError):
            await translate_chat_request(request)


@pytest.fixture
def mock_client():
    """Patch v1._build_client to return a mock httpx.AsyncClient."""
    mock = MagicMock()
    mock.__aenter__ = AsyncMock(return_value=mock)
    mock.__aexit__ = AsyncMock(return_value=None)
    mock.aclose = AsyncMock(return_value=None)
    with patch("goose_proxy.v1._build_client", return_value=mock):
        yield mock


RESPONSES_JSON = json.dumps(
    {
        "id": "resp_1",
        "created_at": 1700000000,
        "model": "openai/gpt-4o-mini",
        "object": "response",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Hello!"}],
            }
        ],
        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    }
).encode()


def _sse(event_type: str, payload: dict) -> bytes:
    body = {"type": event_type, "sequence_number": 0, **payload}
    if event_type == "response.output_text.delta":
        body.update({"content_index": 0, "item_id": "msg_1", "output_index": 0})

    return f"event: {event_type}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n".encode()


_RESPONSE_STUB = {"id": "resp_1", "created_at": 1700000000, "model": "openai/gpt-4o-mini", "object": "response"}
RESPONSES_SSE = (
    _sse("response.created", {"response": {**_RESPONSE_STUB, "output": [], "status": "in_progress"}})
    + _sse("response.in_progress", {"response": {**_RESPONSE_STUB, "output": [], "status": "in_progress"}})
    + _sse("response.output_text.delta", {"delta": "Hel"})
    + _sse("response.output_text.delta", {"delta": "lo"})
    + _sse(
        "response.completed",
        {
            "response": {
                **_RESPONSE_STUB,
                "output": [],
                "status": "completed",
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            }
        },
    )
)


async def _aiter(chunks):
    for chunk in chunks:
        yield chunk


async def _collect(stream) -> bytes:
    return b"".join([chunk async for chunk in stream])


def _chat_chunks(raw: bytes) -> list:
    """Decode Chat Completions SSE bytes into a list of chunk dicts, keeping '[DONE]' as a string."""
    out = []
    for frame in raw.decode().split("\n\n"):
        if not frame.strip():
            continue

        assert frame.startswith("data: "), frame
        payload = frame.removeprefix("data: ")
        out.append("[DONE]" if payload == "[DONE]" else json.loads(payload))

    return out


class TestTranslateStreamBytes:
    async def test_translates_backend_sse_to_chat_chunks(self):
        raw = await _collect(translate_stream_bytes(_aiter([RESPONSES_SSE]), "RHEL-command-line-assistant"))

        chunks = _chat_chunks(raw)
        assert chunks[-1] == "[DONE]"
        assert all(c["object"] == "chat.completion.chunk" for c in chunks[:-1])
        assert all(c["model"] == "RHEL-command-line-assistant" for c in chunks[:-1])
        assert chunks[0]["choices"][0]["delta"] == {"role": "assistant"}
        assert [c["choices"][0]["delta"].get("content") for c in chunks[1:3]] == ["Hel", "lo"]
        assert chunks[-2]["choices"][0]["finish_reason"] == "stop"
        assert chunks[-2]["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    async def test_frames_split_across_chunk_boundaries(self):
        pieces = [RESPONSES_SSE[i : i + 7] for i in range(0, len(RESPONSES_SSE), 7)]

        split = await _collect(translate_stream_bytes(_aiter(pieces), "m"))
        whole = await _collect(translate_stream_bytes(_aiter([RESPONSES_SSE]), "m"))

        assert _chat_chunks(split)[1:3] == _chat_chunks(whole)[1:3]
        assert len(_chat_chunks(split)) == len(_chat_chunks(whole))

    async def test_multibyte_character_split_across_chunks(self):
        frame = _sse("response.output_text.delta", {"delta": "é"})
        cut = frame.index("é".encode()) + 1  # split inside the 2-byte character

        raw = await _collect(translate_stream_bytes(_aiter([frame[:cut], frame[cut:]]), "m"))

        assert _chat_chunks(raw)[0]["choices"][0]["delta"]["content"] == "é"

    async def test_error_event_is_passed_through(self):
        error = b'event: error\ndata: {"type": "error", "code": "server_error", "message": "boom"}\n\n'

        raw = await _collect(translate_stream_bytes(_aiter([error]), "m"))

        assert raw.startswith(error)
        assert raw.endswith(b"data: [DONE]\n\n")

    async def test_unknown_and_done_frames_are_dropped(self):
        stream = _sse("response.in_progress", {"response": {}}) + b"data: [DONE]\n\n" + b"data: not-json\n\n"

        raw = await _collect(translate_stream_bytes(_aiter([stream]), "m"))

        assert raw == b"data: [DONE]\n\n"

    async def test_empty_stream_ends_with_done(self):
        assert await _collect(translate_stream_bytes(_aiter([]), "m")) == b"data: [DONE]\n\n"

    async def test_closes_source_stream(self):
        closed = []

        async def source():
            try:
                yield RESPONSES_SSE
            finally:
                closed.append(True)

        await _collect(translate_stream_bytes(source(), "m"))

        assert closed == [True]


class TestTranslateChatResponse:
    async def test_json_response_is_translated(self):
        request = _make_request({"model": "RHEL-command-line-assistant", "messages": []})
        response = await translate_chat_response(JSONResponse(json.loads(RESPONSES_JSON), status_code=200), request)

        body = json.loads(bytes(response.body))
        assert response.status_code == 200
        assert body["object"] == "chat.completion"
        assert body["model"] == "RHEL-command-line-assistant"
        assert body["choices"][0]["message"]["role"] == "assistant"
        assert body["choices"][0]["message"]["content"] == "Hello!"
        assert body["choices"][0]["finish_reason"] == "stop"
        assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    async def test_streaming_response_is_translated(self):
        request = _make_request({"model": "m", "messages": []})
        response = await translate_chat_response(
            StreamingResponse(_aiter([RESPONSES_SSE]), media_type="text/event-stream"), request
        )

        assert isinstance(response, StreamingResponse)
        assert response.media_type == "text/event-stream"
        assert _chat_chunks(await _collect(response.body_iterator))[-1] == "[DONE]"  # ty: ignore[invalid-argument-type]


class TestChatCompletionsRoute:
    def test_chat_body_reaches_backend_as_responses_body(self, mock_client):
        """A Chat Completions body is translated before it is posted to {backend}/responses."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_client.post = AsyncMock(return_value=mock_response)

        resp = TestClient(app).post(
            "/v1/chat/completions",
            json={
                "model": "RHEL-command-line-assistant",
                "messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hello"}],
            },
        )

        sent = mock_client.post.call_args.kwargs["json"]
        assert resp.status_code == 200
        assert mock_client.post.call_args.args[0].endswith("/responses")
        assert sent["model"] == ""
        assert sent["store"] is False
        assert sent["input"] == [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Hello"}]}
        ]
        assert "messages" not in sent

    def test_responses_body_is_still_forwarded_unchanged(self, mock_client):
        """A body that already has ``input`` keeps working on the old URL."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_client.post = AsyncMock(return_value=mock_response)

        TestClient(app).post("/v1/chat/completions", json={"model": "m", "input": "Hello"})

        assert mock_client.post.call_args.kwargs["json"] == {"model": "", "input": "Hello"}

    def test_streaming_flag_is_translated(self, mock_client):
        """stream=true on a Chat Completions body is forwarded to the backend as a streaming request."""

        async def aiter_bytes():
            yield b"data: [DONE]\n\n"

        mock_response = MagicMock()
        mock_response.is_error = False
        mock_response.aiter_bytes = MagicMock(return_value=aiter_bytes())
        mock_stream_cm = MagicMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)
        mock_client.stream = MagicMock(return_value=mock_stream_cm)

        TestClient(app).post(
            "/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "Hello"}], "stream": True},
        )

        sent = mock_client.stream.call_args.kwargs["json"]
        assert sent["stream"] is True
        assert "messages" not in sent

    def test_non_streaming_reply_is_chat_completion(self, mock_client):
        """The client gets a ``chat.completion``, not the raw Responses API object."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_client.post = AsyncMock(return_value=mock_response)

        resp = TestClient(app).post(
            "/v1/chat/completions",
            json={"model": "RHEL-command-line-assistant", "messages": [{"role": "user", "content": "Hello"}]},
        )

        body = resp.json()
        assert resp.status_code == 200
        assert body["object"] == "chat.completion"
        assert body["model"] == "RHEL-command-line-assistant"
        assert body["choices"][0]["message"]["content"] == "Hello!"

    def test_streaming_reply_is_chat_completion_chunks(self, mock_client):
        """The client gets ``chat.completion.chunk`` events ending in [DONE], never ``response.*`` events."""

        async def aiter_bytes():
            yield RESPONSES_SSE

        mock_response = MagicMock()
        mock_response.is_error = False
        mock_response.aiter_bytes = MagicMock(return_value=aiter_bytes())
        mock_stream_cm = MagicMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)
        mock_client.stream = MagicMock(return_value=mock_stream_cm)

        resp = TestClient(app).post(
            "/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "Hello"}], "stream": True},
        )

        chunks = _chat_chunks(resp.content)
        assert b"response.created" not in resp.content
        assert chunks[-1] == "[DONE]"
        assert all(c["object"] == "chat.completion.chunk" for c in chunks[:-1])
        assert "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks[:-1]) == "Hello"

    def test_invalid_chat_body_returns_422(self, mock_client):
        """A Chat Completions body without a model is rejected before reaching the backend."""
        resp = TestClient(app).post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "Hi"}]})

        assert resp.status_code == 422
        mock_client.post.assert_not_called()


# --- Chat completions endpoint (moved from tests/test_v1.py) ---


async def aiter_bytes_from(chunks: list) -> t.AsyncIterator:
    """Wrap a list as an async byte iterator for use in stream mocks."""
    for chunk in chunks:
        yield chunk


@pytest.fixture
def test_client():
    return TestClient(app)


def _mock_stream_response(mock_client, byte_iterator):
    """Make the mocked client stream ``byte_iterator`` and return the stream context manager."""
    mock_response = MagicMock()
    mock_response.is_error = False
    mock_response.raise_for_status = MagicMock()
    mock_response.aiter_bytes = MagicMock(return_value=byte_iterator)
    mock_stream_cm = MagicMock()
    mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
    mock_stream_cm.__aexit__ = AsyncMock(return_value=None)
    mock_client.stream = MagicMock(return_value=mock_stream_cm)
    return mock_stream_cm


def _make_http_status_error(status_code, body):
    """Build an httpx.HTTPStatusError for test assertions."""
    request = httpx.Request("POST", "https://backend/v1/responses")
    response = httpx.Response(status_code, json=body, request=request)
    return httpx.HTTPStatusError(str(status_code), request=request, response=response)


class TestChatCompletions:
    def test_non_streaming_success(self, test_client, mock_client):
        """Requests to /chat/completions are forwarded to the backend."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_response.status_code = 200
        mock_client.post = AsyncMock(return_value=mock_response)

        resp = test_client.post(
            "/v1/chat/completions",
            json={"model": "RHEL-command-line-assistant", "input": "Hello"},
        )

        assert resp.status_code == 200
        assert resp.json()["id"] == "resp_1"

    def test_non_streaming_clears_model(self, test_client, mock_client):
        """The client-supplied model is cleared before forwarding."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_response.status_code = 200
        mock_client.post = AsyncMock(return_value=mock_response)

        test_client.post(
            "/v1/chat/completions",
            json={"model": "RHEL-command-line-assistant", "input": "Hello"},
        )

        assert mock_client.post.call_args.kwargs["json"]["model"] == ""

    def test_non_streaming_posts_to_backend_responses_url(self, test_client, mock_client):
        """The route forwards to {backend.endpoint}/responses, not to a chat/completions URL."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_client.post = AsyncMock(return_value=mock_response)

        test_client.post("/v1/chat/completions", json={"input": "Hello"})

        assert mock_client.post.call_args.args[0].endswith("/responses")

    def test_non_streaming_returns_application_json(self, test_client, mock_client):
        """The reply is served as application/json."""
        mock_response = MagicMock()
        mock_response.content = RESPONSES_JSON
        mock_client.post = AsyncMock(return_value=mock_response)

        resp = test_client.post("/v1/chat/completions", json={"input": "Hello"})

        assert "application/json" in resp.headers["content-type"]

    def test_streaming_success(self, test_client, mock_client):
        """Streaming replies are translated to Chat Completions SSE and end with [DONE]."""
        _mock_stream_response(mock_client, aiter_bytes_from([RESPONSES_SSE]))

        resp = test_client.post(
            "/v1/chat/completions",
            json={"model": "RHEL-command-line-assistant", "input": "Hello", "stream": True},
        )

        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert _chat_chunks(resp.content)[-1] == "[DONE]"

    def test_streaming_keeps_stream_in_body(self, test_client, mock_client):
        """The 'stream' key is kept in the body sent to the backend."""
        _mock_stream_response(mock_client, aiter_bytes_from([b"data: [DONE]\n\n"]))

        test_client.post("/v1/chat/completions", json={"input": "Hello", "stream": True})

        sent = mock_client.stream.call_args.kwargs["json"]
        assert sent["stream"] is True
        assert sent["model"] == ""
        assert mock_client.stream.call_args.args[0] == "POST"
        assert mock_client.stream.call_args.args[1].endswith("/responses")

    def test_streaming_cleanup_on_completion(self, test_client, mock_client):
        """The stream context and client are closed once the stream finishes."""
        stream_cm = _mock_stream_response(mock_client, aiter_bytes_from([b"data: [DONE]\n\n"]))

        test_client.post("/v1/chat/completions", json={"input": "Hello", "stream": True})

        stream_cm.__aexit__.assert_called_once()
        mock_client.aclose.assert_called_once()

    def test_backend_http_error_propagates(self, test_client, mock_client):
        """4xx/5xx from the backend are returned as OpenAI-format error JSON."""
        exc = _make_http_status_error(403, {"error": {"message": "Forbidden"}})
        mock_client.post = AsyncMock(side_effect=exc)

        resp = test_client.post(
            "/v1/chat/completions",
            json={"model": "RHEL-command-line-assistant", "input": "Hello"},
        )
        data = resp.json()

        assert resp.status_code == 403
        assert data["error"]["message"] == "Forbidden"
        assert data["error"]["type"] == "api_error"

    def test_backend_connection_error_propagates(self, test_client, mock_client):
        """Connection failures return a 502 error."""
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("All connection attempts failed"))

        resp = test_client.post("/v1/chat/completions", json={"input": "Hello"})

        assert resp.status_code == 502
        assert resp.json()["error"]["type"] == "api_error"

    def test_streaming_connection_error_returns_502(self, test_client, mock_client):
        """A connection error before streaming starts returns a JSON 502."""
        mock_client.stream = MagicMock(side_effect=httpx.ConnectError("Connection refused"))

        resp = test_client.post("/v1/chat/completions", json={"input": "Hello", "stream": True})

        assert resp.status_code == 502
        assert resp.json()["error"]["type"] == "api_error"

    def test_streaming_backend_http_error_returns_proper_status(self, test_client, mock_client):
        """A backend 5xx before the stream starts returns a JSON error with the same status."""
        request = httpx.Request("POST", "https://backend/responses")
        real_response = httpx.Response(503, json={"error": {"message": "Service Unavailable"}}, request=request)
        mock_response = MagicMock()
        mock_response.is_error = True
        mock_response.aread = AsyncMock(return_value=None)
        mock_response.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError("503", request=request, response=real_response)
        )
        mock_stream_cm = MagicMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)
        mock_client.stream = MagicMock(return_value=mock_stream_cm)

        resp = test_client.post("/v1/chat/completions", json={"input": "Hello", "stream": True})

        assert resp.status_code == 503
        assert resp.json()["error"]["message"] == "Service Unavailable"

    def test_streaming_mid_stream_error_emits_sse_error_event(self, test_client, mock_client):
        """A failure partway through streaming emits an SSE error event instead of truncating silently."""

        async def exploding_stream():
            yield RESPONSES_SSE
            raise httpx.ReadError("Connection reset by peer")

        _mock_stream_response(mock_client, exploding_stream())

        resp = test_client.post("/v1/chat/completions", json={"input": "Hello", "stream": True})

        assert resp.status_code == 200
        assert "event: error" in resp.text
        assert "Connection reset by peer" in resp.text

    def test_missing_certificates_returns_502(self, test_client):
        """Missing RHSM certificates produce a 502 with registration instructions."""
        with patch("goose_proxy.v1._build_client", side_effect=CertificateInitializationError()):
            resp = test_client.post("/v1/chat/completions", json={"input": "Hello"})

        assert resp.status_code == 502
        assert "subscription-manager register" in resp.json()["error"]["message"]
