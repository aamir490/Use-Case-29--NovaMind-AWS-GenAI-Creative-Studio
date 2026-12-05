import base64
import json
import time
import uuid
from typing import Any, Dict

from backend.domain.models import ContractError, GenerationRequest, IdempotencyConflict
from backend.observability import classify_exception, exception_diagnostics, log_event
from backend.repositories.dynamodb import QuotaExceeded
from backend.providers.base import ProviderError
from backend.runtime import Runtime, build_runtime
from backend.validation import ImageValidationError, validate_upload_metadata


runtime: Runtime = build_runtime()


def _request_id() -> str: return "req_" + uuid.uuid4().hex


def _headers(settings, origin: str = "") -> Dict[str, str]:
    allowed = {item.strip() for item in settings.cors_allowed_origins.split(",") if item.strip()}
    result = {"Content-Type": "application/json", "Vary": "Origin"}
    if origin in allowed:
        result.update({"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Headers": "Authorization,Content-Type,Idempotency-Key", "Access-Control-Allow-Methods": "OPTIONS,POST,GET,DELETE"})
    return result


def _response(status: int, body: Dict[str, Any], request_id: str, origin: str = "") -> Dict[str, Any]:
    body.setdefault("request_id", request_id)
    return {"statusCode": status, "headers": _headers(runtime.settings, origin), "body": json.dumps(body)}


def _error(status: int, code: str, message: str, request_id: str, origin: str) -> Dict[str, Any]:
    return _response(status, {"error": {"code": code, "message": message}}, request_id, origin)


def _user_id(event: Dict[str, Any]) -> str:
    context = event.get("requestContext", {}) or {}
    authorizer = context.get("authorizer", {}) or {}
    claims = (authorizer.get("jwt", {}) or {}).get("claims", {}) or authorizer.get("claims", {}) or {}
    subject = claims.get("sub")
    if subject: return str(subject)
    if runtime.settings.environment == "dev" and runtime.settings.allow_dev_anonymous and not runtime.settings.require_auth:
        return "dev-user"
    raise PermissionError


def _verified_cognito_subject(event: Dict[str, Any]) -> str:
    """API Gateway Cognito/JWT authorizer claims are the sole identity source."""
    context = event.get("requestContext", {}) or {}
    authorizer = context.get("authorizer", {}) or {}
    claims = (authorizer.get("jwt", {}) or {}).get("claims", {}) or authorizer.get("claims", {}) or {}
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject: raise PermissionError
    return subject


def _campaign_approval_service():
    import os
    import boto3
    from backend.agent.approvals import CampaignApprovalService
    from backend.agent.dynamodb_store import DynamoCampaignStore
    table = os.environ.get("CAMPAIGNS_TABLE")
    if not table: raise RuntimeError("CAMPAIGNS_TABLE_NOT_CONFIGURED")
    cap = int(os.environ.get("MAX_CAMPAIGN_APPROVAL_BUDGET_MICROUSD", "5000000"))
    return CampaignApprovalService(DynamoCampaignStore(table, boto3.client("dynamodb")), cap)


def _is_admin(event: Dict[str, Any]) -> bool:
    context = event.get("requestContext", {}) or {}
    authorizer = context.get("authorizer", {}) or {}
    claims = (authorizer.get("jwt", {}) or {}).get("claims", {}) or authorizer.get("claims", {}) or {}
    groups = claims.get("cognito:groups", [])
    if isinstance(groups, str):
        try:
            decoded = json.loads(groups)
            groups = decoded if isinstance(decoded, list) else [groups]
        except json.JSONDecodeError:
            groups = [item.strip() for item in groups.split(",") if item.strip()]
    return isinstance(groups, list) and "NovaMindAdmins" in groups


