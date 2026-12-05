import json
import time

from backend.observability import classify_exception, exception_diagnostics, log_event
from backend.runtime import Runtime, build_runtime
from backend.services.generation import RetryableJobError


runtime: Runtime = build_runtime()


def lambda_handler(event, context):
    failures = []
    for record in event.get("Records", []):
        message_id = record.get("messageId", "unknown")
        started = time.perf_counter()
        body = {}
        try:
            body = json.loads(record.get("body", "{}"))
            user_id, job_id = body["user_id"], body["job_id"]
            primary_key = {key: body[key] for key in ("pk", "sk") if key in body}
            service = runtime.service
            if service.settings.provider in {"cloudflare", "bedrock"} and not service.settings.enable_live_inference:
                service.disable_queued_job(user_id, job_id)
                log_event("worker_inference_disabled", job_id=job_id, error_code="LIVE_INFERENCE_DISABLED")
                continue
            result = service.process(user_id, job_id, primary_key or None)
            if result: log_event("job_processed", job_id=job_id, status=result.status, attempt=result.attempts, duration_ms=int((time.perf_counter() - started) * 1000))
        except RetryableJobError:
            failures.append({"itemIdentifier": message_id})
            log_event("worker_retry", job_id=body.get("job_id") if isinstance(body, dict) else "unknown",
                      error_code="RETRYABLE_FAILURE", duration_ms=int((time.perf_counter() - started) * 1000))
        except Exception as exc:
            # Returning a partial failure lets SQS retry and eventually move poison messages to the DLQ.
            failures.append({"itemIdentifier": message_id})
            dependency, error_code = classify_exception(exc)
            log_event("worker_failure", job_id=body.get("job_id") if isinstance(body, dict) else "unknown", dependency=dependency, error_code=error_code, exception_class=exc.__class__.__name__, duration_ms=int((time.perf_counter() - started) * 1000), **exception_diagnostics(exc))
    return {"batchItemFailures": failures}
