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

    # DeepSeek counts prompt_tokens as its cache hits plus misses, so the hits are already
    # a share of the input rather than on top of it
    return TokenUsage(
        input_tokens=fields.get("prompt_tokens", 0),
        cached_tokens=fields.get("prompt_cache_hit_tokens", 0),
        output_tokens=fields.get("completion_tokens", 0),
        total_tokens=fields.get("total_tokens", 0),
    )
