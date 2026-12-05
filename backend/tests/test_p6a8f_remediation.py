import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend.config import Settings
from backend.domain.models import GenerationRequest, JobRecord
from backend.providers.base import ProviderError, ProviderResult
from backend.providers.bedrock import BedrockProvider
from backend.providers.cloudflare import CloudflareProvider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore
from backend.runtime import Runtime
from backend.services.generation import GenerationService


def image_request():
    return GenerationRequest.from_dict(
        {"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "pilot guard"},
        2000, 1000, 2048, 2048,
    )


class CountingProvider:
    def __init__(self): self.calls = 0

    def generate(self, request, source_bytes=None, mask_bytes=None, source_content_type="image/png"):
        self.calls += 1
        return ProviderResult("cloudflare", request.model, [b"not-an-image"])


class P6A8FRemediationTests(unittest.TestCase):
    def service(self, provider=None, settings=None):
        store, queue = InMemoryJobStore(), InMemoryQueue()
        return GenerationService(store, queue, provider or CountingProvider(), InMemoryObjectStore(),
                                  settings or Settings(provider="cloudflare")), store, queue

    def test_direct_api_submission_fails_before_job_or_cost_reservation(self):
        service, store, queue = self.service(settings=Settings(provider="cloudflare"))
        request = image_request()
        with self.assertRaisesRegex(ProviderError, "Live inference is disabled"):
            service.submit("u", request, "disabled-api")
        self.assertEqual(store.jobs, {})
        self.assertEqual(queue.messages, [])

    def test_cloudflare_guard_precedes_credentials_and_network(self):
        provider = CloudflareProvider("https://api.cloudflare.com", "account", "token", "text", "edit",
                                      secret_arn="arn:aws:secretsmanager:us-east-1:357001292388:secret:x",
                                      live_inference_enabled=False)
        with patch.object(provider, "_credentials") as credentials, patch("backend.providers.cloudflare.urlopen") as network:
            with self.assertRaisesRegex(ProviderError, "Live inference is disabled"):
                provider.generate(image_request())
        credentials.assert_not_called()
        network.assert_not_called()

    def test_bedrock_guard_precedes_client_creation(self):
        provider = BedrockProvider("us-east-1", "model", True, live_inference_enabled=False)
        with self.assertRaisesRegex(ProviderError, "Live inference is disabled"):
            provider.generate(image_request())

    def test_existing_queued_message_is_terminally_failed_without_provider_call(self):
        provider = CountingProvider()
        service, store, queue = self.service(provider, Settings(provider="cloudflare"))
        job = JobRecord.create("u", image_request(), "already-queued")
        store.create_idempotent(job, 20, 100, 1000, 500000)
        result = service.process("u", job.job_id)
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.error_code, "LIVE_INFERENCE_DISABLED")
        self.assertEqual(provider.calls, 0)
        self.assertEqual(queue.messages, [])

    def test_retry_replay_and_reconcile_are_fail_closed(self):
        service, store, queue = self.service(settings=Settings(provider="cloudflare", reconcile_after_seconds=1))
        job = JobRecord.create("u", image_request(), "retrying")
        job.status = "RETRYING"
        job.updated_at = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
        store.save(job)
        with self.assertRaisesRegex(ProviderError, "Live inference is disabled"):
            service.replay_failed_job(job.job_id)
        self.assertEqual(service.reconcile(), 1)
        self.assertEqual(store.get_by_job_id(job.job_id).error_code, "LIVE_INFERENCE_DISABLED")
        self.assertEqual(queue.messages, [])

    def test_missing_configuration_cannot_reach_cloudflare(self):
        provider = CloudflareProvider("https://api.cloudflare.com", "", "", "text", "edit",
                                      live_inference_enabled=True)
        with patch("backend.providers.cloudflare.urlopen") as network:
            with self.assertRaisesRegex(ProviderError, "not configured"):
                provider.generate(image_request())
        network.assert_not_called()

    def test_api_handler_returns_disabled_error(self):
        from backend import lambda_api
        store, queue = InMemoryJobStore(), InMemoryQueue()
        settings = Settings(provider="cloudflare")
        service = GenerationService(store, queue, CountingProvider(), InMemoryObjectStore(), settings)
        runtime = Runtime(settings, store, queue, InMemoryObjectStore(), service)
        event = {"httpMethod": "POST", "path": "/v1/jobs", "headers": {"Idempotency-Key": "api-disabled"},
                 "body": json.dumps(image_request().to_dict()),
                 "requestContext": {"authorizer": {"jwt": {"claims": {"sub": "u"}}}}}
        with patch.object(lambda_api, "runtime", runtime):
            response = lambda_api.lambda_handler(event, None)
        self.assertEqual(response["statusCode"], 503)
        self.assertIn("LIVE_INFERENCE_DISABLED", response["body"])
        self.assertEqual(store.jobs, {})


if __name__ == "__main__": unittest.main()
