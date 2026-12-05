import base64

from backend.domain.models import GenerationRequest
from backend.providers.base import ProviderResult


# A tiny deterministic PNG; mock mode never performs network or model inference.
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class MockProvider:
    def generate(self, request: GenerationRequest, source_bytes=None, mask_bytes=None, source_content_type="image/png") -> ProviderResult:
        return ProviderResult(
            provider="mock",
            model=request.model,
            outputs=[_PNG],
            provider_request_id="mock-" + request.fingerprint()[:12],
            metadata={"deterministic": True},
        )
