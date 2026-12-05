import base64
import io
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from backend.config import Settings
from backend.costing import estimate_cloudflare_microusd
from backend.domain.models import GenerationRequest
from backend.lambda_api import lambda_handler
from backend.providers.base import ProviderError, ProviderResult
from backend.providers.cloudflare import CloudflareProvider
from backend.providers.mock import MockProvider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.dynamodb import DynamoDbJobStore
from backend.repositories.s3 import InMemoryObjectStore
from backend.runtime import Runtime
from backend.services.generation import GenerationService, RetryableJobError
from backend.validation import ImageValidationError, validate_image_bytes


class RetryProvider:
    def __init__(self, ambiguous=False): self.calls, self.ambiguous = 0, ambiguous
    def generate(self, request, source_bytes=None, mask_bytes=None, source_content_type="image/png"):
        self.calls += 1
        if self.ambiguous:
            raise ProviderError("TIMEOUT", "timeout", ambiguous=True)
        if self.calls == 1:
            raise ProviderError("RATE_LIMIT", "retry", retryable=True)
        return MockProvider().generate(request)


def request():
    return GenerationRequest.from_dict({"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "a studio portrait"}, 2000, 1000, 2048, 2048)


class P2BackendTests(unittest.TestCase):
    def test_dynamodb_success_transaction_expression_maps_are_exact(self):
        class Client:
            def query(self, **kwargs): return {"Items": [{"pk": {"S": "USER#u"}, "sk": {"S": "JOB#t#j"}, "user_id": {"S": "u"}, "job_id": {"S": "j"}}]}
            def transact_write_items(self, **kwargs): self.transaction = kwargs["TransactItems"]
        client = Client(); store = DynamoDbJobStore("jobs", client=client)
        store._transition_with_usage("u", "j", client.query()["Items"][0], "PROCESSING", {"provider_name":"cloudflare", "estimated_cost_microusd":123, "pricing_version":"v1", "output_object_keys":["users/u/outputs/j/0.png"]})
        job_update = client.transaction[0]["Update"]
        import re
        used_names = set(re.findall(r"#[A-Za-z_]+", job_update["UpdateExpression"] + " " + job_update["ConditionExpression"]))
        used_values = set(re.findall(r":[A-Za-z_]+", job_update["UpdateExpression"] + " " + job_update["ConditionExpression"]))
        self.assertEqual(set(job_update["ExpressionAttributeNames"]), used_names)
        self.assertEqual(set(job_update["ExpressionAttributeValues"]), used_values)
        for update in client.transaction[1:]:
            expression = update["Update"]["UpdateExpression"]
            condition = update["Update"].get("ConditionExpression", "")
            self.assertEqual(set(update["Update"].get("ExpressionAttributeNames", {})), set(re.findall(r"#[A-Za-z_]+", expression + " " + condition)))
            self.assertEqual(set(update["Update"].get("ExpressionAttributeValues", {})), set(re.findall(r":[A-Za-z_]+", expression + " " + condition)))

    def service(self, provider=None, limit=20):
        settings = Settings(max_daily_jobs=limit, max_attempts=3)
        return GenerationService(InMemoryJobStore(), InMemoryQueue(), provider or MockProvider(), InMemoryObjectStore(), settings)

    def test_concurrent_same_key_creates_one_job(self):
        service = self.service(limit=50)
        def submit(): return service.submit("user-1", request(), "same-key").job_id
        with ThreadPoolExecutor(max_workers=12) as pool:
            ids = list(pool.map(lambda _: submit(), range(24)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(service.history("user-1", 100)), 1)

    def test_quota_is_enforced(self):
        service = self.service(limit=2)
        service.submit("user-1", request(), "one")
        service.submit("user-1", request(), "two")
        with self.assertRaises(RuntimeError): service.submit("user-1", request(), "three")

    def test_premium_bedrock_is_disabled_by_default(self):
        premium = GenerationRequest.from_dict({"operation": "premium_edit", "model": "bedrock-premium", "prompt": "premium edit", "source_object_key": "users/user-1/inputs/source.png"}, 2000, 1000, 2048, 2048)
        with self.assertRaises(ProviderError): self.service().submit("user-1", premium, "premium-key")

    def test_ownership_is_enforced(self):
        service = self.service()
        job = service.submit("user-1", request(), "owner-key")
        self.assertIsNone(service.get("user-2", job.job_id))
        self.assertIsNone(service.delete("user-2", job.job_id))

    def test_image_signature_and_mime_are_validated(self):
        image = MockProvider().generate(request()).outputs[0]
        self.assertEqual(validate_image_bytes(image, "image/png", 1024, 2048, 2048), (1, 1))
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(image, "image/jpeg", 1024, 2048, 2048)

    def test_retryable_provider_failure_is_bounded(self):
        provider = RetryProvider()
        service = self.service(provider)
        job = service.submit("user-1", request(), "retry-key")
        with self.assertRaises(RetryableJobError): service.process("user-1", job.job_id)
        self.assertEqual(service.get("user-1", job.job_id).status, "RETRYING")
        finished = service.process("user-1", job.job_id)
        self.assertEqual(finished.status, "SUCCEEDED")
        self.assertEqual(provider.calls, 2)

    def test_ambiguous_provider_outcome_is_not_retried(self):
        provider = RetryProvider(ambiguous=True)
        service = self.service(provider)
        job = service.submit("user-1", request(), "ambiguous-key")
        result = service.process("user-1", job.job_id)
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.error_code, "AMBIGUOUS_PROVIDER_OUTCOME")
        self.assertEqual(provider.calls, 1)

    def test_provider_usage_and_cost_are_persisted_once(self):
        class CloudProvider:
            def generate(self, request, source_bytes=None, mask_bytes=None, source_content_type="image/png"):
                return ProviderResult("cloudflare", "flux-1-schnell", [MockProvider().generate(request).outputs[0]])
        service = self.service(CloudProvider())
        job = service.submit("user-usage", request(), "usage-key")
        first = service.process("user-usage", job.job_id)
        repeated = service.process("user-usage", job.job_id)
        self.assertEqual(first.status, "SUCCEEDED")
        self.assertIsNone(repeated)
        usage = service.store.get_usage("user-usage", 20)
        self.assertEqual(usage["completed_jobs"], 1)
        self.assertEqual(usage["estimated_cost_microusd"], estimate_cloudflare_microusd(request(), "cloudflare"))
        self.assertEqual(usage["providers"]["cloudflare"], 1)

    def test_admin_api_requires_cognito_group_and_returns_persisted_metrics(self):
        import backend.lambda_api as api
        original = api.runtime
        store = InMemoryJobStore()
        api.runtime = Runtime(Settings(), store, InMemoryQueue(), InMemoryObjectStore(), GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings()))
        try:
            event = {"httpMethod": "GET", "path": "/v1/admin/overview", "requestContext": {"authorizer": {"claims": {"sub": "user-a", "cognito:groups": "[]"}}}}
            self.assertEqual(lambda_handler(event, None)["statusCode"], 403)
            event["requestContext"]["authorizer"]["claims"]["cognito:groups"] = '["NovaMindAdmins"]'
            response = lambda_handler(event, None)
            self.assertEqual(response["statusCode"], 200)
            self.assertIn("status_counts", json.loads(response["body"]))
        finally:
            api.runtime = original

    def test_api_requires_auth_and_returns_safe_job_contract(self):
        import backend.lambda_api as api
        original = api.runtime
        api.runtime = Runtime(Settings(), InMemoryJobStore(), InMemoryQueue(), InMemoryObjectStore(), self.service())
        try:
            unauth = lambda_handler({"httpMethod": "POST", "path": "/v1/jobs", "body": json.dumps(request().__dict__), "headers": {"Idempotency-Key": "x"}}, None)
            self.assertEqual(unauth["statusCode"], 401)
            event = {"httpMethod": "POST", "path": "/v1/jobs", "body": json.dumps(request().__dict__), "headers": {"Idempotency-Key": "api-key"}, "requestContext": {"authorizer": {"claims": {"sub": "user-1"}}}}
            accepted = lambda_handler(event, None)
            self.assertEqual(accepted["statusCode"], 202)
            self.assertNotIn("prompt", accepted["body"])
        finally:
            api.runtime = original

    def test_api_history_status_download_and_delete(self):
        import backend.lambda_api as api
        original = api.runtime
        api.runtime = Runtime(Settings(), InMemoryJobStore(), InMemoryQueue(), InMemoryObjectStore(), self.service())
        claims = {"requestContext": {"authorizer": {"claims": {"sub": "user-1"}}}}
        try:
            event = {**claims, "httpMethod": "POST", "path": "/v1/jobs", "body": json.dumps(request().__dict__), "headers": {"Idempotency-Key": "route-key"}}
            accepted = lambda_handler(event, None)
            job_id = json.loads(accepted["body"])["job_id"]
            status = lambda_handler({**claims, "httpMethod": "GET", "path": f"/v1/jobs/{job_id}", "pathParameters": {"job_id": job_id}, "headers": {}}, None)
            self.assertEqual(status["statusCode"], 200)
            history = lambda_handler({**claims, "httpMethod": "GET", "path": "/v1/jobs", "queryStringParameters": {"limit": "5"}, "headers": {}}, None)
            self.assertEqual(len(json.loads(history["body"])["jobs"]), 1)
            api.runtime.service.process("user-1", job_id)
            download = lambda_handler({**claims, "httpMethod": "GET", "path": f"/v1/jobs/{job_id}/download", "pathParameters": {"job_id": job_id}, "headers": {}}, None)
            self.assertEqual(download["statusCode"], 200)
            deleted = lambda_handler({**claims, "httpMethod": "DELETE", "path": f"/v1/jobs/{job_id}", "pathParameters": {"job_id": job_id}, "headers": {}}, None)
            self.assertEqual(deleted["statusCode"], 200)
        finally:
            api.runtime = original

    def test_cloudflare_contracts_are_json_and_multipart(self):
        calls = []
        class Response:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return self.payload
        image = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x").decode()
        def fake_urlopen(req, timeout):
            calls.append((req.headers, req.data))
            return Response(json.dumps({"success": True, "result": {"image": image}}).encode())
        provider = CloudflareProvider("https://api.cloudflare.com/client/v4", "a" * 32, "token", "@cf/black-forest-labs/flux-1-schnell", "@cf/black-forest-labs/flux-2-klein-4b", live_inference_enabled=True)
        with patch("backend.providers.cloudflare.urlopen", fake_urlopen):
            provider.generate(request())
            edit = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b", "prompt": "edit", "source_object_key": "users/user-1/inputs/a.png"}, 2000, 1000, 2048, 2048)
            from PIL import Image
            source = io.BytesIO()
            Image.new("RGB", (16, 16), "blue").save(source, format="PNG")
            provider.generate(edit, source.getvalue(), source_content_type="image/png")
        self.assertIn(b'"steps": 4', calls[0][1])
        self.assertIn(b"input_image_0", calls[1][1])


if __name__ == "__main__": unittest.main()
