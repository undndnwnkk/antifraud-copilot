from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from agent.llm.base import Usage

NANO_USD_PER_USD = 1_000_000_000


class Price(BaseModel):
    model_config = ConfigDict(frozen=True)

    input: int
    output: int
    cache_read: int
    cache_write: int


PRICES_NANO_USD_PER_TOKEN = {
    "claude-opus-5-5": Price(input=4_000, output=20_000, cache_read=200, cache_write=5_000),
    "claude-opus-5": Price(input=5_000, output=25_000, cache_read=500, cache_write=6_250),
    "claude-opus-4-8": Price(input=5_000, output=25_000, cache_read=500, cache_write=6_250),
    "claude-sonnet-5-5": Price(input=2_000, output=10_000, cache_read=100, cache_write=2_500),
    "claude-haiku-5-5": Price(input=100, output=500, cache_read=10, cache_write=125),
}


def cost_nano_usd(model: str, usage: Usage) -> int | None:
    price = PRICES_NANO_USD_PER_TOKEN.get(model)
    if price is None:
        return None
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    )


def format_usd(nano_usd: int) -> str:
    return f"${(Decimal(nano_usd) / NANO_USD_PER_USD).quantize(Decimal('0.0001'))}"
