from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional
import hashlib
import json
import uuid


class ContractError(ValueError):
    pass


class IdempotencyConflict(ContractError):
    pass


ALLOWED_OPERATIONS = {"text_to_image", "image_to_image", "premium_edit"}
ALLOWED_MODELS = {"flux-1-schnell", "flux-2-klein-4b", "bedrock-premium"}
TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class GenerationRequest:
    operation: str
    model: str
    prompt: str
    negative_prompt: Optional[str] = None
    source_object_key: Optional[str] = None
    mask_object_key: Optional[str] = None
    width: int = 1024
    height: int = 1024
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Dict[str, Any], max_prompt: int, max_negative_prompt: int,
                  max_width: int, max_height: int) -> "GenerationRequest":
        if not isinstance(payload, dict):
            raise ContractError("Request body must be an object")
        operation = payload.get("operation")
        model = payload.get("model")
        prompt = payload.get("prompt")
        if operation not in ALLOWED_OPERATIONS:
            raise ContractError("Unsupported operation")
        if model not in ALLOWED_MODELS:
            raise ContractError("Unsupported model")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > max_prompt:
            raise ContractError("Prompt is missing or exceeds the configured limit")
        negative = payload.get("negative_prompt")
        if negative is not None and (not isinstance(negative, str) or len(negative) > max_negative_prompt):
            raise ContractError("Invalid negative prompt")
        if operation == "text_to_image" and model != "flux-1-schnell":
            raise ContractError("Text-to-image requires flux-1-schnell")
        if operation == "image_to_image" and model != "flux-2-klein-4b":
            raise ContractError("Image-to-image requires flux-2-klein-4b")
        if operation == "premium_edit" and model != "bedrock-premium":
            raise ContractError("Premium editing requires bedrock-premium")
        if operation in {"image_to_image", "premium_edit"} and not payload.get("source_object_key"):
            raise ContractError("Source object is required for image editing")
        width = payload.get("width", 1024)
        height = payload.get("height", 1024)
        if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            raise ContractError("Image dimensions must be positive integers")
        if width > max_width or height > max_height:
            raise ContractError("Image dimensions exceed the configured limit")
        if operation == "image_to_image" and (width < 256 or height < 256 or width > 1920 or height > 1920):
            raise ContractError("FLUX.2 output dimensions must be between 256 and 1920 pixels")
        metadata = payload.get("metadata", {})
        if not isinstance(metadata, dict):
            raise ContractError("Metadata must be an object")
        return cls(operation, model, prompt.strip(), negative, payload.get("source_object_key"),
                   payload.get("mask_object_key"), width, height, metadata)

    def fingerprint(self) -> str:
        normalized = json.dumps(self.__dict__, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {"operation": self.operation, "model": self.model, "prompt": self.prompt,
                "negative_prompt": self.negative_prompt, "source_object_key": self.source_object_key,
                "mask_object_key": self.mask_object_key, "width": self.width, "height": self.height,
                "metadata": self.metadata}


@dataclass
class JobRecord:
    job_id: str
    user_id: str
    request: GenerationRequest
    request_fingerprint: str
    idempotency_key_hash: str
    status: str = "QUEUED"
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    output_object_keys: list[str] = field(default_factory=list)
    error_code: Optional[str] = None
    attempts: int = 0
    expires_at: Optional[int] = None
    provider_attempts: list[dict] = field(default_factory=list)
    inference_authorized: bool = False

    @classmethod
    def create(cls, user_id: str, request: GenerationRequest, idempotency_key: str,
               inference_authorized: bool = False) -> "JobRecord":
        job_id = "job_" + uuid.uuid4().hex
        key_hash = hashlib.sha256(f"{user_id}:{idempotency_key}".encode("utf-8")).hexdigest()
        return cls(job_id, user_id, request, request.fingerprint(), key_hash,
                   inference_authorized=inference_authorized)

    def public(self, request_id: str) -> Dict[str, Any]:
        return {"job_id": self.job_id, "status": self.status, "request_id": request_id,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "attempts": self.attempts,
                "provider_attempts": self.provider_attempts,
                "error_code": self.error_code if self.status == "FAILED" else None,
                "output_object_keys": self.output_object_keys if self.status == "SUCCEEDED" else []}
