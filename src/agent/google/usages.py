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

    # Gemini reports its thoughts apart from the output, though its total holds them, so fold
    # them back in to count the reasoning the way the other providers do
    output_tokens = fields.get("total_output_tokens", 0) + fields.get("total_thought_tokens", 0)

    # Cached tokens are reported as a share of the input tokens, not on top of them
    return TokenUsage(
        input_tokens=fields.get("total_input_tokens", 0),
        cached_tokens=fields.get("total_cached_tokens", 0),
        output_tokens=output_tokens,
        total_tokens=fields.get("total_tokens", 0),
    )