def _body(event: Dict[str, Any]) -> Dict[str, Any]:
    raw = event.get("body")
    if event.get("isBase64Encoded") and isinstance(raw, str):
        try: raw = base64.b64decode(raw, validate=True).decode("utf-8")
        except Exception as exc: raise ContractError("Request body must be valid JSON") from exc
    if isinstance(raw, dict): return raw
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > runtime.settings.max_json_body_bytes:
        raise ContractError("Request body exceeds the configured limit")
    try: return json.loads(raw)
    except json.JSONDecodeError as exc: raise ContractError("Request body must be valid JSON") from exc


def _method(event): return event.get("httpMethod") or ((event.get("requestContext") or {}).get("http", {}) or {}).get("method", "POST")
def _path(event): return event.get("path") or ((event.get("requestContext") or {}).get("http", {}) or {}).get("path", "")


def _operation_name(method: str, path: str) -> str:
    """Map requests to bounded route labels without logging IDs or query values."""
    route = path.rstrip("/") or "/"
    if route == "/v1/usage": return "usage_read"
    if route == "/v1/admin/overview": return "admin_overview"
    if route.startswith("/v1/admin/"): return "admin_operation"
    if route == "/v1/campaigns": return "campaign_collection"
    if route.startswith("/v1/campaigns/"): return "campaign_operation"
    if route == "/v1/uploads": return "upload_create"
    if route == "/v1/jobs": return "gallery_list" if method == "GET" else "job_create"
    if route.startswith("/v1/jobs/") and route.endswith("/download"): return "job_download"
    if route.startswith("/v1/jobs/"):
        return "job_delete" if method == "DELETE" else "job_read"
    return "other"


def lambda_handler(event, context):
    started = time.perf_counter()
    response = _handle_event(event, context)
    try:
        request_id = json.loads(response.get("body", "{}")).get("request_id", "unknown")
    except (TypeError, json.JSONDecodeError):
        request_id = "unknown"
    log_event("api_response", request_id=request_id, status=response.get("statusCode", 500),
              duration_ms=int((time.perf_counter() - started) * 1000))
    return response


