from dataclasses import dataclass, field
from typing import Any, Dict, Protocol

from backend.domain.models import GenerationRequest


class ProviderError(RuntimeError):
    def __init__(self, code: str, message: str, retryable: bool = False, ambiguous: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.ambiguous = ambiguous


@dataclass(frozen=True)
class ProviderResult:
    provider: str
    model: str
    outputs: list[bytes] = field(default_factory=list)
    provider_request_id: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


class ImageProvider(Protocol):
    def generate(self, request: GenerationRequest, source_bytes: bytes | None = None,
                 mask_bytes: bytes | None = None, source_content_type: str = "image/png") -> ProviderResult:
        ...
