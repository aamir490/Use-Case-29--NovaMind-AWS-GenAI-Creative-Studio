import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend.agent.approvals import CampaignApprovalService
from backend.agent.campaign_control import CampaignControl, public_campaign
from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent
from backend.agent.dynamodb_store import DynamoCampaignStore
from backend.agent.store import CampaignStore


class CampaignControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = CampaignStore(Path(tmp.name) / "campaign.sqlite")
        self.generation = Mock()
        self.control = CampaignControl(self.store, self.generation)
        self.user = Principal("owner")
        self.state = self.control.create(self.user, "Launch a campaign", "create-key-01")
        self.cid = self.state["id"]
        self.approvals = CampaignApprovalService(self.store)

    def approve(self, key="approve-key-01", version=0):
        return self.approvals.approve(self.user, self.cid, expected_plan_version=version,
            max_budget=500000, expires_at=int(time.time()) + 60, idempotency_key=key)

    def test_create_is_idempotent_and_does_not_invoke_provider(self):
        duplicate = self.control.create(self.user, "Launch a campaign", "create-key-01")
        self.assertEqual(duplicate["id"], self.cid)
        self.assertFalse(duplicate["execution_enabled"])
        self.assertIsNone(duplicate["plan"])
        with self.assertRaisesRegex(ValueError, "IDEMPOTENCY_CONFLICT"):
            self.control.create(self.user, "Different campaign", "create-key-01")
        self.generation.assert_not_called()

    def test_cross_user_read_and_cancel_denied(self):
        other = Principal("intruder")
        with self.assertRaises(PermissionError): self.control.read(other, self.cid)
        with self.assertRaises(PermissionError): self.control.change(other, self.cid, "cancel", {})
        self.assertEqual(self.control.read(self.user, self.cid)["status"], "READY")

    def test_planning_only_and_internal_approval_denied(self):
        approval = self.approve()
        self.assertEqual(approval["tools"], ["reason"])
        with self.assertRaises(PermissionError): self.control.agent.approve(self.user, self.cid, ["generate_image"])
        def attempt(s, tx): self.control.agent._admit(s, tx, "generate_image", 1)
        with self.assertRaises(PermissionError): self.store.mutate(self.user, self.cid, attempt)
        state = public_campaign(self.control.read(self.user, self.cid))
        self.assertNotIn("owner", state)
        self.assertNotIn("idempotency_key", state["approval"])
        self.assertNotIn("fingerprint", state["approval"])

    def test_revision_stops_for_new_human_approval(self):
        self.approve()
        reasoner = Mock()
        reasoner.decide.return_value = {"tool":"revise_plan", "arguments":{"goal":"Launch", "tasks":[{"objective":"Hero image", "success_criterion":"Product visible"}]}, "reason":"Plan first"}
        agent = CampaignAgent(self.store, reasoner, self.generation)
        state = agent.run(self.user, self.cid)
        self.assertEqual(state["plan_version"], 1)
        self.assertEqual(state["grant"], [])
        self.assertEqual(state["approval"]["status"], "STALE")
        reasoner.decide.assert_called_once()
        with self.assertRaisesRegex(ValueError, "APPROVAL_REPLAY"):
            self.approve(version=1)
        self.assertEqual(set(self.approve(key="approve-key-02", version=1)["tools"]), {"reason", "generate_image", "evaluate_visual"})

    def test_clarification_invalidates_previous_approval(self):
        self.approve()
        def clarify(s, tx): s["status"] = "CLARIFYING"
        self.store.mutate(self.user, self.cid, clarify)
        updated = self.control.change(self.user, self.cid, "answer", {"answer":"Blue packaging"})
        self.assertEqual(updated["plan_version"], 1)
        self.assertEqual(updated["approval"]["status"], "STALE")
        self.assertEqual(self.control.read(self.user, self.cid)["grant"], [])

    def test_cancellation_revokes_and_never_executes(self):
        self.approve()
        state = self.control.change(self.user, self.cid, "cancel", {})
        self.assertEqual(state["status"], "CANCELLED")
        self.assertEqual(state["approval"]["status"], "CANCELLED")
        self.assertEqual(self.control.change(self.user, self.cid, "cancel", {})["status"], "CANCELLED")
        self.generation.assert_not_called()

    def test_create_quota_transaction_has_distinct_user_global_keys(self):
        ddb = Mock()
        store = DynamoCampaignStore("offline", ddb)
        store.create(self.control.read(self.user, self.cid))
        ops = ddb.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(ops), 3)
        self.assertEqual(ops[0]["Put"]["ConditionExpression"], "attribute_not_exists(pk)")
        self.assertNotEqual(ops[1]["Update"]["Key"], ops[2]["Update"]["Key"])
        self.assertEqual(ops[1]["Update"]["ExpressionAttributeValues"][":limit"]["N"], "3")
        self.assertEqual(ops[2]["Update"]["ExpressionAttributeValues"][":limit"]["N"], "20")

    def test_api_gate_uses_verified_identity_and_admin_group(self):
        from backend import lambda_api
        from backend.config import Settings
        event = {"httpMethod":"POST", "path":"/v1/campaigns", "headers":{"Idempotency-Key":"api-create-01"},
            "body":json.dumps({"objective":"Launch another campaign"}),
            "requestContext":{"authorizer":{"claims":{"sub":"owner","cognito:groups":"NovaMindAdmins"}}}}
        with patch.object(lambda_api, "runtime") as runtime, patch.object(lambda_api, "_campaign_approval_service", return_value=self.approvals):
            runtime.settings = Settings()
            runtime.service = self.generation
            with patch.dict("os.environ", {"ENABLE_CAMPAIGN_CONTROL":"false"}):
                self.assertEqual(lambda_api._handle_event(event, None)["statusCode"], 403)
            with patch.dict("os.environ", {"ENABLE_CAMPAIGN_CONTROL":"true"}):
                result = lambda_api._handle_event(event, None)
                self.assertEqual(result["statusCode"], 201)
                self.assertFalse(json.loads(result["body"])["campaign"]["execution_enabled"])
                event["requestContext"]["authorizer"]["claims"]["cognito:groups"] = "OtherGroup"
                self.assertEqual(lambda_api._handle_event(event, None)["statusCode"], 403)
                event["requestContext"] = {}
                self.assertEqual(lambda_api._handle_event(event, None)["statusCode"], 401)

if __name__ == "__main__": unittest.main()
