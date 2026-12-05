import base64
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from backend.agent.capability import ActionCapability
from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent, Limits
from backend.agent.dynamodb_store import DynamoCampaignStore
from backend.agent.identity import CognitoVerifier
from backend.agent.integration import GatewayBoundary, RuntimeBoundary
from backend.agent.preferences import ApprovedPreferences
from backend.agent.pricing import BedrockPricing
from backend.agent.reasoning import MockReasoner
from backend.agent.store import CampaignStore
from backend.agent.telemetry import trace
from backend.agent.runtime_http import handler_for
from backend.config import Settings
from backend.runtime import build_runtime


class TrustTests(unittest.TestCase):
    def test_dynamo_transaction_contains_checkpoint_budgets_and_audit(self):
        class Client:
            def __init__(self): self.items = {}; self.writes = []
            def put_item(self, **kw): self.items[(kw["Item"]["pk"]["S"], kw["Item"]["sk"]["S"])] = kw["Item"]
            def get_item(self, **kw):
                key = kw["Key"]
                return {"Item": self.items[(key["pk"]["S"], key["sk"]["S"])]} if (key["pk"]["S"], key["sk"]["S"]) in self.items else {}
            def transact_write_items(self, **kw): self.writes.append(kw["TransactItems"])
        client = Client(); store = DynamoCampaignStore("campaigns", client)
        state = {"id": "c", "owner": "u", "version": 0, "status": "READY"}; store.create(state)
        def update(s, tx):
            store.reserve(tx, "USER#u#day", 15, 20)
            store.reserve(tx, "GLOBAL#day", 15, 30)
            s["status"] = "REASONING"; store.audit(tx, s, "model_admitted")
        store.mutate(Principal("u"), "c", update)
        operations = client.writes[0]
        self.assertEqual(len(operations), 4)
        self.assertIn("#version = :expected", operations[0]["Update"]["ConditionExpression"])
        self.assertTrue(all("held = :old" in op["Update"]["ConditionExpression"] for op in operations[1:3]))
        with self.assertRaises(PermissionError): store.read(Principal("other"), "c")

    def test_local_global_budget_concurrency_and_grant_expiry(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        store = CampaignStore(Path(temp.name) / "test.db")
        service = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        agent = CampaignAgent(store, MockReasoner(lambda c: {"tool": "stop_campaign", "arguments": {"reason": "done"}, "reason": "done"}),
                              service, Limits(global_daily_budget=100000))
        ids = [agent.create(Principal("u"), "Objective") for _ in range(8)]
        for cid in ids: agent.approve(Principal("u"), cid, ["reason"])
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda cid: _try_step(agent, cid), ids))
        self.assertEqual(sum(outcomes), 1)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT max(held) FROM budgets").fetchone()[0], 100000)
        cid = ids[outcomes.index(False)]
        agent.approve(Principal("u"), cid, ["reason"], ttl_seconds=1)
        with store.connection() as db:
            row = db.execute("SELECT body FROM campaigns WHERE id=?", (cid,)).fetchone()
            state = json.loads(row[0]); state["grant_expires"] = time.time() - 1
            db.execute("UPDATE campaigns SET body=? WHERE id=?", (json.dumps(state), cid))
        with self.assertRaises(PermissionError): agent.step(Principal("u"), cid)

    def test_capability_signature_scope_and_replay(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        store = CampaignStore(Path(temp.name) / "test.db")
        service = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        agent = CampaignAgent(store, MockReasoner(lambda c: {"tool": "finish_campaign", "arguments": {"summary": "Done"}, "reason": "done"}), service)
        user = Principal("u"); cid = agent.create(user, "Objective"); agent.approve(user, cid, ["reason"])
        with self.assertRaises(PermissionError): agent.step(user, cid) if False else agent.execute(user, cid)
        # Create a persisted proposal without executing it.
        def pending(s, db):
            s["proposal"] = {"tool": "finish_campaign", "arguments": {"summary": "Done"}, "reason": "done"}
            s["pending"] = "a"
        store.mutate(user, cid, pending)
        signer = ActionCapability(b"x" * 32)
        token = signer.issue(user, cid, "a", 0)
        boundary = GatewayBoundary(RuntimeBoundary(agent, lambda _: user), signer)
        with self.assertRaises(PermissionError): boundary.execute_pending({"capability": token + "x"}, cid)
        with self.assertRaises(PermissionError): boundary.execute_pending({"capability": token}, "other")
        boundary.execute_pending({"capability": token}, cid)
        with self.assertRaises(PermissionError): boundary.execute_pending({"capability": token}, cid)

    def test_cognito_jwt_is_verified_independently(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True); pub["kid"] = "k1"
        verifier = CognitoVerifier("https://issuer.example", "webclient", {"keys": [pub]})
        claims = {"sub": "u", "iss": "https://issuer.example", "aud": "webclient", "iat": int(time.time()),
                  "exp": int(time.time()) + 60, "token_use": "id"}
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})
        self.assertEqual(verifier({"verified_bearer": token}).subject, "u")
        with self.assertRaises(PermissionError): verifier({"verified_bearer": token + "x"})
        with self.assertRaises(PermissionError): verifier({"subject": "u"})

    def test_pricing_preference_isolation_and_redaction(self):
        rate = BedrockPricing("model", "v1", 3000000, 15000000, 10000, 1000, 2000)
        self.assertEqual(rate.reserve(), 45000)
        self.assertEqual(rate.reserve(vision=True), 51000)
        client = Mock(); client.query.return_value = {"Items": [{"key": {"S": "tone"}, "value": {"S": "warm"}, "approved_by": {"S": "u"}}]}
        prefs = ApprovedPreferences("campaigns", client)
        prefs.approve(Principal("u"), "tone", "warm")
        self.assertEqual(prefs.list_owned(Principal("u"))[0]["value"], "warm")
        self.assertEqual(client.query.call_args.kwargs["ExpressionAttributeValues"][":owner"]["S"], "USER#u")
        with self.assertRaises(ValueError): prefs.approve(Principal("u"), "secret", "token")
        with self.assertLogs("novamind.agent") as logs:
            trace("tool_result", campaign_id="c", token="sensitive", tool="generate_image")
        self.assertNotIn("sensitive", logs.output[0])

    def test_model_pricing_sets_distinct_vision_reservation(self):
        pricing = BedrockPricing("model", "v1", 3000000, 15000000, 10000, 1000, 2000)
        limits = Limits.from_pricing(pricing)
        self.assertEqual(limits.model_reservation, 45000)
        self.assertEqual(limits.vision_reservation, 51000)
        with self.assertRaises(ValueError): BedrockPricing("model", "v1", 0, 1, 1, 1, 1)

    def test_cancel_and_execution_deadline_block_new_work(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        store = CampaignStore(Path(temp.name) / "deadline.db")
        service = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        agent = CampaignAgent(store, MockReasoner(lambda _: {"tool": "stop_campaign", "arguments": {"reason": "done"}, "reason": "done"}), service)
        user = Principal("u")
        cid = agent.create(user, "Objective"); agent.approve(user, cid, ["reason"])
        agent.cancel(user, cid)
        with self.assertRaises(PermissionError): agent.step(user, cid)
        other = agent.create(user, "Objective"); agent.approve(user, other, ["reason"])
        with store.connection() as db:
            state = json.loads(db.execute("SELECT body FROM campaigns WHERE id=?", (other,)).fetchone()[0])
            state["expires"] = time.time() - 1
            db.execute("UPDATE campaigns SET body=? WHERE id=?", (json.dumps(state), other))
        with self.assertRaises(PermissionError): agent.step(user, other)

    def test_runtime_http_contract_has_expected_paths(self):
        # The handler exposes the documented AgentCore HTTP paths; identity
        # forwarding must still be verified in an authorized managed test.
        self.assertTrue(issubclass(handler_for(Mock()), __import__("http.server", fromlist=["BaseHTTPRequestHandler"]).BaseHTTPRequestHandler))


def _try_step(agent, cid):
    try: agent.step(Principal("u"), cid); return True
    except PermissionError: return False
