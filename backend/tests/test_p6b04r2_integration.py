"""Full offline API to worker flow against DynamoDB Local."""
import base64
import io
import json
import os
import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError
from PIL import Image

from backend.config import Settings
from backend.providers.cloudflare import CloudflareProvider
from backend.repositories.dynamodb import DynamoDbJobStore
from backend.repositories.s3 import InMemoryObjectStore
from backend.repositories.sqs import SqsQueue
from backend.runtime import Runtime
from backend.services.generation import GenerationService
from backend.observability import exception_diagnostics


class CapturingSqs:
    def __init__(self): self.messages = []
    def send_message(self, **kwargs):
        self.messages.append(json.loads(kwargs["MessageBody"]))
        return {"MessageId": str(len(self.messages))}


class ProviderResponse:
    def __init__(self, payload): self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def read(self): return self.payload


@unittest.skipUnless(os.getenv("DYNAMODB_LOCAL_ENDPOINT"), "DynamoDB Local endpoint required")
class FullPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = boto3.client("dynamodb", endpoint_url=os.environ["DYNAMODB_LOCAL_ENDPOINT"],
                                  region_name="us-east-1", aws_access_key_id="fakeMyKeyId",
                                  aws_secret_access_key="fakeSecretAccessKey")
        cls.table = "p6b04r2-integration"
        schema = [("job_id-index", [("job_id", "HASH")]),
                  ("status-created_at-index", [("status", "HASH"), ("created_at", "RANGE")]),
                  ("status-updated_at-index", [("status", "HASH"), ("updated_at", "RANGE")])]
        cls.client.create_table(
            TableName=cls.table, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in
                                  ("pk", "sk", "job_id", "status", "created_at", "updated_at")],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": name,
                                     "KeySchema": [{"AttributeName": key, "KeyType": kind} for key, kind in keys],
                                     "Projection": {"ProjectionType": "ALL"}} for name, keys in schema])

    @classmethod
    def tearDownClass(cls): cls.client.delete_table(TableName=cls.table)

    def test_generation_and_editing_from_api_through_worker(self):
        from backend import lambda_api, worker
        store = DynamoDbJobStore(self.table, client=self.client)
        transport = CapturingSqs()
        queue = SqsQueue("http://localhost/offline-queue", client=transport)
        objects = InMemoryObjectStore()
        provider = CloudflareProvider("https://example.invalid", "offline-account", "offline-token",
                                      "@cf/black-forest-labs/flux-1-schnell",
                                      "@cf/black-forest-labs/flux-2-klein-4b", live_inference_enabled=True)
        settings = Settings(provider="cloudflare", enable_live_inference=True,
                            max_daily_jobs=3, max_global_daily_jobs=5,
                            max_global_daily_cost_microusd=100000)
        service = GenerationService(store, queue, provider, objects, settings)
        runtime = Runtime(settings, store, queue, objects, service)
        image = io.BytesIO(); Image.new("RGB", (64, 64), "blue").save(image, format="PNG")
        payload = json.dumps({"result": {"image": base64.b64encode(image.getvalue()).decode()}}).encode()
        def event(path, method="GET", body=None, key="offline", admin=True):
            claims = {"sub": "offline-admin"}
            if admin: claims["cognito:groups"] = ["NovaMindAdmins"]
            return {"httpMethod": method, "path": path, "headers": {"Idempotency-Key": key},
                    "body": json.dumps(body) if body is not None else None,
                    "requestContext": {"authorizer": {"claims": claims}}}
        def call(path, method="GET", body=None, key="offline", admin=True):
            return lambda_api.lambda_handler(event(path, method, body, key, admin), None)
        old_api, old_worker = lambda_api.runtime, worker.runtime
        lambda_api.runtime = worker.runtime = runtime
        try:
            with patch("backend.providers.cloudflare.urlopen", return_value=ProviderResponse(payload)) as cloudflare:
                gen = {"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "Offline image"}
                self.assertEqual(call("/v1/jobs", "POST", gen, "denied", admin=False)["statusCode"], 403)
                self.assertEqual(call("/v1/jobs", "POST", gen, "generate")["statusCode"], 202)
                self.assertEqual(len(transport.messages), 1)
                self.assertEqual(worker.lambda_handler({"Records": [{"messageId": "1", "body": json.dumps(transport.messages[0])}]}, None), {"batchItemFailures": []})
                upload = call("/v1/uploads", "POST", {"filename": "input.png", "content_type": "image/png", "size_bytes": len(image.getvalue())})
                self.assertEqual(upload["statusCode"], 201)
                key = json.loads(upload["body"])["key"]
                objects.objects[key] = (image.getvalue(), "image/png")
                edit = {"operation": "image_to_image", "model": "flux-2-klein-4b", "prompt": "Offline edit", "source_object_key": key}
                self.assertEqual(call("/v1/jobs", "POST", edit, "edit")["statusCode"], 202)
                self.assertEqual(worker.lambda_handler({"Records": [{"messageId": "2", "body": json.dumps(transport.messages[1])}]}, None), {"batchItemFailures": []})
                gallery = call("/v1/jobs")
                self.assertEqual(gallery["statusCode"], 200)
                jobs = json.loads(gallery["body"])["jobs"]
                self.assertEqual(len(jobs), 2)
                self.assertEqual({job["status"] for job in jobs}, {"SUCCEEDED"})
                usage = json.loads(call("/v1/usage")["body"])
                self.assertEqual(usage["completed_jobs"], 2)
                self.assertEqual(usage["daily_jobs"], 2)
                self.assertGreater(usage["estimated_cost_microusd"], 0)
                self.assertEqual(cloudflare.call_count, 2)
                self.assertEqual(len([key for key in objects.objects if "/outputs/" in key]), 2)
                overview = store.admin_overview(10)
                self.assertEqual(overview["status_counts"]["SUCCEEDED"], 2)
                self.assertEqual(overview["status_counts"]["QUEUED"], 0)
                self.assertEqual(overview["status_counts"]["PROCESSING"], 0)
                self.assertEqual(overview["usage"]["providers"]["cloudflare"], 2)
                self.assertEqual(call("/v1/jobs", "POST", gen, "generate")["statusCode"], 202)
                self.assertEqual(len(transport.messages), 2)
                deleted = service.delete("offline-admin", store.list_owned("offline-admin", 10)[0].job_id)
                self.assertIsNotNone(deleted)
                self.assertEqual(len(json.loads(call("/v1/jobs")["body"])["jobs"]), 1)
                self.assertEqual(call("/v1/jobs", "POST", gen, "retry-path")["statusCode"], 202)
                message = transport.messages[-1]
                primary = {key: message[key] for key in ("pk", "sk")}
                self.assertIsNotNone(store.claim("offline-admin", message["job_id"], 3, primary))
                self.assertIsNone(store.claim("offline-admin", message["job_id"], 3, primary))
                self.assertIsNotNone(store.transition("offline-admin", message["job_id"], "PROCESSING", "FAILED"))
                self.assertIsNotNone(store.transition("offline-admin", message["job_id"], "FAILED", "RETRYING"))
                self.assertIsNotNone(store.claim("offline-admin", message["job_id"], 3, primary))
                self.assertIsNotNone(store.transition("offline-admin", message["job_id"], "PROCESSING", "CANCELLED"))
                counts = store.admin_overview(10)["status_counts"]
                self.assertEqual({status: counts[status] for status in ("QUEUED", "PROCESSING", "RETRYING", "FAILED")},
                                 {status: 0 for status in ("QUEUED", "PROCESSING", "RETRYING", "FAILED")})
                self.assertEqual(counts["CANCELLED"], 1)
        finally:
            lambda_api.runtime, worker.runtime = old_api, old_worker


class SanitizedDiagnosticsTests(unittest.TestCase):
    def test_owned_read_uses_consistent_base_table_when_index_is_stale(self):
        class StaleIndexClient:
            def __init__(self): self.calls = []
            def query(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs.get("IndexName"): return {"Items": []}
                return {"Items": [{"pk": {"S": "USER#offline"}, "sk": {"S": "JOB#now#id"},
                                   "user_id": {"S": "offline"}, "job_id": {"S": "id"}}]}
        client = StaleIndexClient()
        item = DynamoDbJobStore("jobs", client=client)._get_item("offline", "id")
        self.assertEqual(item["job_id"]["S"], "id")
        self.assertTrue(client.calls[0]["ConsistentRead"])
        self.assertNotIn("IndexName", client.calls[0])

    def test_aws_code_operation_and_relative_source_without_message(self):
        try:
            raise ClientError({"Error": {"Code": "AccessDeniedException",
                                         "Message": "private prompt and token"}}, "TransactWriteItems")
        except ClientError as exc:
            fields = exception_diagnostics(exc)
        self.assertEqual(fields["aws_service_code"], "AccessDeniedException")
        self.assertEqual(fields["aws_operation"], "TransactWriteItems")
        self.assertTrue(fields["source_location"].startswith("backend/tests/"))
        self.assertNotIn("private", json.dumps(fields))
        self.assertNotIn("E:\\", json.dumps(fields))
