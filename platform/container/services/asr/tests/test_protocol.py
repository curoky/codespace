import asyncio
import json
import wave
from importlib import import_module, util
from pathlib import Path

import httpx2
import pytest

from models.vllm import (
    EventSourceContext,
    GenerationOptions,
    complete,
    complete_with_generation_retry,
)
from protocol import InferenceRequest, InferenceResult


def sse_response(request: httpx2.Request, text: str, finish: str | None) -> httpx2.Response:
    event = {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}
    return httpx2.Response(
        200,
        text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n",
        headers={"content-type": "text/event-stream"},
        request=request,
    )


@pytest.mark.parametrize("finish,done", [("length", True), ("stop", False)])
def test_partial_generation_is_never_accepted(finish: str, done: bool) -> None:
    event = {"choices": [{"delta": {"content": "只转了一半"}, "finish_reason": finish}]}
    payload = "data: " + json.dumps(event) + "\n\n"
    if done:
        payload += "data: [DONE]\n\n"

    async def run() -> None:
        def respond(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                text=payload,
                headers={"content-type": "text/event-stream"},
                request=request,
            )

        async with (
            httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client,
            client.sse("http://model") as source,
        ):
            await complete(source)

    with pytest.raises(ValueError, match="generation"):
        asyncio.run(run())


def test_vllm_stream_uses_standard_sse_framing() -> None:
    # 多行 data 字段是合法 SSE；协议库负责合并，业务层只解析完整事件。
    payload = (
        ": keep-alive\n"
        'data: {"choices": [{"delta":\n'
        'data: {"content": "完整"}, "finish_reason": "stop"}]}\n\n'
        "data: [DONE]\n\n"
    )

    async def run() -> str:
        def respond(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                text=payload,
                headers={"content-type": "text/event-stream"},
                request=request,
            )

        async with (
            httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client,
            client.sse("http://model") as source,
        ):
            return (await complete(source)).text

    assert asyncio.run(run()) == "完整"


@pytest.mark.parametrize(
    ("failure", "expected_options", "warning"),
    [
        (
            "repetition",
            [
                {},
                {"repetition_penalty": 1.1},
                {"repetition_penalty": 1.2},
                {"repetition_penalty": 1.3},
            ],
            "repetitive_generation_retry:1.3",
        ),
        (
            "length",
            [{}, {"temperature": 0.5, "top_p": 0.9, "seed": 2}],
            "generation_length_retry:sampling",
        ),
        (
            "persistent",
            [
                {},
                {"repetition_penalty": 1.1},
                {"repetition_penalty": 1.2},
                {"repetition_penalty": 1.3},
                {"temperature": 0.5, "top_p": 0.9, "seed": 2},
            ],
            "repetitive_generation_retry:sampling",
        ),
    ],
)
def test_vllm_retries_incomplete_generation(
    failure: str, expected_options: list[GenerationOptions], warning: str
) -> None:
    attempts: list[GenerationOptions] = []

    async def run() -> InferenceResult:
        def respond(request: httpx2.Request) -> httpx2.Response:
            recovered = request.url.params.get("temperature") == "0.5" or (
                failure == "repetition" and request.url.params.get("repetition_penalty") == "1.3"
            )
            return sse_response(
                request,
                "完整" if recovered else "异常长输出" if failure == "length" else "对" * 64,
                "stop" if recovered else "length" if failure == "length" else None,
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:

            def source(options: GenerationOptions) -> EventSourceContext:
                attempts.append(options)
                return client.sse("http://model", params=options)

            return await complete_with_generation_retry(source)

    result = asyncio.run(run())
    assert result.text == "完整"
    assert result.warnings == [warning]
    assert isinstance(result.raw, dict)
    assert result.raw.items() >= expected_options[-1].items()
    assert attempts == expected_options


@pytest.mark.parametrize(
    ("model", "max_tokens", "hotwords"),
    (
        ("firered-llm", "512", []),
        ("moss-td", "65536", []),
        ("qwen3-asr-1.7b", "512", ["测试词"]),
        ("whisper-large-v3", "440", []),
    ),
)
def test_vllm_transcription_clients_keep_model_specific_fields(
    tmp_path: Path, model: str, max_tokens: str, hotwords: list[str]
) -> None:
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"audio")
    body = b""

    def respond(request: httpx2.Request) -> httpx2.Response:
        nonlocal body
        body = request.read()
        text = "[0.0][S01]完成[1.0]" if model == "moss-td" else "完成"
        return sse_response(request, text, "stop")

    async def run() -> InferenceResult:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
            spec = util.spec_from_file_location(
                "model_inference", Path(__file__).parents[1] / "models" / model / "inference.py"
            )
            assert spec and spec.loader
            module = util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return await module.infer(
                client, "http://model", InferenceRequest(audio=str(audio), hotwords=hotwords)
            )

    result = asyncio.run(run())
    assert result.text.endswith("完成[1.0]") if model == "moss-td" else result.text == "完成"
    assert b"/v1/audio/transcriptions" not in body
    assert f"\r\n\r\n{model}\r\n".encode() in body
    assert f"\r\n\r\n{max_tokens}\r\n".encode() in body
    if model == "moss-td":
        assert b"\r\n\r\nzh\r\n" not in body
    else:
        assert b"\r\n\r\nzh\r\n" in body
    if hotwords:
        assert "测试词".encode() in body


