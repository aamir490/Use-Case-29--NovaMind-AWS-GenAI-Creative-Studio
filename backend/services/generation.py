from datetime import datetime, timezone
from typing import Optional

from backend.config import Settings
from backend.costing import PRICING_VERSION, estimate_cloudflare_microusd
from backend.domain.models import ContractError, GenerationRequest, JobRecord
from backend.providers.base import ImageProvider, ProviderError
from backend.repositories.dynamodb import QuotaExceeded
from backend.repositories.protocols import JobStore, ObjectStore, Queue
from backend.validation import ImageValidationError, detect_content_type, validate_image_bytes, validate_object_key
from backend.observability import classify_exception, log_event


class RetryableJobError(RuntimeError):
    """Signals SQS to retry a non-ambiguous transient failure."""


class GenerationService:
    def __init__(self, store: JobStore, queue: Queue, provider: ImageProvider, objects: Optional[ObjectStore] = None, settings: Optional[Settings] = None):
        self.store, self.queue, self.provider, self.objects = store, queue, provider, objects
        self.settings = settings or Settings()

    def _live_inference_disabled(self) -> bool:
        return self.settings.provider in {"cloudflare", "bedrock"} and not self.settings.enable_live_inference

    def disable_queued_job(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        """Terminally preserve a queued job when live inference is disabled."""
        job = self.store.get_owned(user_id, job_id)
        if not job or job.status not in {"QUEUED", "RETRYING"}:
            return job
        return self.store.transition(user_id, job_id, job.status, "FAILED",
                                     error_code="LIVE_INFERENCE_DISABLED")

    def submit(self, user_id: str, request: GenerationRequest, idempotency_key: str,
               inference_authorized: bool = True) -> JobRecord:
        if not idempotency_key or len(idempotency_key) > 128:
            raise ContractError("A valid Idempotency-Key is required")
        # Reject before job creation, quota/cost reservation and queue publication.
        if self._live_inference_disabled():
            raise ProviderError("LIVE_INFERENCE_DISABLED", "Live inference is disabled")
        if self.settings.provider == "cloudflare" and request.operation == "premium_edit":
            raise ProviderError("PROVIDER_OPERATION_UNSUPPORTED", "Cloudflare does not provide premium editing")
        if self.settings.provider == "bedrock" and request.operation != "premium_edit":
            raise ProviderError("PROVIDER_OPERATION_UNSUPPORTED", "Bedrock is reserved for premium editing")
        if request.operation == "premium_edit" and (not self.settings.enable_premium_bedrock or self.settings.provider != "bedrock"):
            raise ProviderError("PREMIUM_DISABLED", "Premium Bedrock operations are disabled")
        for object_key in (request.source_object_key, request.mask_object_key):
            if object_key: validate_object_key(object_key, user_id, "inputs")
        job = JobRecord.create(user_id, request, idempotency_key, inference_authorized=inference_authorized)
        if self.settings.provider == "bedrock" and self.settings.bedrock_estimated_cost_microusd <= 0:
            raise ProviderError("COST_ESTIMATE_UNAVAILABLE", "Premium operation has no configured cost estimate")
        estimate = (self.settings.bedrock_estimated_cost_microusd if self.settings.provider == "bedrock"
                    else estimate_cloudflare_microusd(request, self.settings.provider))
        accepted = self.store.create_idempotent(job, self.settings.max_daily_jobs, self.settings.max_global_daily_jobs, estimate, self.settings.max_global_daily_cost_microusd)
        # Re-publish an idempotent queued request after an earlier SQS publish
        # failure. Duplicate deliveries are safe because the store claim is conditional.
        if accepted.status in {"QUEUED", "RETRYING"}:
            self.queue.publish(accepted)
        return accepted

    def get(self, user_id: str, job_id: str) -> Optional[JobRecord]: return self.store.get_owned(user_id, job_id)
    def history(self, user_id: str, limit: int) -> list[JobRecord]: return self.store.list_owned(user_id, limit)

    def delete(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        deleted = self.store.delete_owned(user_id, job_id)
        if deleted and self.objects and deleted.output_object_keys:
            try:
                self.objects.delete_keys(deleted.output_object_keys, user_id)
            except Exception:
                log_event("job_asset_cleanup_deferred", job_id=deleted.job_id, error_code="S3_DELETE_FAILED")
                raise RuntimeError("Image cleanup is pending; retry deletion")
        return self.store.finalize_delete(user_id, job_id) if deleted else None

    def download_urls(self, user_id: str, job_id: str) -> list[str]:
        job = self.store.get_owned(user_id, job_id)
        if not job or not self.objects: return []
        return [self.objects.presign_download(key, user_id, self.settings.download_url_ttl_seconds) for key in job.output_object_keys]

    def preview_urls(self, user_id: str, job_id: str) -> list[str]:
        job = self.store.get_owned(user_id, job_id)
        if not job or not self.objects: return []
        return [self.objects.presign_preview(key, user_id, self.settings.download_url_ttl_seconds) for key in job.output_object_keys]

    def replay_failed_job(self, job_id: str) -> Optional[JobRecord]:
        if self._live_inference_disabled():
            raise ProviderError("LIVE_INFERENCE_DISABLED", "Live inference is disabled")
        job = self.store.get_by_job_id(job_id)
        if not job: return None
        if job.status != "FAILED": raise ValueError("Only failed jobs can be considered for safe replay")
        if not job.inference_authorized:
            raise ValueError("Job is not authorized for inference replay")
        if job.provider_attempts:
            if job.provider_attempts[-1].get("outcome") != "RETRYABLE_FAILURE":
                raise ValueError("Provider outcome is not known safe to replay")
        elif job.error_code not in {"JOB_INFRASTRUCTURE_ERROR", "TRANSIENT_STORAGE_ERROR"}:
            raise ValueError("Failure is not known to have occurred before inference")
        retried = self.store.transition(job.user_id, job.job_id, "FAILED", "RETRYING", attempts=0)
        if retried:
            self.queue.publish(retried)
        return retried

    def process(self, user_id: str, job_id: str, primary_key: Optional[dict] = None) -> Optional[JobRecord]:
        # Existing SQS messages are terminally failed without claiming, charging,
        # retrieving credentials or invoking a provider.
        if self._live_inference_disabled():
            return self.disable_queued_job(user_id, job_id)
        claimed = self.store.claim(user_id, job_id, self.settings.max_attempts, primary_key)
        if not claimed: return None
        if not claimed.inference_authorized:
            return self.store.transition(user_id, job_id, "PROCESSING", "FAILED",
                                         error_code="INFERENCE_NOT_AUTHORIZED")
        provider_completed = False
        provider_dispatch_started = False
        try:
            source_bytes = mask_bytes = None
            source_type = "image/png"
            source_dimensions = None
            if claimed.request.source_object_key:
                if not self.objects: raise RuntimeError("Object store is not configured")
                source_bytes, source_type = self.objects.get_bytes(claimed.request.source_object_key, user_id, self.settings.max_upload_bytes)
                source_dimensions = validate_image_bytes(source_bytes, source_type, self.settings.max_upload_bytes, self.settings.max_image_width, self.settings.max_image_height)
            if claimed.request.mask_object_key:
                if not self.objects: raise RuntimeError("Object store is not configured")
                mask_bytes, mask_type = self.objects.get_bytes(claimed.request.mask_object_key, user_id, self.settings.max_upload_bytes)
                mask_dimensions = validate_image_bytes(mask_bytes, mask_type, self.settings.max_upload_bytes, self.settings.max_image_width, self.settings.max_image_height)
                if source_dimensions and mask_dimensions != source_dimensions:
                    raise ImageValidationError("Mask dimensions must match the source image")
            provider_name = self.settings.provider
            attempt_cost = (self.settings.bedrock_estimated_cost_microusd if provider_name == "bedrock"
                            else estimate_cloudflare_microusd(claimed.request, provider_name))
            attempt = {"attempt": len(claimed.provider_attempts) + 1, "provider": provider_name,
                       "outcome": "STARTED", "estimated_cost_microusd": attempt_cost,
                       "pricing_version": PRICING_VERSION if provider_name == "cloudflare" else "configured-estimate" if provider_name == "bedrock" else "unpriced",
                       "started_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
            attempt_history = [*claimed.provider_attempts, attempt]
            claimed = self.store.transition(user_id, job_id, "PROCESSING", "PROCESSING", provider_attempts=attempt_history)
            if not claimed: return None
            provider_dispatch_started = True
            result = self.provider.generate(claimed.request, source_bytes, mask_bytes, source_type)
            provider_completed = True
            if not result.outputs: raise ProviderError("NO_OUTPUT", "Provider returned no output")
            if not self.objects: raise RuntimeError("Object store is not configured")
            output_keys: list[str] = []
            for index, output in enumerate(result.outputs):
                output_type = detect_content_type(output)
                validate_image_bytes(output, output_type, self.settings.max_upload_bytes, self.settings.max_image_width, self.settings.max_image_height)
                extension = "jpg" if output_type == "image/jpeg" else "webp" if output_type == "image/webp" else "png"
                key = f"users/{user_id}/outputs/{claimed.job_id}/{index}.{extension}"
                self.objects.put_bytes(key, output, output_type, user_id)
                output_keys.append(key)
            cost = (self.settings.bedrock_estimated_cost_microusd if result.provider == "bedrock"
                    else estimate_cloudflare_microusd(claimed.request, result.provider))
            attempt_history[-1] = {**attempt_history[-1], "provider": result.provider, "outcome": "SUCCEEDED",
                                   "estimated_cost_microusd": cost,
                                   "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
            return self.store.transition(user_id, job_id, "PROCESSING", "SUCCEEDED", output_object_keys=output_keys,
                                         provider_name=result.provider, estimated_cost_microusd=cost,
                                         pricing_version=PRICING_VERSION if result.provider == "cloudflare" else "configured-estimate" if result.provider == "bedrock" else "unpriced",
                                         provider_attempts=attempt_history)
        except ProviderError as exc:
            return self._provider_failure(claimed, exc)
        except ImageValidationError:
            attempts = list(claimed.provider_attempts)
            if attempts and attempts[-1].get("outcome") == "STARTED":
                attempts[-1] = {**attempts[-1], "outcome": "INVALID_PROVIDER_OUTPUT", "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
            return self.store.transition(user_id, job_id, "PROCESSING", "FAILED", error_code="INVALID_IMAGE", provider_attempts=attempts)
        except Exception as exc:
            dependency, error_code = classify_exception(exc)
            log_event("job_execution_failure", job_id=job_id, dependency=dependency, error_code=error_code, attempt=claimed.attempts)
            if provider_completed:
                attempts = list(claimed.provider_attempts)
                if attempts and attempts[-1].get("outcome") == "STARTED":
                    attempts[-1] = {**attempts[-1], "outcome": "PERSISTENCE_FAILED_AFTER_PROVIDER_SUCCESS", "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
                failed = self.store.transition(user_id, job_id, "PROCESSING", "FAILED", error_code="COMPLETION_PERSISTENCE_FAILED", provider_attempts=attempts)
                return failed or self.store.get_owned(user_id, job_id)
            if provider_dispatch_started:
                attempts = list(claimed.provider_attempts)
                if attempts and attempts[-1].get("outcome") == "STARTED":
                    attempts[-1] = {**attempts[-1], "outcome": "AMBIGUOUS", "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
                failed = self.store.transition(user_id, job_id, "PROCESSING", "FAILED", error_code="AMBIGUOUS_PROVIDER_OUTCOME", provider_attempts=attempts)
                return failed or self.store.get_owned(user_id, job_id)
            if claimed.attempts < self.settings.max_attempts:
                self.store.transition(user_id, job_id, "PROCESSING", "RETRYING", error_code="TRANSIENT_STORAGE_ERROR")
                raise RetryableJobError("Transient job infrastructure error") from exc
            return self.store.transition(user_id, job_id, "PROCESSING", "FAILED", error_code="JOB_INFRASTRUCTURE_ERROR")

    def _provider_failure(self, job: JobRecord, exc: ProviderError) -> Optional[JobRecord]:
        safe_code = exc.code if exc.code.isascii() and exc.code.replace("_", "").replace("-", "").isalnum() and len(exc.code) <= 64 else "PROVIDER_ERROR"
        attempts = list(job.provider_attempts)
        if attempts and attempts[-1].get("outcome") == "STARTED":
            attempts[-1] = {**attempts[-1], "outcome": "AMBIGUOUS" if exc.ambiguous else "RETRYABLE_FAILURE" if exc.retryable else "REJECTED",
                            "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
        log_event("provider_attempt_failure", job_id=job.job_id, provider=self.settings.provider,
                  attempt=job.attempts, error_code=safe_code,
                  status="AMBIGUOUS" if exc.ambiguous else "RETRYABLE" if exc.retryable else "REJECTED")
        if exc.ambiguous:
            return self.store.transition(job.user_id, job.job_id, "PROCESSING", "FAILED", error_code="AMBIGUOUS_PROVIDER_OUTCOME", provider_attempts=attempts)
        if exc.retryable and job.attempts < self.settings.max_attempts:
            self.store.transition(job.user_id, job.job_id, "PROCESSING", "RETRYING", error_code=exc.code, provider_attempts=attempts)
            raise RetryableJobError("Transient provider failure") from exc
        return self.store.transition(job.user_id, job.job_id, "PROCESSING", "FAILED", error_code=exc.code, provider_attempts=attempts)

    def reconcile(self, limit: int = 100) -> int:
        cutoff = datetime.now(timezone.utc).timestamp() - self.settings.reconcile_after_seconds
        cutoff_iso = datetime.fromtimestamp(cutoff, timezone.utc).isoformat().replace("+00:00", "Z")
        count = 0
        for job in self.store.stale({"QUEUED", "RETRYING"}, cutoff_iso, limit):
            if self._live_inference_disabled():
                if self.store.transition(job.user_id, job.job_id, job.status, "FAILED",
                                         error_code="LIVE_INFERENCE_DISABLED",
                                         expected_updated_at=job.updated_at):
                    count += 1
                continue
            if self.store.transition(job.user_id, job.job_id, job.status, "QUEUED", expected_updated_at=job.updated_at):
                self.queue.publish(job)
                count += 1
        # A worker can time out after a provider may have accepted/completed work.
        # Fail stale PROCESSING records instead of resubmitting paid inference blindly.
        for job in self.store.stale({"PROCESSING"}, cutoff_iso, limit):
            if self.store.transition(job.user_id, job.job_id, "PROCESSING", "FAILED", error_code="PROCESSING_OUTCOME_UNKNOWN", expected_updated_at=job.updated_at):
                count += 1
        return count
