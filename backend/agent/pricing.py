"""Explicit conservative reservations; rates must be verified before live enablement."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BedrockPricing:
    model_id: str
    version: str
    input_micro_usd_per_million: int
    output_micro_usd_per_million: int
    max_input_tokens: int
    max_output_tokens: int
    max_vision_image_tokens: int

    def __post_init__(self):
        if not self.model_id or not self.version or any(type(v) is not int or v <= 0
            for k, v in self.__dict__.items() if k not in {"model_id", "version"}):
            raise ValueError("Explicit positive model pricing and token bounds required")

    def reserve(self, vision=False):
        input_tokens = self.max_input_tokens + (self.max_vision_image_tokens if vision else 0)
        micros = (input_tokens * self.input_micro_usd_per_million +
                  self.max_output_tokens * self.output_micro_usd_per_million + 999999) // 1000000
        return micros
