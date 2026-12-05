import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.agent.approvals import CampaignApprovalService
from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent, Limits
from backend.agent.reasoning import MockReasoner
from backend.agent.store import CampaignStore
from backend.config import Settings
from backend.runtime import build_runtime


class ApprovalApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = CampaignStore(Path(temp.name) / "campaign.db")
        self.service = CampaignApprovalService(self.store, 500000)
        generation = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        self.agent = CampaignAgent(self.store, MockReasoner(lambda _: {}), generation,
                                   Limits(budget=500000))
        self.user = Principal("cognito-user")
        self.cid = self.agent.create(self.user, "Launch a sustainable cabin")

    def test_approval_is_bound_owned_and_replay_protected(self):
        grant = self.service.approve(self.user, self.cid, expected_plan_version=0,
            max_budget=200000, expires_at=int(time.time()) + 300, idempotency_key="approve-0001")
        self.assertEqual(grant["user"], "cognito-user")
        self.assertEqual(grant["campaign_id"], self.cid)
        self.assertEqual(grant["plan_version"], 0)
        self.assertEqual(grant["max_budget"], 200000)
        with self.assertRaisesRegex(ValueError, "APPROVAL_REPLAY"):
            self.service.approve(self.user, self.cid, expected_plan_version=0, max_budget=200000,
                expires_at=grant["expires_at"], idempotency_key="approve-0001")
        with self.assertRaises(PermissionError):
            self.service.approve(Principal("intruder"), self.cid, expected_plan_version=0, max_budget=2,
                expires_at=int(time.time()) + 300, idempotency_key="approve-0002")

    def test_stale_budget_expiry_rejection_and_plan_change(self):
        with self.assertRaisesRegex(ValueError, "STALE_PLAN"):
            self.service.approve(self.user, self.cid, expected_plan_version=2, max_budget=100,
                expires_at=int(time.time()) + 300, idempotency_key="approve-0010")
        with self.assertRaises(ValueError):
            self.service.approve(self.user, self.cid, expected_plan_version=0, max_budget=500001,
                expires_at=int(time.time()) + 300, idempotency_key="approve-0011")
        with self.assertRaises(ValueError):
            self.service.approve(self.user, self.cid, expected_plan_version=0, max_budget=100,
                expires_at=int(time.time()) - 1, idempotency_key="approve-0012")
        self.service.approve(self.user, self.cid, expected_plan_version=0, max_budget=200000,
            expires_at=int(time.time()) + 300, idempotency_key="approve-0013")
        self.service.reject(self.user, self.cid, expected_plan_version=0)
        with self.assertRaises(ValueError):
            self.service.reject(self.user, self.cid, expected_plan_version=0)

    def test_api_routes_use_cognito_claim_not_body_identity(self):
        from backend import lambda_api
        class SettingsStub:
            cors_allowed_origins=""; environment="prod"; allow_dev_anonymous=False; require_auth=True
            max_json_body_bytes=4096
        event={"httpMethod":"POST","path":f"/v1/campaigns/{self.cid}/approve",
            "pathParameters":{"campaign_id":self.cid},"headers":{"Idempotency-Key":"api-key-0001"},
            "body":json.dumps({"user_id":"attacker","expected_plan_version":0,
                "max_budget_micro_usd":10000,"expires_at":int(time.time())+300}),
            "requestContext":{"authorizer":{"jwt":{"claims":{"sub":"cognito-user"}}}}}
        with patch.dict("os.environ", {"ENABLE_CAMPAIGN_CONTROL": "true"}), patch.object(lambda_api,"runtime") as runtime, patch.object(lambda_api,"_campaign_approval_service",return_value=self.service):
            runtime.settings=SettingsStub()
            response=lambda_api._handle_event(event,None)
        self.assertEqual(response["statusCode"],200)
        body=json.loads(response["body"])
        self.assertEqual(body["approval"]["user"],"cognito-user")
        event["requestContext"]={"authorizer":{}}
        self.assertEqual(lambda_api._handle_event(event,None)["statusCode"],401)


if __name__ == "__main__": unittest.main()
