from typing import Any
from ..usages import TokenUsage

def convert_usage(response: Any) -> TokenUsage | None:
    """
    Read the token usage off a response

    Args:
        response: The raw response the provider returned

    Returns:
        The tokens the call consumed, or None if the response reported no usage
    """

    usage = getattr(response, "usage", None)

    if not usage:
        return None

    fields = usage if isinstance(usage, dict) else usage.model_dump(exclude_none=True)

    # Claude reports cache traffic alongside input_tokens rather than within it, so
    # fold both back in to keep cached_tokens a share of the input
    cached_tokens = fields.get("cache_read_input_tokens", 0)
    cache_writes = fields.get("cache_creation_input_tokens", 0)
    input_tokens = fields.get("input_tokens", 0) + cached_tokens + cache_writes
    output_tokens = fields.get("output_tokens", 0)

    return TokenUsage(
        input_tokens=input_tokens,
        cached_tokens=cached_tokens,
        output_tokens=output_tokens,
        # Claude reports no total, so derive it the way the other providers report theirs
        total_tokens=input_tokens + output_tokens,
    )