def _handle_event(event, context):
    request_id = _request_id()
    headers = {str(key).lower(): value for key, value in (event.get("headers", {}) or {}).items()}
    origin = headers.get("origin", "")
    method, path = _method(event), _path(event)
    log_event("api_request", request_id=request_id, operation=method)
    if method == "OPTIONS": return _response(204, {}, request_id, origin)
    try:
        user_id = _user_id(event)
        if path.startswith("/v1/campaigns"):
            import os
            if os.getenv("ENABLE_CAMPAIGN_CONTROL") != "true":
                return _error(403, "CAMPAIGN_PILOT_DISABLED", "Campaign control is unavailable in this release.", request_id, origin)
        params = event.get("pathParameters") or {}
        job_id = params.get("job_id")
        campaign_id = params.get("campaign_id")
        if path.rstrip("/") == "/v1/campaigns" or (campaign_id and path in {
            f"/v1/campaigns/{campaign_id}", f"/v1/campaigns/{campaign_id}/answer",
            f"/v1/campaigns/{campaign_id}/cancel", f"/v1/campaigns/{campaign_id}/observe"}):
            import os
            from backend.agent.contracts import Principal
            from backend.agent.campaign_control import CampaignControl, public_campaign
            subject = _verified_cognito_subject(event)
            enabled = os.getenv("ENABLE_CAMPAIGN_CONTROL") == "true" and _is_admin(event)
            if method == "GET" and not campaign_id:
                return _response(200, {"control_enabled": enabled, "execution_enabled": False,
                                      "max_budget_micro_usd": 1000000}, request_id, origin)
            if not enabled:
                return _error(403, "CAMPAIGN_PILOT_DISABLED", "Campaign control is limited to the opt-in administrator pilot.", request_id, origin)
            service = _campaign_approval_service()
            control = CampaignControl(service.store, runtime.service)
            principal = Principal(subject)
            if method == "POST" and not campaign_id:
                payload = _body(event)
                if not isinstance(payload, dict) or set(payload) != {"objective"}: raise ContractError("Invalid campaign request")
                return _response(201, {"campaign": control.create(principal, payload["objective"], headers.get("idempotency-key", ""))}, request_id, origin)
            if method == "GET" and path == f"/v1/campaigns/{campaign_id}":
                return _response(200, {"campaign": public_campaign(control.read(principal, campaign_id))}, request_id, origin)
            if method == "POST" and campaign_id and path.rsplit("/", 1)[-1] in {"answer", "cancel", "observe"}:
                operation = path.rsplit("/", 1)[-1]
                payload = _body(event)
                expected = {"answer"} if operation == "answer" else {"job_id"} if operation == "observe" else set()
                if not isinstance(payload, dict) or set(payload) != expected: raise ContractError("Invalid campaign request")
                if operation == "observe" and (not isinstance(payload["job_id"], str) or not 1 <= len(payload["job_id"]) <= 300):
                    raise ContractError("Invalid job identifier")
                return _response(200, {"campaign": control.change(principal, campaign_id, operation, payload)}, request_id, origin)
            return _error(404, "NOT_FOUND", "Route not found", request_id, origin)
        if campaign_id and path in {f"/v1/campaigns/{campaign_id}/approve", f"/v1/campaigns/{campaign_id}/reject"}:
            # Do not allow development-anonymous identity on approval operations.
            subject = _verified_cognito_subject(event)
            from backend.agent.contracts import Principal
            service = _campaign_approval_service()
            state = service.store.read(Principal(subject), campaign_id)
            if state.get("api_managed"):
                import os
                if os.getenv("ENABLE_CAMPAIGN_CONTROL") != "true" or not _is_admin(event):
                    return _error(403, "CAMPAIGN_PILOT_DISABLED", "Campaign pilot is unavailable.", request_id, origin)
            payload = _body(event)
            if not isinstance(payload, dict): raise ContractError("Invalid campaign request")
            if method == "POST" and path.endswith("/approve"):
                approval = service.approve(Principal(subject), campaign_id,
                    expected_plan_version=payload.get("expected_plan_version"),
                    max_budget=payload.get("max_budget_micro_usd"),
                    expires_at=payload.get("expires_at"),
                    idempotency_key=headers.get("idempotency-key", ""))
                return _response(200, {"approval": {k: v for k, v in approval.items()
                    if k not in {"idempotency_key", "fingerprint"}}}, request_id, origin)
            if method == "POST" and path.endswith("/reject"):
                result = service.reject(Principal(subject), campaign_id,
                    expected_plan_version=payload.get("expected_plan_version"))
                return _response(200, result, request_id, origin)
        if path.startswith("/v1/admin/"):
            if not _is_admin(event): return _error(403, "FORBIDDEN", "Administrator access required", request_id, origin)
            if method == "GET" and path.rstrip("/") == "/v1/admin/overview":
                return _response(200, runtime.store.admin_overview(50), request_id, origin)
            if method == "POST" and path.endswith("/replay") and job_id:
                replayed = runtime.service.replay_failed_job(job_id)
                if not replayed: return _error(404, "NOT_FOUND", "Job not found", request_id, origin)
                log_event("admin_job_replay_requested", request_id=request_id, job_id=job_id, status=replayed.status)
                return _response(202, replayed.public(request_id), request_id, origin)
            return _error(404, "NOT_FOUND", "Route not found", request_id, origin)
        if method == "GET" and path.rstrip("/") == "/v1/usage":
            return _response(200, runtime.store.get_usage(user_id, runtime.settings.max_daily_jobs), request_id, origin)
        if method == "POST" and path.endswith("/uploads"):
            if runtime.settings.enable_live_inference and not _is_admin(event):
                return _error(403, "FORBIDDEN", "Administrator access required", request_id, origin)
            payload = _body(event)
            filename, content_type, size_bytes = payload.get("filename"), payload.get("content_type"), payload.get("size_bytes")
            validate_upload_metadata(filename, content_type, size_bytes, runtime.settings.max_upload_bytes)
            return _response(201, runtime.objects.presign_upload(user_id, filename, content_type, size_bytes, runtime.settings.upload_url_ttl_seconds, runtime.settings.max_upload_bytes), request_id, origin)
        if method == "POST" and path.endswith("/jobs"):
            live_provider = runtime.settings.provider in {"cloudflare", "bedrock"}
            inference_authorized = not live_provider or _is_admin(event)
            if runtime.settings.enable_live_inference and live_provider and not inference_authorized:
                return _error(403, "FORBIDDEN", "Administrator access required", request_id, origin)
            payload = _body(event)
            request = GenerationRequest.from_dict(payload, runtime.settings.max_prompt_chars, runtime.settings.max_negative_prompt_chars, runtime.settings.max_image_width, runtime.settings.max_image_height)
            idempotency = headers.get("idempotency-key", "")
            job = runtime.service.submit(user_id, request, idempotency,
                                         inference_authorized=inference_authorized)
            log_event("job_submitted", request_id=request_id, job_id=job.job_id, user_id_hash=uuid.uuid5(uuid.NAMESPACE_URL, user_id).hex[:16], operation=request.operation, model=request.model)
            return _response(202, job.public(request_id), request_id, origin)
        if method == "GET" and path.rstrip("/").endswith("/jobs"):
            raw_limit = ((event.get("queryStringParameters") or {}).get("limit", "20"))
            try: limit = max(1, min(int(raw_limit), 100))
            except ValueError: raise ContractError("Invalid history limit")
            return _response(200, {"jobs": [job.public(request_id) for job in runtime.service.history(user_id, limit)]}, request_id, origin)
        if method == "GET" and path.endswith("/download") and job_id:
            urls = runtime.service.download_urls(user_id, job_id)
            if not urls: return _error(404, "NOT_FOUND", "Job not found or has no outputs", request_id, origin)
            return _response(200, {"downloads": urls, "previews": runtime.service.preview_urls(user_id, job_id)}, request_id, origin)
        if method == "GET" and job_id:
            job = runtime.service.get(user_id, job_id)
            if not job: return _error(404, "NOT_FOUND", "Job not found", request_id, origin)
            return _response(200, job.public(request_id), request_id, origin)
        if method == "DELETE" and job_id:
            deleted = runtime.service.delete(user_id, job_id)
            if not deleted: return _error(404, "NOT_FOUND", "Job not found", request_id, origin)
            return _response(200, {"deleted": True, "job_id": job_id}, request_id, origin)
        return _error(404, "NOT_FOUND", "Route not found", request_id, origin)
    except PermissionError:
        return _error(401, "UNAUTHORIZED", "Authentication required", request_id, origin)
    except IdempotencyConflict:
        return _error(409, "IDEMPOTENCY_CONFLICT", "Idempotency key conflict", request_id, origin)
    except QuotaExceeded:
        return _error(429, "QUOTA_EXCEEDED", "Daily generation quota exceeded", request_id, origin)
    except ImageValidationError as exc:
        return _error(400, "INVALID_UPLOAD", str(exc), request_id, origin)
    except ContractError as exc:
        return _error(400, "VALIDATION_ERROR", str(exc), request_id, origin)
    except ProviderError as exc:
        status = 403 if exc.code == "PREMIUM_DISABLED" else 503
        return _error(status, exc.code, "Requested provider is unavailable", request_id, origin)
    except ValueError as exc:
        return _error(409, "INVALID_STATE", str(exc), request_id, origin)
    except Exception as exc:
        dependency, error_code = classify_exception(exc)
        log_event("api_internal_error", request_id=request_id, dependency=dependency, error_code=error_code,
                  exception_class=exc.__class__.__name__, operation=_operation_name(method, path),
                  **exception_diagnostics(exc))
        return _error(500, "INTERNAL_ERROR", "Unexpected server error", request_id, origin)
