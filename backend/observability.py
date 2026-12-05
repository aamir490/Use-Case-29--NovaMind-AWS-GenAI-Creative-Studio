import json
import logging
import re
import traceback
from typing import Any


logger = logging.getLogger("novamind")
logger.setLevel(logging.INFO)


def log_event(name: str, **fields: Any) -> None:
    safe = {key: value for key, value in fields.items() if key in {
        "request_id", "job_id", "user_id_hash", "status", "operation", "model",
        "provider", "attempt", "duration_ms", "error_code", "count", "dependency",
        "exception_class", "aws_service_code", "aws_operation", "source_location"
    }}
    logger.info(json.dumps({"event": name, **safe}, separators=(",", ":")))


def classify_exception(exc: Exception) -> tuple[str, str]:
    """Return bounded dependency/error labels; never log exception text or response bodies."""
    response = getattr(exc, "response", None)
    error = response.get("Error", {}) if isinstance(response, dict) else {}
    code = error.get("Code", "") if isinstance(error, dict) else ""
    if code in {"ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded"}:
        return "aws_dependency", "DEPENDENCY_THROTTLED"
    if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
        return "aws_dependency", "DEPENDENCY_ACCESS_DENIED"
    if code in {"NoSuchKey", "NoSuchBucket", "ResourceNotFoundException"}:
        return "aws_dependency", "DEPENDENCY_RESOURCE_MISSING"
    if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
        return "dynamodb", "CONDITIONAL_CONFLICT"
    name = exc.__class__.__name__
    if name in {"EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError"}:
        return "aws_dependency", "DEPENDENCY_UNAVAILABLE"
    return "application", "UNCLASSIFIED_FAILURE"


def exception_diagnostics(exc: Exception) -> dict[str, str]:
    """Bounded AWS identifiers and application call site, without exception text."""
    result: dict[str, str] = {}
    response = getattr(exc, "response", None)
    error = response.get("Error", {}) if isinstance(response, dict) else {}
    code = error.get("Code") if isinstance(error, dict) else None
    operation = getattr(exc, "operation_name", None)
    for key, value in (("aws_service_code", code), ("aws_operation", operation)):
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,79}", value):
            result[key] = value
    for frame in reversed(traceback.extract_tb(exc.__traceback__)):
        path = frame.filename.replace("\\", "/")
        if "/backend/" in path:
            relative = path.rsplit("/backend/", 1)[-1]
            if re.fullmatch(r"[A-Za-z0-9_/.]+\.py", relative):
                result["source_location"] = f"backend/{relative}:{frame.lineno}"
                break
    return result
