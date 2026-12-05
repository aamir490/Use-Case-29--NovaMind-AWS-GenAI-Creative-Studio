import base64
import io
import json
import uuid
from typing import Any, Dict
from urllib.parse import quote
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.domain.models import GenerationRequest
from backend.providers.base import ProviderError, ProviderResult


class CloudflareProvider:
    """Explicit Cloudflare FLUX provider; credentials are never read from source files."""

    def __init__(self, base_url: str, account_id: str, api_token: str,
                 text_model: str, edit_model: str, secret_arn: str = "", timeout_seconds: int = 60,
                 live_inference_enabled: bool = False):
        self.base_url = base_url.rstrip("/")
        self.account_id = account_id
        self.api_token = api_token
        self.secret_arn = secret_arn
        self.text_model = text_model
        self.edit_model = edit_model
        self.timeout_seconds = timeout_seconds
        self.live_inference_enabled = live_inference_enabled

    def _ensure_live_inference_enabled(self) -> None:
        if not self.live_inference_enabled:
            raise ProviderError("LIVE_INFERENCE_DISABLED", "Live inference is disabled")

    def _model(self, request: GenerationRequest) -> str:
        return self.text_model if request.operation == "text_to_image" else self.edit_model

    def _credentials(self) -> tuple[str, str]:
        if self.secret_arn:
            try:
                import boto3
                secret = boto3.client("secretsmanager").get_secret_value(SecretId=self.secret_arn).get("SecretString", "")
                decoded = json.loads(secret)
                return decoded.get("account_id", ""), decoded.get("api_token", "")
            except Exception as exc:
                raise ProviderError("PROVIDER_SECRET_UNAVAILABLE", "Cloud provider secret is unavailable", ambiguous=True) from exc
        return self.account_id, self.api_token

    @staticmethod
    def _multipart(fields: Dict[str, str], files: Dict[str, tuple[str, str, bytes]]) -> tuple[bytes, str]:
        boundary = "----NovaMind" + uuid.uuid4().hex
        chunks: list[bytes] = []
        for key, value in fields.items():
            chunks.extend([f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(), str(value).encode(), b"\r\n"])
        for key, (filename, content_type, data) in files.items():
            chunks.extend([f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'.encode(), f"Content-Type: {content_type}\r\n\r\n".encode(), data, b"\r\n"])
        chunks.append(f"--{boundary}--\r\n".encode())
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    def generate(self, request: GenerationRequest, source_bytes=None, mask_bytes=None, source_content_type="image/png") -> ProviderResult:
        # This guard precedes credential retrieval and every external request.
        self._ensure_live_inference_enabled()
        account_id, api_token = self._credentials()
        if not account_id or not api_token:
            raise ProviderError("PROVIDER_NOT_CONFIGURED", "Cloudflare provider is not configured")
        model = self._model(request)
        url = f"{self.base_url}/accounts/{quote(account_id, safe='')}/ai/run/{quote(model, safe='@/.:-_')}"
        if request.operation == "text_to_image":
            payload: Dict[str, Any] = {"prompt": request.prompt, "steps": 4}
            data, content_type = json.dumps(payload).encode("utf-8"), "application/json"
        else:
            if not source_bytes:
                raise ProviderError("SOURCE_IMAGE_REQUIRED", "Source image is required for editing")
            fields = {"prompt": request.prompt, "width": str(request.width), "height": str(request.height)}
            extension = "jpg" if source_content_type == "image/jpeg" else "webp" if source_content_type == "image/webp" else "png"
            try:
                from PIL import Image
                with Image.open(io.BytesIO(source_bytes)) as image:
                    prepared = bool(mask_bytes)
                    if mask_bytes:
                        with Image.open(io.BytesIO(mask_bytes)) as guide:
                            if guide.size != image.size:
                                raise ValueError("Guide dimensions must match the source image")
                            alpha = guide.convert("L").point(lambda value: 160 if value >= 128 else 0)
                            overlay = Image.new("RGBA", image.size, (196, 255, 77, 0))
                            overlay.putalpha(alpha)
                            image = Image.alpha_composite(image.convert("RGBA"), overlay)
                    if image.width >= 512 or image.height >= 512:
                        image.thumbnail((511, 511), Image.Resampling.LANCZOS)
                        prepared = True
                    if prepared:
                        output = io.BytesIO()
                        format_name = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[extension]
                        if format_name == "JPEG" and image.mode not in ("RGB", "L"):
                            image = image.convert("RGB")
                        image.save(output, format=format_name)
                        source_bytes = output.getvalue()
            except Exception as exc:
                raise ProviderError("SOURCE_IMAGE_INVALID", "Source image could not be prepared for editing") from exc
            data, content_type = self._multipart(fields, {"input_image_0": (f"reference.{extension}", source_content_type, source_bytes)})
        req = Request(url, data=data, method="POST", headers={"Authorization": f"Bearer {api_token}", "Content-Type": content_type})
        try:
            with urlopen(req, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            retryable = exc.code in {429, 500, 502, 503, 504}
            ambiguous = exc.code >= 500
            raise ProviderError("CLOUDFLARE_HTTP_ERROR", "Cloudflare provider returned an HTTP error", retryable=retryable and not ambiguous, ambiguous=ambiguous) from exc
        except Exception as exc:
            # A timeout may mean the provider accepted the request. Never retry blindly.
            raise ProviderError("CLOUDFLARE_REQUEST_FAILED", "Cloudflare provider request failed", False, ambiguous=True) from exc
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ProviderResult("cloudflare", model, [raw], metadata={"content_type": "image"})
        if not isinstance(decoded, dict):
            raise ProviderError("CLOUDFLARE_INVALID_RESPONSE", "Cloudflare returned an invalid response", ambiguous=True)
        if decoded.get("success") is False:
            errors = decoded.get("errors") or []
            if not isinstance(errors, list) or any(not isinstance(error, dict) for error in errors):
                raise ProviderError("CLOUDFLARE_INVALID_RESPONSE", "Cloudflare returned an invalid response", ambiguous=True)
            code = str(errors[0].get("code", "CLOUDFLARE_PROVIDER_ERROR")) if errors else "CLOUDFLARE_PROVIDER_ERROR"
            retryable = code in {"429", "10013", "10014"}
            raise ProviderError(code, "Cloudflare provider rejected the request", retryable=retryable)
        result = decoded.get("result", decoded)
        if not isinstance(result, dict):
            raise ProviderError("CLOUDFLARE_INVALID_RESPONSE", "Cloudflare returned an invalid response", ambiguous=True)
        image_b64 = result.get("image")
        if not image_b64:
            raise ProviderError("CLOUDFLARE_EMPTY_RESULT", "Cloudflare provider returned no image", ambiguous=True)
        try:
            image_bytes = base64.b64decode(image_b64, validate=True)
        except Exception as exc:
            raise ProviderError("CLOUDFLARE_INVALID_IMAGE", "Cloudflare returned an invalid image", ambiguous=True) from exc
        return ProviderResult("cloudflare", model, [image_bytes], metadata={"raw_result": "omitted"})
