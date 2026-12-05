import json
import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import ParamValidationError
from botocore.stub import Stubber
from botocore.validate import validate_parameters

from backend.config import Settings
from backend.providers.mock import MockProvider
from backend.repositories.dynamodb import DynamoDbJobStore
from backend.repositories.memory import InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore
from backend.runtime import Runtime
from backend.services.generation import GenerationService


TABLE = "novamind-image-dev-jobs"
USER_ID = "gallery-user"


def query_params(prefix):
    return {
        "TableName": TABLE,
        "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ExpressionAttributeValues": {
            ":pk": {"S": f"USER#{USER_ID}"},
            ":prefix": prefix,
        },
        "ScanIndexForward": False,
        "Limit": 100,
    }


def dynamodb_job(job_id="job-gallery-1"):
    return {
        "pk": {"S": f"USER#{USER_ID}"},
        "sk": {"S": "JOB#2026-12-05T00:00:00Z#" + job_id},
        "job_id": {"S": job_id},
        "user_id": {"S": USER_ID},
        "status": {"S": "SUCCEEDED"},
        "created_at": {"S": "2026-12-05T00:00:00Z"},
        "updated_at": {"S": "2026-12-05T00:00:01Z"},
        "operation": {"S": "text_to_image"},
        "model": {"S": "flux-1-schnell"},
        "prompt": {"S": "A quiet mountain lake"},
        "metadata": {"S": "{}"},
        "request_fingerprint": {"S": "fingerprint"},
        "idempotency_key_hash": {"S": "idempotency-hash"},
        "attempts": {"N": "1"},
        "output_object_keys": {"L": []},
        "provider_attempts": {"S": "[]"},
    }


class DynamoDbGallerySdkTests(unittest.TestCase):
    def setUp(self):
        self.client = boto3.client(
            "dynamodb",
            region_name="us-east-1",
            aws_access_key_id="offline-test",
            aws_secret_access_key="offline-test",
        )
        self.store = DynamoDbJobStore(TABLE, client=self.client)

    def api_event(self):
        return {
            "httpMethod": "GET",
            "path": "/v1/jobs",
            "queryStringParameters": {"limit": "100"},
            "headers": {},
            "requestContext": {"authorizer": {"claims": {"sub": USER_ID}}},
        }

    def test_botocore_rejects_the_original_untyped_prefix(self):
        operation = self.client.meta.service_model.operation_model("Query")
        with self.assertRaises(ParamValidationError):
            validate_parameters(query_params("JOB#"), operation.input_shape)

    def test_empty_gallery_uses_sdk_valid_attribute_values(self):
        expected = query_params({"S": "JOB#"})
        with Stubber(self.client) as stubber:
            stubber.add_response("query", {"Items": []}, expected_params=expected)
            self.assertEqual(self.store.list_owned(USER_ID, 100), [])

    def test_populated_gallery_decodes_sdk_validated_items(self):
        expected = query_params({"S": "JOB#"})
        with Stubber(self.client) as stubber:
            stubber.add_response("query", {"Items": [dynamodb_job()]}, expected_params=expected)
            jobs = self.store.list_owned(USER_ID, 100)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].job_id, "job-gallery-1")
        self.assertEqual(jobs[0].request.prompt, "A quiet mountain lake")

    def test_gallery_api_returns_empty_and_populated_results(self):
        import backend.lambda_api as api

        original = api.runtime
        settings = Settings(storage_mode="memory")
        queue, objects = InMemoryQueue(), InMemoryObjectStore()
        service = GenerationService(self.store, queue, MockProvider(), objects, settings)
        api.runtime = Runtime(settings, self.store, queue, objects, service)
        try:
            with Stubber(self.client) as stubber:
                stubber.add_response("query", {"Items": []}, expected_params=query_params({"S": "JOB#"}))
                empty = api.lambda_handler(self.api_event(), None)
            self.assertEqual(empty["statusCode"], 200)
            self.assertEqual(json.loads(empty["body"])["jobs"], [])

            with Stubber(self.client) as stubber:
                stubber.add_response("query", {"Items": [dynamodb_job()]}, expected_params=query_params({"S": "JOB#"}))
                populated = api.lambda_handler(self.api_event(), None)
            self.assertEqual(populated["statusCode"], 200)
            self.assertEqual(json.loads(populated["body"])["jobs"][0]["job_id"], "job-gallery-1")
        finally:
            api.runtime = original

    def test_internal_error_logs_route_and_class_without_message(self):
        import backend.lambda_api as api

        class BrokenStore:
            def list_owned(self, user_id, limit):
                raise RuntimeError("secret prompt and user data")

        original = api.runtime
        settings = Settings(storage_mode="memory")
        queue, objects = InMemoryQueue(), InMemoryObjectStore()
        store = BrokenStore()
        api.runtime = Runtime(settings, store, queue, objects, GenerationService(store, queue, MockProvider(), objects, settings))
        try:
            with self.assertLogs("novamind", level="INFO") as captured:
                response = api.lambda_handler(self.api_event(), None)
        finally:
            api.runtime = original
        errors = [
            json.loads(line.split(":", 2)[2])
            for line in captured.output
            if '"event":"api_internal_error"' in line
        ]
        self.assertEqual(response["statusCode"], 500)
        self.assertEqual(errors[0]["exception_class"], "RuntimeError")
        self.assertEqual(errors[0]["operation"], "gallery_list")
        self.assertNotIn("secret prompt and user data", "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()
