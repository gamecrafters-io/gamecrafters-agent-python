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

    # Cached tokens are reported as a share of the input tokens, not on top of them
    details = fields.get("input_tokens_details") or {}

    return TokenUsage(
        input_tokens=fields.get("input_tokens", 0),
        cached_tokens=details.get("cached_tokens", 0),
        output_tokens=fields.get("output_tokens", 0),
        total_tokens=fields.get("total_tokens", 0),
    )
