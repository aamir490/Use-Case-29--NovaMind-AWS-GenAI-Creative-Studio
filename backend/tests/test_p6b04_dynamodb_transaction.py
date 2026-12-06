import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import boto3
from botocore.validate import validate_parameters

from backend.domain.models import GenerationRequest, JobRecord
from backend.repositories.dynamodb import DynamoDbJobStore


class CapturingDynamoClient:
    def __init__(self):
        self.sdk = boto3.client("dynamodb", region_name="us-east-1",
                                aws_access_key_id="offline-test",
                                aws_secret_access_key="offline-test")
        self.transactions = []
        self.read_keys = []

    def transact_write_items(self, **kwargs):
        shape = self.sdk.meta.service_model.operation_model("TransactWriteItems").input_shape
        validate_parameters(kwargs, shape)
        self.transactions.append(kwargs["TransactItems"])
        return {}

    def get_item(self, **kwargs):
        self.read_keys.append(kwargs["Key"])
        return {}


class DynamoTransactionRegressionTests(unittest.TestCase):
    @staticmethod
    def request():
        return GenerationRequest.from_dict({"operation": "text_to_image", "model": "flux-1-schnell",
                                            "prompt": "A quiet mountain lake"}, 2000, 1000, 2048, 2048)

    def test_cost_reservation_transaction_is_sdk_valid_and_uses_attribute_comparison(self):
        client = CapturingDynamoClient()
        store = DynamoDbJobStore("jobs", client=client)
        job = JobRecord.create("u", self.request(), "transaction-regression")
        store.create_idempotent(job, daily_limit=3, global_daily_limit=5,
                                estimated_cost_microusd=500, global_daily_cost_limit_microusd=1000)

        update = client.transactions[0][3]["Update"]
        condition = update["ConditionExpression"]
        self.assertIn("ADD generation_count :one, reserved_cost_microusd :cost", update["UpdateExpression"])
        self.assertIn("attribute_not_exists(reserved_cost_microusd) AND :cost <= :global_cost_limit", condition)
        self.assertIn("reserved_cost_microusd <= :cost_ceiling", condition)
        self.assertEqual(update["ExpressionAttributeValues"][":global_cost_limit"]["N"], "1000")
        self.assertEqual(update["ExpressionAttributeValues"][":cost_ceiling"]["N"], "500")

    def test_first_reservation_over_limit_is_guarded_in_atomic_request(self):
        client = CapturingDynamoClient()
        store = DynamoDbJobStore("jobs", client=client)
        job = JobRecord.create("u", self.request(), "over-limit")

        store.create_idempotent(job, daily_limit=3, global_daily_limit=5,
                                estimated_cost_microusd=1001,
                                global_daily_cost_limit_microusd=1000)
        update = client.transactions[0][3]["Update"]
        self.assertIn(":cost <= :global_cost_limit", update["ConditionExpression"])
        self.assertEqual(update["ExpressionAttributeValues"][":cost_ceiling"]["N"], "0")

    def test_existing_utc_quota_reservation_remains_visible_after_ist_midnight(self):
        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                # 00:01 IST on Dec 6 is still Dec 5 in UTC.
                value = datetime(2026, 12, 5, 18, 31, tzinfo=timezone.utc)
                return value.astimezone(tz) if tz else value.replace(tzinfo=None)

        client = CapturingDynamoClient()
        store = DynamoDbJobStore("jobs", client=client)
        job = JobRecord.create("u", self.request(), "ist-transition-existing-reservation")
        with patch("backend.repositories.dynamodb.datetime", FixedDateTime):
            store.create_idempotent(job, daily_limit=20, global_daily_limit=40,
                                    estimated_cost_microusd=500, global_daily_cost_limit_microusd=100000)
            store.get_usage("u", 20)

        expected = {"pk": {"S": "USER#u"}, "sk": {"S": "QUOTA#2026-12-05"}}
        user_quota = next(action["Update"] for action in client.transactions[0]
                          if "Update" in action and action["Update"]["Key"].get("pk") == expected["pk"]
                          and action["Update"]["Key"].get("sk", {}).get("S", "").startswith("QUOTA#"))
        self.assertEqual(user_quota["Key"], expected)
        self.assertEqual(client.read_keys[1], expected)


if __name__ == "__main__":
    unittest.main()
