from io import BytesIO
import warnings
from typing import Optional, Tuple

from PIL import Image, UnidentifiedImageError

from backend.domain.models import ContractError


class ImageValidationError(ValueError):
    pass


ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


def detect_content_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"): return "image/png"
    if data.startswith(b"\xff\xd8\xff"): return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP": return "image/webp"
    raise ImageValidationError("Unsupported image format")


def _dimensions(data: bytes, content_type: str) -> Tuple[int, int]:
    expected_formats = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(BytesIO(data))
            if image.format != expected_formats[content_type]:
                raise ImageValidationError("Image MIME type does not match image content")
            width, height = image.size
            image.verify()
            return width, height
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ImageValidationError("Unsupported or malformed image") from exc


def validate_image_bytes(data: bytes, content_type: str, max_bytes: int, max_width: int, max_height: int) -> Tuple[int, int]:
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise ImageValidationError("Unsupported image MIME type")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ImageValidationError("Image content is empty")
    if len(data) > max_bytes:
        raise ImageValidationError("Image exceeds the configured size limit")
    width, height = _dimensions(bytes(data), content_type)
    if width <= 0 or height <= 0 or width > max_width or height > max_height:
        raise ImageValidationError("Image dimensions exceed the configured limit")
    return width, height


def validate_object_key(key: str, user_id: str, kind: str) -> str:
    prefix = f"users/{user_id}/{kind}/"
    if not isinstance(key, str) or not key.startswith(prefix) or ".." in key or "\\" in key:
        raise ContractError("Object key is outside the authenticated user's namespace")
    return key


def validate_upload_metadata(filename: str, content_type: str, size_bytes: int, max_bytes: int) -> None:
    if not isinstance(filename, str) or not filename.strip() or len(filename) > 160:
        raise ImageValidationError("Invalid filename")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ImageValidationError("Invalid filename")
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise ImageValidationError("Unsupported image MIME type")
    if not isinstance(size_bytes, int) or size_bytes <= 0 or size_bytes > max_bytes:
        raise ImageValidationError("Invalid image size")
