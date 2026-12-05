import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from backend.config import Settings
from backend.domain.models import GenerationRequest
from backend.providers.base import ProviderError
from backend.providers.cloudflare import CloudflareProvider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore
from backend.services.generation import GenerationService, RetryableJobError
from backend.worker import lambda_handler as worker_handler


def image_request():
    return GenerationRequest.from_dict(
        {"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "villa"},
        2000, 1000, 2048, 2048,
    )


class Response:
    def __init__(self, payload): self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def read(self): return self.payload


class InferenceSafetyTests(unittest.TestCase):
    def setUp(self):
        self.provider = CloudflareProvider("https://api.cloudflare.com", "account", "token", "text", "edit", live_inference_enabled=True)
        self.service = GenerationService(
            InMemoryJobStore(), InMemoryQueue(), self.provider, InMemoryObjectStore(),
            Settings(provider="cloudflare", enable_live_inference=True, max_attempts=3),
        )

    def submit(self, key="safe-key"):
        return self.service.submit("u", image_request(), key)

    def assert_ambiguous_once(self, job, call):
        first = self.service.process("u", job.job_id)
        self.assertEqual(first.status, "FAILED")
        self.assertEqual(first.error_code, "AMBIGUOUS_PROVIDER_OUTCOME")
        self.assertEqual(first.provider_attempts[-1]["outcome"], "AMBIGUOUS")
        self.assertGreater(first.provider_attempts[-1]["estimated_cost_microusd"], 0)
        self.assertIsNone(self.service.process("u", job.job_id))  # duplicate SQS delivery
        self.assertEqual(self.submit().job_id, job.job_id)  # original idempotency key
        self.assertEqual(call.call_count, 1)

    def test_malformed_json_shapes_are_ambiguous_and_never_redispatched(self):
        payloads = (b"[]", b"null", b'{"success":false,"errors":[null]}',
                    b'{"result":[]}', b'{"result":{}}', b'{"result":{"image":"!"}}')
        for index, payload in enumerate(payloads):
            with self.subTest(payload=payload):
                job = self.submit(str(index))
                with patch("backend.providers.cloudflare.urlopen", return_value=Response(payload)) as call:
                    first = self.service.process("u", job.job_id)
                    self.assertEqual(first.status, "FAILED")
                    self.assertEqual(first.error_code, "AMBIGUOUS_PROVIDER_OUTCOME")
                    self.assertEqual(first.provider_attempts[-1]["outcome"], "AMBIGUOUS")
                    self.assertIsNone(self.service.process("u", job.job_id))
                    self.assertEqual(call.call_count, 1)

    def test_unexpected_post_dispatch_parser_exception_is_fail_closed(self):
        job = self.submit()
        with patch("backend.providers.cloudflare.urlopen", return_value=Response(b'{}')) as call:
            with patch("backend.providers.cloudflare.json.loads", side_effect=TypeError("parser failed")):
                self.assert_ambiguous_once(job, call)

    def test_timeout_is_ambiguous_and_duplicate_delivery_is_safe(self):
        job = self.submit()
        with patch("backend.providers.cloudflare.urlopen", side_effect=TimeoutError) as call:
            self.assert_ambiguous_once(job, call)

    def test_pre_dispatch_failure_is_terminal_without_transport_call(self):
        provider = CloudflareProvider("https://api.cloudflare.com", "", "", "text", "edit", live_inference_enabled=True)
        self.service.provider = provider
        job = self.submit()
        with patch("backend.providers.cloudflare.urlopen") as call:
            first = self.service.process("u", job.job_id)
            self.assertEqual(first.status, "FAILED")
            self.assertEqual(first.error_code, "PROVIDER_NOT_CONFIGURED")
            self.assertEqual(first.provider_attempts[-1]["outcome"], "REJECTED")
            call.assert_not_called()

    def test_confirmed_rate_limit_can_retry_with_same_job(self):
        job = self.submit()
        error = HTTPError("https://api.cloudflare.com", 429, "throttled", {}, None)
        with patch("backend.providers.cloudflare.urlopen", side_effect=error) as call:
            with self.assertRaises(RetryableJobError):
                self.service.process("u", job.job_id)
            self.assertEqual(self.service.get("u", job.job_id).status, "RETRYING")
            self.assertEqual(self.service.get("u", job.job_id).provider_attempts[-1]["outcome"], "RETRYABLE_FAILURE")
            self.assertEqual(call.call_count, 1)

    def test_duplicate_sqs_records_do_not_retry_malformed_response(self):
        job = self.submit()
        record = {"messageId": "delivery", "body": json.dumps({"user_id": "u", "job_id": job.job_id})}
        with patch("backend.worker.runtime") as runtime:
            runtime.service = self.service
            with patch("backend.providers.cloudflare.urlopen", return_value=Response(b"[]")) as call:
                self.assertEqual(worker_handler({"Records": [record, record]}, None), {"batchItemFailures": []})
                self.assertEqual(call.call_count, 1)
        self.assertEqual(self.service.get("u", job.job_id).provider_attempts[-1]["outcome"], "AMBIGUOUS")

    def test_pre_dispatch_storage_failure_may_retry_without_inference(self):
        edit = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b",
                                            "prompt": "warm lighting", "source_object_key": "users/u/inputs/source.png"},
                                           2000, 1000, 2048, 2048)
        job = self.service.submit("u", edit, "pre-dispatch")
        with patch.object(self.service.objects, "get_bytes", side_effect=OSError("storage down")):
            with patch("backend.providers.cloudflare.urlopen") as call:
                with self.assertRaises(RetryableJobError):
                    self.service.process("u", job.job_id)
                call.assert_not_called()
        self.assertEqual(self.service.get("u", job.job_id).status, "RETRYING")
        self.assertEqual(self.service.get("u", job.job_id).provider_attempts, [])


if __name__ == "__main__":
    unittest.main()
