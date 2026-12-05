import io
import json
import logging
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from PIL import Image

from backend.config import Settings
from backend.domain.models import GenerationRequest, IdempotencyConflict, JobRecord
from backend.providers.mock import MockProvider
from backend.repositories.dynamodb import DynamoDbJobStore
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore, S3ObjectStore
from backend.services.generation import GenerationService
from backend.validation import ImageValidationError, validate_image_bytes


def text_request():
    return GenerationRequest.from_dict({"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "a test image"}, 2000, 1000, 2048, 2048)


class MediumLowRemediationTests(unittest.TestCase):
    def test_m1_idempotent_retry_republishes_after_sqs_publish_failure(self):
        class FlakyQueue(InMemoryQueue):
            fail = True
            def publish(self, job):
                if self.fail:
                    self.fail = False
                    raise RuntimeError("temporary send failure")
                super().publish(job)
        store, queue = InMemoryJobStore(), FlakyQueue()
        service = GenerationService(store, queue, MockProvider(), InMemoryObjectStore(), Settings())
        with self.assertRaises(RuntimeError): service.submit("u", text_request(), "publish-retry")
        accepted = service.submit("u", text_request(), "publish-retry")
        self.assertEqual(len(store.jobs), 1)
        self.assertEqual(len(queue.messages), 1)
        self.assertEqual(queue.messages[0]["job_id"], accepted.job_id)

    def test_m1_queued_idempotent_duplicate_may_be_published_safely(self):
        queue = InMemoryQueue(); service = GenerationService(InMemoryJobStore(), queue, MockProvider(), InMemoryObjectStore(), Settings())
        first = service.submit("u", text_request(), "duplicate-publish")
        second = service.submit("u", text_request(), "duplicate-publish")
        self.assertEqual(first.job_id, second.job_id)
        self.assertEqual(len(queue.messages), 2)  # worker claim is the duplicate guard

    def test_m2_provider_attempt_outcomes_and_estimate_are_persisted(self):
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings())
        job = service.submit("u", text_request(), "attempt-history")
        result = service.process("u", job.job_id)
        self.assertEqual(result.provider_attempts[0]["outcome"], "SUCCEEDED")
        self.assertIn("estimated_cost_microusd", result.provider_attempts[0])
        usage = store.get_usage("u", 20)
        self.assertEqual(usage["cost_basis"], "estimated successful inference only")
        self.assertIn("pricing_version", usage)

    def test_m2_admin_contract_separates_creation_and_completion_periods(self):
        overview = InMemoryJobStore().admin_overview(10)
        self.assertEqual(overview["status_count_period_basis"], "job creation month")
        self.assertEqual(overview["usage_period_basis"], "successful completion month")

    def test_m3_admin_dynamo_queries_are_bounded_and_summary_counts_exact(self):
        class Client:
            def __init__(self): self.queries = []
            def get_item(self, **kwargs):
                if kwargs["Key"]["pk"]["S"] == "ADMIN#STATUS":
                    return {"Item": {"job_count": {"N": "7"}}}
                return {"Item": {}}
            def query(self, **kwargs): self.queries.append(kwargs); return {"Items": []}
        client = Client(); result = DynamoDbJobStore("jobs", client=client).admin_overview(25)
        self.assertEqual(len(client.queries), 6)
        self.assertTrue(all(q["Limit"] == 25 and q["ScanIndexForward"] is False for q in client.queries))
        self.assertEqual(set(result["status_counts"].values()), {7})
        self.assertEqual(result["recent_jobs_per_status_limit"], 25)

    def test_m3_status_transition_updates_job_and_counters_atomically(self):
        job = JobRecord.create("u", text_request(), "status-counter")
        item = DynamoDbJobStore("jobs", client=object())._item(job)
        class Client:
            def query(self, **kwargs): return {"Items": [item]}
            def transact_write_items(self, **kwargs): self.tx = kwargs["TransactItems"]
        client = Client(); store = DynamoDbJobStore("jobs", client=client)
        store.transition("u", job.job_id, "QUEUED", "PROCESSING")
        self.assertEqual(len(client.tx), 3)
        self.assertIn("#status = :expected", client.tx[0]["Update"]["ConditionExpression"])
        self.assertEqual(client.tx[1]["Update"]["ExpressionAttributeValues"][":delta"]["N"], "-1")
        self.assertEqual(client.tx[2]["Update"]["ExpressionAttributeValues"][":delta"]["N"], "1")

    def test_m4_png_is_verified_not_only_header_parsed(self):
        malformed = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
        with self.assertRaises(ImageValidationError): validate_image_bytes(malformed, "image/png", 1024, 2048, 2048)

    def test_m4_webp_lossless_and_lossy_headers_are_supported(self):
        for fmt in ("WEBP",):
            output = io.BytesIO(); Image.new("RGB", (31, 17), "blue").save(output, format=fmt, lossless=True)
            self.assertEqual(validate_image_bytes(output.getvalue(), "image/webp", 1024 * 1024, 100, 100), (31, 17))
        output = io.BytesIO(); Image.new("RGB", (29, 19), "green").save(output, format="WEBP", lossless=False)
        self.assertEqual(validate_image_bytes(output.getvalue(), "image/webp", 1024 * 1024, 100, 100), (29, 19))

    def test_m4_s3_rejects_oversize_from_metadata_before_read(self):
        class Body:
            closed = False
            def read(self, size=-1): raise AssertionError("oversized body must not be read")
            def close(self): self.closed = True
        class Client:
            body = Body()
            def get_object(self, **kwargs): return {"Body": self.body, "ContentLength": 1025}
        client = Client(); store = S3ObjectStore("assets", client=client)
        with self.assertRaises(ImageValidationError): store.get_bytes("users/u/inputs/a.png", "u", 1024)
        self.assertTrue(client.body.closed)

    def test_m4_presigned_post_has_exact_length_and_mime_conditions(self):
        class Client:
            def generate_presigned_post(self, *args, **kwargs): self.kwargs = kwargs; return {"url": "mock", "fields": kwargs["Fields"]}
        client = Client(); S3ObjectStore("assets", client=client).presign_upload("u", "a.png", "image/png", 42, 900, 100)
        self.assertIn(["content-length-range", 42, 42], client.kwargs["Conditions"])
        self.assertIn({"Content-Type": "image/png"}, client.kwargs["Conditions"])

    def test_m5_deleted_job_retains_idempotency_tombstone(self):
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings())
        job = service.submit("u", text_request(), "deleted-idempotency")
        store.transition("u", job.job_id, "QUEUED", "FAILED")
        service.delete("u", job.job_id)
        with self.assertRaises(IdempotencyConflict): service.submit("u", text_request(), "deleted-idempotency")

    def test_m6_ambiguous_provider_delivery_is_terminal_and_safe_to_ack(self):
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings())
        job = service.submit("u", text_request(), "ambiguous-dlq")
        claimed = store.claim("u", job.job_id, 3)
        claimed.provider_attempts = [{"outcome": "AMBIGUOUS", "provider": "cloudflare"}]
        store.transition("u", job.job_id, "PROCESSING", "FAILED", error_code="AMBIGUOUS_PROVIDER_OUTCOME", provider_attempts=claimed.provider_attempts)
        self.assertIsNone(service.process("u", job.job_id))
        self.assertEqual(store.get_owned("u", job.job_id).error_code, "AMBIGUOUS_PROVIDER_OUTCOME")

    def test_m6_admin_replay_allows_only_known_pre_execution_failures(self):
        store, queue = InMemoryJobStore(), InMemoryQueue()
        service = GenerationService(store, queue, MockProvider(), InMemoryObjectStore(), Settings())
        safe = service.submit("u", text_request(), "safe-replay")
        store.transition("u", safe.job_id, "QUEUED", "FAILED", error_code="TRANSIENT_STORAGE_ERROR")
        replayed = service.replay_failed_job(safe.job_id)
        self.assertEqual(replayed.status, "RETRYING")
        self.assertEqual(queue.messages[-1]["job_id"], safe.job_id)
        unsafe = service.submit("u", text_request(), "unsafe-replay")
        claimed = store.claim("u", unsafe.job_id, 3)
        store.transition("u", unsafe.job_id, "PROCESSING", "FAILED", error_code="AMBIGUOUS_PROVIDER_OUTCOME", provider_attempts=[{"outcome": "AMBIGUOUS"}])
        with self.assertRaisesRegex(ValueError, "not known safe"):
            service.replay_failed_job(unsafe.job_id)

    def test_m6_replay_route_requires_server_side_admin_group(self):
        import backend.lambda_api as api
        original = api.runtime
        store, queue, objects = InMemoryJobStore(), InMemoryQueue(), InMemoryObjectStore()
        service = GenerationService(store, queue, MockProvider(), objects, Settings())
        job = service.submit("owner", text_request(), "admin-replay")
        store.transition("owner", job.job_id, "QUEUED", "FAILED", error_code="TRANSIENT_STORAGE_ERROR")
        api.runtime = type("Runtime", (), {"settings": Settings(), "store": store, "service": service, "objects": objects})()
        event = {"httpMethod": "POST", "path": f"/v1/admin/jobs/{job.job_id}/replay", "pathParameters": {"job_id": job.job_id}, "headers": {}, "requestContext": {"authorizer": {"claims": {"sub": "admin", "cognito:groups": "[]"}}}}
        try:
            self.assertEqual(api.lambda_handler(event, None)["statusCode"], 403)
            event["requestContext"]["authorizer"]["claims"]["cognito:groups"] = '["NovaMindAdmins"]'
            self.assertEqual(api.lambda_handler(event, None)["statusCode"], 202)
        finally:
            api.runtime = original

    def test_l1_mixed_case_idempotency_header_is_accepted(self):
        import backend.lambda_api as api
        original = api.runtime
        store = InMemoryJobStore(); queue = InMemoryQueue(); objects = InMemoryObjectStore()
        api.runtime = type("Runtime", (), {"settings": Settings(), "store": store, "service": GenerationService(store, queue, MockProvider(), objects, Settings()), "objects": objects})()
        event = {"httpMethod": "POST", "path": "/v1/jobs", "body": json.dumps(text_request().to_dict()), "headers": {"iDeMpOtEnCy-kEy": "mixed-case"}, "requestContext": {"authorizer": {"claims": {"sub": "u"}}}}
        try:
            response = api.lambda_handler(event, None)
            self.assertEqual(response["statusCode"], 202)
        finally:
            api.runtime = original

    def test_l2_logs_safe_latency_and_dependency_class_without_exception_text(self):
        from backend.observability import classify_exception, log_event
        class AwsError(Exception):
            response = {"Error": {"Code": "ThrottlingException", "Message": "sensitive token"}}
        self.assertEqual(classify_exception(AwsError()), ("aws_dependency", "DEPENDENCY_THROTTLED"))
        with self.assertLogs("novamind", level="INFO") as records:
            log_event("request_test", request_id="r", duration_ms=12, dependency="aws_dependency", prompt="private", api_token="secret")
        rendered = "".join(records.output)
        self.assertIn('"duration_ms":12', rendered)
        self.assertIn('"dependency":"aws_dependency"', rendered)
        self.assertNotIn("private", rendered)
        self.assertNotIn("secret", rendered)


if __name__ == "__main__": unittest.main()
