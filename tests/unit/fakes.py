"""Fakes for the unit tests: a provider that answers with given replies."""

from collections.abc import Callable, Iterator
from typing import Any, override

import genai
from genai import provider
from genai.framework import chat
from genai.framework import converter

from gamecrafters import sdk

MODEL = "openai/fake-model"
# The usage that every fake response reports.
USAGE = chat.CompletionUsage(
    prompt_tokens=10,
    completion_tokens=5,
    total_tokens=15,
    prompt_tokens_details=chat.PromptTokensDetails(cached_tokens=4),
)


def answer(content: str, *, reasoning: str | None = None) -> chat.Message:
    """Returns a model message that answers with text."""
    return chat.Message(
        role="assistant", content=content, reasoning_content=reasoning
    )


def tool_call(
    call_id: str, name: str, arguments: str
) -> chat.ChatCompletionMessageToolCall:
    """Returns a tool call."""
    return chat.ChatCompletionMessageToolCall(
        id=call_id, function=chat.Function(name=name, arguments=arguments)
    )


def calls_tools(
    *tool_calls: chat.ChatCompletionMessageToolCall, content: str | None = None
) -> chat.Message:
    """Returns a model message that calls tools."""
    return chat.Message(
        role="assistant", content=content, tool_calls=list(tool_calls)
    )


def completion(
    response_id: str, model: str, message: chat.Message
) -> chat.ChatCompletion:
    """Returns a completion with one choice."""
    return chat.ChatCompletion(
        id=response_id,
        created=0,
        model=model,
        choices=[
            chat.Choice(
                index=0,
                message=message,
                finish_reason="tool_calls" if message.tool_calls else "stop",
            )
        ],
        usage=USAGE,
    )


def chunks(
    response_id: str, model: str, message: chat.Message
) -> list[chat.ChatCompletionChunk]:
    """Returns a completion's chunks, as OpenAI streams them.

    Texts come in two pieces, each tool call in two chunks (its ID and name
    with half of its arguments, then the other half), and the usage in a
    last chunk without choices.
    """

    def chunk(
        delta: chat.ChoiceDelta, finish_reason: str | None = None
    ) -> chat.ChatCompletionChunk:
        return chat.ChatCompletionChunk(
            id=response_id,
            created=0,
            model=model,
            choices=[
                chat.StreamChoice(
                    index=0, delta=delta, finish_reason=finish_reason
                )
            ],
        )

    streamed = [chunk(chat.ChoiceDelta(role="assistant"))]
    for piece in _halves(message.reasoning_content):
        streamed.append(chunk(chat.ChoiceDelta(reasoning_content=piece)))
    for piece in _halves(message.content):
        streamed.append(chunk(chat.ChoiceDelta(content=piece)))
    for index, call in enumerate(message.tool_calls or ()):
        first, second = _halves(call.function.arguments) or ("", "")
        streamed.append(
            chunk(
                chat.ChoiceDelta(
                    tool_calls=[
                        chat.ChoiceDeltaToolCall(
                            index=index,
                            id=call.id,
                            type="function",
                            function=chat.ChoiceDeltaFunction(
                                name=call.function.name, arguments=first
                            ),
                        )
                    ]
                )
            )
        )
        streamed.append(
            chunk(
                chat.ChoiceDelta(
                    tool_calls=[
                        chat.ChoiceDeltaToolCall(
                            index=index,
                            function=chat.ChoiceDeltaFunction(arguments=second),
                        )
                    ]
                )
            )
        )
    streamed.append(
        chunk(
            chat.ChoiceDelta(),
            finish_reason="tool_calls" if message.tool_calls else "stop",
        )
    )
    streamed.append(
        chat.ChatCompletionChunk(
            id=response_id, created=0, model=model, choices=[], usage=USAGE
        )
    )
    return streamed


def _halves(text: str | None) -> tuple[str, str] | tuple[()]:
    """Splits text into two pieces, or returns () for no text."""
    if not text:
        return ()
    middle = len(text) // 2
    return text[:middle], text[middle:]


class FakeProvider(provider.Provider):
    """A provider that answers requests with its replies, in order.

    Attributes:
        replies: The messages that answer the next requests, in order.
        requests: The requests so far, as dicts of their parameters.
        before_reply: A function that the provider calls with the number of
            the request before it replies, or None.
        streams_closed: How many streams were closed before their end.
    """

    def __init__(
        self,
        replies: list[chat.Message],
        before_reply: Callable[[int], None] | None = None,
    ):
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []
        self.before_reply = before_reply
        self.streams_closed = 0

    @override
    def chat_completions_create(
        self, model: str, messages: Any, **kwargs: Any
    ) -> chat.ChatCompletion:
        message = self._reply(model, messages, kwargs)
        return completion(f"fake-{len(self.requests)}", model, message)

    @override
    def chat_completions_create_stream(
        self, model: str, messages: Any, **kwargs: Any
    ) -> Iterator[chat.ChatCompletionChunk]:
        message = self._reply(model, messages, kwargs)
        return self._stream(
            chunks(f"fake-{len(self.requests)}", model, message)
        )

    def _reply(
        self, model: str, messages: Any, kwargs: dict[str, Any]
    ) -> chat.Message:
        self.requests.append(
            {
                "model": model,
                "messages": [
                    converter.message_to_dict(message) for message in messages
                ],
                **kwargs,
            }
        )
        if self.before_reply is not None:
            self.before_reply(len(self.requests))
        return self.replies.pop(0)

    def _stream(
        self, streamed: list[chat.ChatCompletionChunk]
    ) -> Iterator[chat.ChatCompletionChunk]:
        finished = False
        try:
            yield from streamed
            finished = True
        finally:
            if not finished:
                self.streams_closed += 1


def client(fake: FakeProvider) -> genai.Client:
    """Returns a client that sends "openai/..." requests to a fake."""
    fake_client = genai.Client()
    fake_client.providers["openai"] = fake
    return fake_client


def runner(
    *replies: chat.Message, **options: Any
) -> tuple[sdk.Runner, FakeProvider]:
    """Returns a runner whose client sends "openai/..." requests to a fake.

    Args:
        *replies: The fake's replies, one per request.
        **options: The runner's keyword arguments, such as `max_turns`.

    Returns:
        A tuple (runner, fake).
    """
    fake = FakeProvider(list(replies))
    return sdk.Runner(client(fake), **options), fake


def tool_outcomes(result: sdk.RunResult) -> list[str]:
    """Returns the outcomes of a run's tool call steps, in order."""
    return [
        step.outcome
        for step in result.steps
        if isinstance(step, sdk.ToolCallStep)
    ]


def add(a: int, b: int) -> int:
    """Adds two numbers.

    Args:
        a: The first number.
        b: The second number.
    """
    return a + b
