import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from urllib.error import HTTPError
from unittest.mock import patch

from backend.config import Settings
from backend.domain.models import GenerationRequest, JobRecord
from backend.providers.base import ProviderError
from backend.providers.cloudflare import CloudflareProvider
from backend.providers.mock import MockProvider
from backend.repositories.dynamodb import DynamoDbJobStore, QuotaExceeded
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore
from backend.runtime import build_runtime
from backend.services.generation import GenerationService


def image_request():
    return GenerationRequest.from_dict({"operation": "text_to_image", "model": "flux-1-schnell", "prompt": "test image"}, 2000, 1000, 2048, 2048)


class HighRemediationTests(unittest.TestCase):
    def test_h1_reconcile_transition_compares_snapshot_updated_at(self):
        store = InMemoryJobStore(); job = JobRecord.create("u", image_request(), "k")
        store.create_idempotent(job, 20)
        snapshot = store.stale({"QUEUED"}, "9999-01-01T00:00:00Z", 10)[0]
        stale_version = snapshot.updated_at
        store.claim("u", job.job_id, 3)
        store.get_owned("u", job.job_id).updated_at = "9999-01-01T00:00:00Z"
        result = store.transition("u", job.job_id, "PROCESSING", "FAILED", expected_updated_at=stale_version)
        self.assertIsNone(result)
        self.assertEqual(store.get_owned("u", job.job_id).status, "PROCESSING")

    def test_h1_dynamo_stale_uses_updated_at_index(self):
        class Client:
            def query(self, **kwargs): self.query_args = kwargs; return {"Items": []}
        client = Client(); DynamoDbJobStore("jobs", client=client).stale({"PROCESSING"}, "2026-01-01T00:00:00Z", 5)
        self.assertEqual(client.query_args["IndexName"], "status-updated_at-index")
        self.assertEqual(client.query_args["ExpressionAttributeNames"]["#updated"], "updated_at")

    def test_h1_dynamo_transition_uses_snapshot_timestamp_condition(self):
        class Client:
            def query(self, **kwargs): return {"Items": [item]}
            def transact_write_items(self, **kwargs): self.tx = kwargs["TransactItems"]
        job = JobRecord.create("u", image_request(), "k"); item = DynamoDbJobStore("jobs", client=object())._item(job)
        client = Client(); store = DynamoDbJobStore("jobs", client=client)
        store.transition("u", job.job_id, "PROCESSING", "FAILED", expected_updated_at=job.updated_at)
        self.assertIn("updated_at = :expected_updated", client.tx[0]["Update"]["ConditionExpression"])
        self.assertEqual(client.tx[0]["Update"]["ExpressionAttributeValues"][":expected_updated"]["S"], job.updated_at)

    def test_h2_queue_message_contains_direct_table_key_and_claim_skips_gsi(self):
        from backend.repositories.sqs import SqsQueue
        class SendClient:
            def send_message(self, **kw): self.body = json.loads(kw["MessageBody"])
        send = SendClient()
        job = JobRecord.create("u", image_request(), "k")
        SqsQueue("queue", client=send).publish(job)
        self.assertEqual(send.body["pk"], "USER#u")
        self.assertEqual(send.body["sk"], f"JOB#{job.created_at}#{job.job_id}")
        class ClaimClient:
            def query(self, **kwargs): raise AssertionError("claim must not query the eventual GSI")
            def get_item(self, **kwargs):
                self.key = kwargs["Key"]
                return {"Item": self.item}
            def transact_write_items(self, **kwargs):
                self.condition = kwargs["TransactItems"][0]["Update"]["ConditionExpression"]
                self.item = dict(self.item, status={"S": "PROCESSING"}, attempts={"N": "1"}, status_counted={"BOOL": True})
                self.asserted_counter = len(kwargs["TransactItems"]) == 3
        client = ClaimClient(); store = DynamoDbJobStore("jobs", client=client)
        client.item = store._item(job)
        self.assertEqual(store.claim("u", job.job_id, 3, send.body).status, "PROCESSING")
        self.assertEqual(client.key["sk"]["S"], send.body["sk"])
        self.assertTrue(client.asserted_counter)

    def test_h2_legacy_message_claim_uses_strong_table_query(self):
        job = JobRecord.create("u", image_request(), "legacy")
        item = DynamoDbJobStore("jobs", client=object())._item(job)
        class Client:
            def query(self, **kwargs):
                self.kwargs = kwargs
                return {"Items": [self.item]}
            def get_item(self, **kwargs):
                self.consistent_read = kwargs["ConsistentRead"]
                return {"Item": self.item}
            def transact_write_items(self, **kwargs):
                self.item = dict(self.item, status={"S": "PROCESSING"}, attempts={"N": "1"}, status_counted={"BOOL": True})
                self.asserted_counter = len(kwargs["TransactItems"]) == 3
        client = Client(); client.item = item
        result = DynamoDbJobStore("jobs", client=client).claim("u", job.job_id, 3)
        self.assertEqual(result.status, "PROCESSING")
        self.assertTrue(client.kwargs["ConsistentRead"])
        self.assertTrue(client.consistent_read)
        self.assertTrue(client.asserted_counter)
        self.assertNotIn("IndexName", client.kwargs)

    def test_h3_active_delete_does_not_delete_assets(self):
        store = InMemoryJobStore(); queue = InMemoryQueue(); objects = InMemoryObjectStore()
        service = GenerationService(store, queue, MockProvider(), objects, Settings())
        job = service.submit("u", image_request(), "delete-active")
        key = "users/u/inputs/shared.png"; objects.objects[key] = (b"private", "image/png")
        edit_request = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b", "prompt": "edit", "source_object_key": key}, 2000, 1000, 2048, 2048)
        job = service.submit("u", edit_request, "delete-active-edit")
        with self.assertRaises(ValueError): service.delete("u", job.job_id)
        self.assertEqual(objects.get_bytes(key, "u")[0], b"private")

    def test_h3_dynamo_delete_transaction_guards_terminal_state(self):
        class Client:
            def query(self, **kwargs): return {"Items": [self.item]}
            def transact_write_items(self, **kwargs):
                self.tx = kwargs["TransactItems"]
                if "Update" in self.tx[0]:
                    self.item = dict(self.item); self.item["status"] = {"S": "DELETING"}
        job = JobRecord.create("u", image_request(), "k"); job.status = "SUCCEEDED"
        item = DynamoDbJobStore("jobs", client=object())._item(job)
        client = Client(); client.item = item; store = DynamoDbJobStore("jobs", client=client)
        store.delete_owned("u", job.job_id)
        self.assertIn("#status = :expected", client.tx[0]["Update"]["ConditionExpression"])
        store.finalize_delete("u", job.job_id)
        self.assertEqual(len(client.tx), 1)
        self.assertIn("#status = :deleting", client.tx[0]["Delete"]["ConditionExpression"])

    def test_h3_terminal_delete_preserves_reusable_input_asset(self):
        store = InMemoryJobStore(); objects = InMemoryObjectStore(); key = "users/u/inputs/shared.png"
        objects.objects[key] = (b"shared", "image/png")
        edit = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b", "prompt": "edit", "source_object_key": key}, 2000, 1000, 2048, 2048)
        service = GenerationService(store, InMemoryQueue(), MockProvider(), objects, Settings())
        job = service.submit("u", edit, "terminal-delete")
        store.transition("u", job.job_id, "QUEUED", "FAILED")
        self.assertIsNotNone(service.delete("u", job.job_id))
        self.assertEqual(objects.get_bytes(key, "u")[0], b"shared")

    def test_h3_s3_failure_keeps_deleting_job_for_safe_cleanup_retry(self):
        class FailingOnceObjects(InMemoryObjectStore):
            failed = False
            def delete_keys(self, keys, user_id):
                if not self.failed:
                    self.failed = True
                    raise RuntimeError("simulated delete failure")
                super().delete_keys(keys, user_id)
        store = InMemoryJobStore(); objects = FailingOnceObjects()
        service = GenerationService(store, InMemoryQueue(), MockProvider(), objects, Settings())
        job = service.submit("u", image_request(), "delete-retry")
        output = "users/u/outputs/example.png"; objects.objects[output] = (b"img", "image/png")
        store.transition("u", job.job_id, "QUEUED", "SUCCEEDED", output_object_keys=[output])
        with self.assertRaisesRegex(RuntimeError, "retry deletion"):
            service.delete("u", job.job_id)
        self.assertEqual(store.get_owned("u", job.job_id).status, "DELETING")
        self.assertIsNotNone(service.delete("u", job.job_id))
        self.assertIsNone(store.get_owned("u", job.job_id))
        self.assertNotIn(output, objects.objects)

    def test_h4_cloudflare_5xx_is_ambiguous_and_not_retryable(self):
        provider = CloudflareProvider("https://api.cloudflare.com", "a" * 32, "token", "text", "edit", live_inference_enabled=True)
        error = HTTPError("https://api.cloudflare.com", 503, "unavailable", {}, None)
        with patch("backend.providers.cloudflare.urlopen", side_effect=error):
            with self.assertRaises(ProviderError) as caught: provider.generate(image_request())
        self.assertTrue(caught.exception.ambiguous)
        self.assertFalse(caught.exception.retryable)

    def test_h4_ambiguous_5xx_fails_job_without_second_provider_call(self):
        provider = CloudflareProvider("https://api.cloudflare.com", "a" * 32, "token", "text", "edit", live_inference_enabled=True)
        error = HTTPError("https://api.cloudflare.com", 503, "unavailable", {}, None)
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), provider, InMemoryObjectStore(), Settings(provider="cloudflare", enable_live_inference=True))
        job = service.submit("u", image_request(), "503-ambiguous")
        with patch("backend.providers.cloudflare.urlopen", side_effect=error) as call:
            result = service.process("u", job.job_id)
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.error_code, "AMBIGUOUS_PROVIDER_OUTCOME")
        self.assertEqual(result.provider_attempts[-1]["outcome"], "AMBIGUOUS")
        self.assertEqual(call.call_count, 1)

    def test_h5_global_admission_is_atomic_under_competing_users(self):
        store = InMemoryJobStore(); settings = Settings(provider="cloudflare", enable_live_inference=True, max_global_daily_jobs=1, max_global_daily_cost_microusd=10_000_000)
        service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), settings)
        service.submit("u1", image_request(), "a")
        with self.assertRaises(QuotaExceeded): service.submit("u2", image_request(), "b")
        self.assertEqual(len(store.jobs), 1)

    def test_h5_concurrent_users_cannot_exceed_global_cap(self):
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings(max_global_daily_jobs=3))
        def submit(i):
            try:
                service.submit(f"u{i}", image_request(), f"key-{i}")
                return True
            except QuotaExceeded:
                return False
        with ThreadPoolExecutor(max_workers=12) as pool:
            accepted = list(pool.map(submit, range(24)))
        self.assertEqual(sum(accepted), 3)
        self.assertEqual(len(store.jobs), 3)

    def test_h5_global_estimated_cost_ceiling_rejects_admission(self):
        store = InMemoryJobStore(); service = GenerationService(store, InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings(provider="cloudflare", enable_live_inference=True, max_global_daily_cost_microusd=0))
        with self.assertRaises(QuotaExceeded): service.submit("u", image_request(), "cost-cap")

    def test_h5_paid_bedrock_is_blocked_without_positive_cost_reservation(self):
        premium = GenerationRequest.from_dict({"operation": "premium_edit", "model": "bedrock-premium", "prompt": "edit", "source_object_key": "users/u/inputs/a.png"}, 2000, 1000, 2048, 2048)
        service = GenerationService(InMemoryJobStore(), InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings(provider="bedrock", enable_live_inference=True, enable_premium_bedrock=True, bedrock_estimated_cost_microusd=0))
        with self.assertRaisesRegex(ProviderError, "no configured cost estimate"):
            service.submit("u", premium, "no-bedrock-price")

    def test_h5_durable_global_cost_reservation_has_first_write_ceiling(self):
        class Client:
            def transact_write_items(self, **kwargs): self.tx = kwargs["TransactItems"]
        job = JobRecord.create("u", image_request(), "k"); client = Client()
        DynamoDbJobStore("jobs", client=client).create_idempotent(job, 20, 1000, 500, 1000)
        global_update = client.tx[3]["Update"]
        self.assertIn("attribute_not_exists(reserved_cost_microusd) AND :cost <= :global_cost_limit", global_update["ConditionExpression"])
        self.assertIn(":global_cost_limit", global_update["ExpressionAttributeValues"])
        self.assertEqual(global_update["ExpressionAttributeValues"][":cost_ceiling"]["N"], "500")

    def test_h6_cloudflare_rejects_premium_even_when_bedrock_flag_is_set(self):
        premium = GenerationRequest.from_dict({"operation": "premium_edit", "model": "bedrock-premium", "prompt": "edit", "source_object_key": "users/u/inputs/a.png"}, 2000, 1000, 2048, 2048)
        service = GenerationService(InMemoryJobStore(), InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings(provider="cloudflare", enable_live_inference=True, enable_premium_bedrock=True))
        with self.assertRaises(ProviderError): service.submit("u", premium, "unsupported")

    def test_h6_bedrock_rejects_flux_operation(self):
        service = GenerationService(InMemoryJobStore(), InMemoryQueue(), MockProvider(), InMemoryObjectStore(), Settings(provider="bedrock", enable_live_inference=True, enable_premium_bedrock=True))
        with self.assertRaises(ProviderError): service.submit("u", image_request(), "unsupported-flux")

    def test_h7_durable_mode_fails_closed_when_config_is_partial(self):
        settings = Settings(storage_mode="durable", job_table_name="table", job_queue_url="", asset_bucket_name="bucket")
        with self.assertRaisesRegex(ValueError, "Durable storage requires"):
            build_runtime(settings)

    def test_h7_memory_mode_rejects_partial_cloud_configuration(self):
        settings = Settings(storage_mode="memory", job_table_name="table")
        with self.assertRaisesRegex(ValueError, "Invalid or incomplete"):
            build_runtime(settings)


if __name__ == "__main__": unittest.main()
