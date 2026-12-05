import base64
import json

from backend.domain.models import GenerationRequest
from backend.providers.base import ProviderError, ProviderResult


class BedrockProvider:
    """Premium-only provider. It is never selected automatically."""

    def __init__(self, region: str, model_id: str, enabled: bool, live_inference_enabled: bool = False):
        self.region = region
        self.model_id = model_id
        self.enabled = enabled
        self.live_inference_enabled = live_inference_enabled

    def generate(self, request: GenerationRequest, source_bytes=None, mask_bytes=None, source_content_type="image/png") -> ProviderResult:
        # This guard precedes model validation, credential/client creation and invocation.
        if not self.live_inference_enabled:
            raise ProviderError("LIVE_INFERENCE_DISABLED", "Live inference is disabled")
        if not self.enabled:
            raise ProviderError("PREMIUM_DISABLED", "Premium Bedrock operations are disabled")
        if not self.model_id:
            raise ProviderError("PROVIDER_NOT_CONFIGURED", "Premium Bedrock model is not configured")
        try:
            import boto3
            client = boto3.client("bedrock-runtime", region_name=self.region)
            body = json.dumps({
                "prompt": request.prompt,
                "negative_prompt": request.negative_prompt,
                "image": base64.b64encode(source_bytes).decode("ascii") if source_bytes else None,
                "mask": base64.b64encode(mask_bytes).decode("ascii") if mask_bytes else None,
                "width": request.width,
                "height": request.height,
            })
            response = client.invoke_model(modelId=self.model_id, body=body,
                                           contentType="application/json", accept="application/json")
            decoded = json.loads(response["body"].read())
            images = decoded.get("images", []) if isinstance(decoded, dict) else []
            outputs = [base64.b64decode(value, validate=True) for value in images if isinstance(value, str)]
            keys = list(decoded.keys()) if isinstance(decoded, dict) else []
            return ProviderResult("bedrock", self.model_id, outputs, metadata={"response_keys": keys})
        except ProviderError:
            raise
        except Exception as exc:
            # A transport failure may leave inference completion unknown; do not retry blindly.
            raise ProviderError("BEDROCK_PROVIDER_ERROR", "Premium provider request failed", retryable=False, ambiguous=True) from exc