@pytest.mark.parametrize("mode", ["conversation", "meeting"])
def test_vibevoice_uses_upstream_transcription_request(tmp_path: Path, mode: str) -> None:
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b"\0\0" * 16000)
    payload = None
    response_text = (
        'assistant\n[{"Start":0,"End":1,"Speaker":0,"Content":"测试"},'
        '{"Start":1,"End":2,"Content":"[Silence]"}]'
    )

    def respond(request: httpx2.Request) -> httpx2.Response:
        nonlocal payload
        payload = json.loads(request.content)
        return sse_response(request, response_text, "stop")

    async def run() -> None:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
            result = await import_module("models.vibevoice.inference").infer(
                client,
                "http://model",
                InferenceRequest(audio=str(audio), hotwords=["测试词"], mode=mode),
            )
        assert result.text.endswith('"Content":"[Silence]"}]')
        assert len(result.spans) == 1
        assert result.spans[0].speaker == "0"
        assert isinstance(result.raw, dict)
        assert result.raw["generation_parameters"] == {
            "temperature": 0.5 if mode == "meeting" else 0,
            "top_p": 0.9 if mode == "meeting" else 1,
            "seed": 2 if mode == "meeting" else 0,
            "repetition_penalty": 1.1 if mode == "meeting" else 1.0,
        }

    asyncio.run(run())
    assert payload is not None
    assert payload["max_tokens"] == 32768
    assert payload["temperature"] == (0.5 if mode == "meeting" else 0)
    assert payload["top_p"] == (0.9 if mode == "meeting" else 1)
    assert payload["repetition_penalty"] == (1.1 if mode == "meeting" else 1.0)
    assert payload["chat_template_kwargs"] == {"audio_duration": "1.00"}
    assert payload["messages"][0]["content"][0]["type"] == "audio_url"
    assert payload["messages"][0]["content"][0]["audio_url"]["url"].startswith(
        "data:audio/wav;base64,"
    )
    assert payload["messages"][0]["content"][1] == {"type": "text", "text": "测试词"}


def test_punctuation_preserves_case_numbers_and_rejects_word_changes() -> None:
    preserve = import_module("models.firered-punc.service").preserve_content
    assert preserve("四S店CPU频率3.14GHz", "四s店，cpu频率3.14ghz。") == "四S店，CPU频率3.14GHz。"
    with pytest.raises(ValueError, match="changed transcript"):
        preserve("不是五十万", "是五十万")
