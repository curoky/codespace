import asyncio
import json
from importlib import import_module
from itertools import pairwise

import httpx2
import pytest

from models.vllm import (
    EventSourceContext,
    GenerationOptions,
    complete,
    complete_with_generation_retry,
)
from protocol import InferenceResult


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


@pytest.mark.parametrize("failure", ["repetition", "length", "persistent"])
def test_vllm_retries_incomplete_generation(failure: str) -> None:
    attempts: list[GenerationOptions] = []

    async def run() -> InferenceResult:
        def respond(request: httpx2.Request) -> httpx2.Response:
            recovered = "temperature" in request.url.params or (
                failure == "repetition" and "repetition_penalty" in request.url.params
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
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith(
        "generation_length_retry:" if failure == "length" else "repetitive_generation_retry:"
    )
    assert isinstance(result.raw, dict)
    assert result.raw.items() >= attempts[-1].items()
    assert attempts[0] == {}
    if failure == "repetition":
        assert len(attempts) == 2
        assert attempts[-1]["repetition_penalty"] > 1
    else:
        assert attempts[-1]["temperature"] > 0
        if failure == "length":
            assert len(attempts) == 2
        else:
            penalties = [option["repetition_penalty"] for option in attempts[1:-1]]
            assert penalties and all(left < right for left, right in pairwise(penalties))


def test_punctuation_preserves_case_numbers_and_rejects_word_changes() -> None:
    preserve = import_module("models.firered-punc.service").preserve_content
    assert preserve("四S店CPU频率3.14GHz", "四s店，cpu频率3.14ghz。") == "四S店，CPU频率3.14GHz。"
    with pytest.raises(ValueError, match="changed transcript"):
        preserve("不是五十万", "是五十万")
