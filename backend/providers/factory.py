from backend.config import Settings
from backend.providers.base import ProviderError, ImageProvider
from backend.providers.cloudflare import CloudflareProvider
from backend.providers.mock import MockProvider


def build_provider(settings: Settings) -> ImageProvider:
    if settings.provider == "mock":
        return MockProvider()
    if settings.provider == "cloudflare":
        return CloudflareProvider(settings.cloudflare_api_base_url, settings.cloudflare_account_id,
                                  settings.cloudflare_api_token, settings.cloudflare_text_model,
                                  settings.cloudflare_edit_model, settings.cloudflare_secret_arn,
                                  live_inference_enabled=settings.enable_live_inference)
    if settings.provider == "bedrock":
        if not settings.enable_premium_bedrock:
            raise ProviderError("PREMIUM_DISABLED", "Premium Bedrock operations are disabled")
        from backend.providers.bedrock import BedrockProvider
        return BedrockProvider(settings.bedrock_region, settings.bedrock_model_id, True,
                               live_inference_enabled=settings.enable_live_inference)
    raise ProviderError("UNKNOWN_PROVIDER", "Configured provider is not supported")
