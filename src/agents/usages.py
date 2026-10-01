from pydantic import BaseModel

class TokenUsage(BaseModel):
    """Tokens a single LLM call consumed, as reported by the provider"""
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
