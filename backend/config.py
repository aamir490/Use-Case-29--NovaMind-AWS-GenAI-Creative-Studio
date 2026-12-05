from dataclasses import dataclass
import os


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _storage_mode() -> str:
    explicit = os.getenv("STORAGE_MODE")
    if explicit:
        return explicit
    # Offline invocation with no deployment environment remains convenient;
    # any explicitly named environment must opt into memory mode.
    return "durable" if os.getenv("NOVAMIND_ENV") else "memory"


@dataclass(frozen=True)
class Settings:
    environment: str = os.getenv("NOVAMIND_ENV", "dev")
    provider: str = os.getenv("AI_PROVIDER", "mock")
    enable_live_inference: bool = _bool("ENABLE_LIVE_INFERENCE", False)
    enable_premium_bedrock: bool = _bool("ENABLE_PREMIUM_BEDROCK", False)
    require_auth: bool = _bool("REQUIRE_AUTH", True)
    allow_dev_anonymous: bool = _bool("ALLOW_DEV_ANONYMOUS", False)
    cors_allowed_origins: str = os.getenv("CORS_ALLOWED_ORIGINS", "")
    max_upload_bytes: int = int(os.getenv("MAX_UPLOAD_BYTES", "10485760"))
    max_prompt_chars: int = int(os.getenv("MAX_PROMPT_CHARS", "2000"))
    max_negative_prompt_chars: int = int(os.getenv("MAX_NEGATIVE_PROMPT_CHARS", "1000"))
    max_image_width: int = int(os.getenv("MAX_IMAGE_WIDTH", "2048"))
    max_image_height: int = int(os.getenv("MAX_IMAGE_HEIGHT", "2048"))
    max_json_body_bytes: int = int(os.getenv("MAX_JSON_BODY_BYTES", "1048576"))
    max_daily_jobs: int = int(os.getenv("MAX_DAILY_JOBS", "20"))
    max_global_daily_jobs: int = int(os.getenv("MAX_GLOBAL_DAILY_JOBS", "1000"))
    max_global_daily_cost_microusd: int = int(os.getenv("MAX_GLOBAL_DAILY_COST_MICROUSD", "2000000"))
    max_attempts: int = int(os.getenv("MAX_JOB_ATTEMPTS", "3"))
    upload_url_ttl_seconds: int = int(os.getenv("UPLOAD_URL_TTL_SECONDS", "900"))
    download_url_ttl_seconds: int = int(os.getenv("DOWNLOAD_URL_TTL_SECONDS", "3600"))
    job_retention_days: int = int(os.getenv("JOB_RETENTION_DAYS", "30"))
    reconcile_after_seconds: int = int(os.getenv("RECONCILE_AFTER_SECONDS", "900"))
    job_table_name: str = os.getenv("JOB_TABLE_NAME", "")
    job_queue_url: str = os.getenv("JOB_QUEUE_URL", "")
    asset_bucket_name: str = os.getenv("ASSET_BUCKET_NAME", "")
    storage_mode: str = _storage_mode()
    cloudflare_api_base_url: str = os.getenv("CLOUDFLARE_API_BASE_URL", "https://api.cloudflare.com/client/v4")
    cloudflare_account_id: str = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
    cloudflare_api_token: str = os.getenv("CLOUDFLARE_API_TOKEN", "")
    cloudflare_text_model: str = os.getenv("CLOUDFLARE_FLUX_TEXT_MODEL", "@cf/black-forest-labs/flux-1-schnell")
    cloudflare_edit_model: str = os.getenv("CLOUDFLARE_FLUX_EDIT_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
    cloudflare_secret_arn: str = os.getenv("CLOUDFLARE_SECRET_ARN", "")
    bedrock_region: str = os.getenv("BEDROCK_REGION", "us-east-1")
    bedrock_model_id: str = os.getenv("BEDROCK_PREMIUM_MODEL_ID", "")
    bedrock_estimated_cost_microusd: int = int(os.getenv("BEDROCK_ESTIMATED_COST_MICROUSD", "0"))


settings = Settings()
