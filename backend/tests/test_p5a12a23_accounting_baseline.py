import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from backend.agent.store import CampaignStore
from backend.agent.dynamodb_store import DynamoCampaignStore
from backend.agent.contracts import Principal
from backend.agent.vision_accounting import reservation, settle
from backend.agent.pricing import BedrockPricing
from backend.agent.vision import BedrockVision, VisionConfig
from backend.agent.fixed_baseline import FixedCreativePolicy, evaluation_objective


class AccountingAndBaselineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = CampaignStore(Path(tmp.name) / "campaign.sqlite")
        self.user = Principal("owner")
        self.vision = BedrockVision(VisionConfig("test-model"))
        self.pricing = BedrockPricing("test-model", "offline-fixture", 1000000, 2000000, 1000, 768, 1000)
        self.keys = ["USER#owner2026-12-04", "GLOBAL#2026-12-04"]
        self.charge = reservation(self.pricing, self.vision, 4000, self.keys)
        self.store.create({"id":"c", "owner":"owner", "version":0, "held":4000, "pending":"a",
                           "action":{"vision_charge":self.charge}})
        self.store.mutate(self.user, "c", lambda s, tx: [self.store.reserve(tx, k, 4000, 10000) for k in self.keys])

    def balances(self):
        with self.store.connection() as db:
            return [db.execute("SELECT held FROM budgets WHERE id=?", (key,)).fetchone()[0] for key in self.keys]

    def apply(self, usage):
        return self.store.mutate(self.user, "c", lambda s, tx: settle(self.store, tx, s, s["action"],
               {"model":"test-model", "usage":usage}))

    def test_atomic_settlement_and_replay(self):
        self.assertFalse(self.apply({"input_tokens":100, "output_tokens":20}))
        self.assertEqual(self.balances(), [140,140])
        self.assertEqual(self.store.read(self.user,"c")["held"],140)
        with self.assertRaises(PermissionError): self.apply({"input_tokens":100,"output_tokens":20})
        self.assertEqual(self.balances(),[140,140])

    def test_missing_usage_retains_reservation(self):
        with self.assertRaises(ValueError): self.apply(None)
        self.assertEqual(self.balances(),[4000,4000])
        self.assertEqual(self.store.read(self.user,"c")["held"],4000)

    def test_overrun_records_actual_and_signals_stop(self):
        self.assertTrue(self.apply({"input_tokens":5000,"output_tokens":0}))
        self.assertEqual(self.balances(),[5000,5000])
        self.assertEqual(self.store.read(self.user,"c")["held"],5000)

    def test_no_reviewed_pricing_denied(self):
        with self.assertRaises(PermissionError): reservation(None,self.vision,4000,self.keys)
        with self.assertRaises(PermissionError): reservation(self.pricing,self.vision,1,self.keys)

    def test_ddb_settlement_stages_conditional_balance_change(self):
        client = Mock(); client.get_item.return_value={"Item":{"held":{"N":"4000"}}}
        store=DynamoCampaignStore("offline",client); tx=store.Transaction(store)
        store.settle(tx,self.keys[0],4000,140)
        self.assertEqual(tx.budgets[self.keys[0]],(4000,140))
        with self.assertRaises(ValueError): store.settle(tx,self.keys[0],4000,140)

    def test_baseline_two_assets_no_refinement(self):
        assets=[{"tool":"generate_image","arguments":{"prompt":"A","width":512,"height":512}},
                {"tool":"edit_reference_image","arguments":{"prompt":"B","width":512,"height":512,"reference_asset_id":"ref"}}]
        policy=FixedCreativePolicy(assets); obs=[]
        def choose(): return policy.decide({"observations":obs})
        self.assertEqual(choose()["tool"],"generate_image")
        obs.extend([{"tool":"generate_image","result":{"job_id":"j1","status":"QUEUED"}},
                    {"job":{"job_id":"j1","status":"SUCCEEDED"}}])
        self.assertEqual(choose()["tool"],"evaluate_visual")
        obs.append({"tool":"evaluate_visual","result":{"job_id":"j1","scores":{"objective_fit":0}}})
        self.assertEqual(choose()["tool"],"edit_reference_image")
        obs.extend([{"tool":"edit_reference_image","result":{"job_id":"j2","status":"SUCCEEDED"}}])
        self.assertEqual(choose()["tool"],"evaluate_visual")
        obs.append({"tool":"evaluate_visual","result":{"job_id":"j2"}})
        self.assertEqual(choose()["tool"],"finish_campaign")
        self.assertIn("Approved requested assets",evaluation_objective({"objective":"Campaign","assets":assets}))

    def test_baseline_rejects_unsupported_asset_and_stops_on_failure(self):
        with self.assertRaises(ValueError): FixedCreativePolicy([{"tool":"revise_plan","arguments":{}}])
        policy=FixedCreativePolicy([{"tool":"generate_image","arguments":{"prompt":"A","width":512,"height":512}}])
        self.assertEqual(policy.decide({"observations":[{"tool":"generate_image","result":{"job_id":"j","status":"FAILED"}}]})["tool"],"stop_campaign")


    def test_agent_records_vision_cost_and_releases_only_that_reservation(self):
        import json
        from types import SimpleNamespace
        from backend.agent.core import CampaignAgent, Limits
        from backend.agent.reasoning import MockReasoner
        from backend.agent.vision import CRITERIA
        client=Mock()
        client.converse.return_value={"usage":{"inputTokens":100,"outputTokens":20},
            "output":{"message":{"content":[{"text":json.dumps({"scores":{k:3 for k in CRITERIA},
                "evidence":[],"recommendations":[],"uncertainties":[]})}]}}}
        vision=BedrockVision(VisionConfig("test-model"),client,enabled=True)
        generation=Mock(); generation.get.return_value=SimpleNamespace(job_id="job1",status="SUCCEEDED",error_code=None)
        reader=Mock(); reader.read.return_value={"data":b"fixture","mime":"image/png","technical":{},"sha256":"fixture"}
        agent=CampaignAgent(self.store,MockReasoner(lambda _: {"tool":"evaluate_visual","arguments":{"job_id":"job1"},"reason":"Review"}),
            generation,Limits(vision_reservation=4000),vision=vision,image_reader=reader,vision_pricing=self.pricing)
        cid=agent.create(self.user,"Review campaign")
        agent.approve(self.user,cid,["reason","evaluate_visual"])
        self.store.mutate(self.user,cid,lambda state,tx: state["actions"].update(seed={"status":"RECORDED","result":{"job_id":"job1"}}))
        result=agent.step(self.user,cid)
        state=self.store.read(self.user,cid)
        charge=next(a["vision_charge"] for a in state["actions"].values() if "vision_charge" in a)
        self.assertEqual(charge["actual"],140)
        self.assertEqual(charge["status"],"SETTLED")
        self.assertEqual(state["held"],100140)  # reasoning reservation remains held
        self.assertEqual(result["usage"],{"input_tokens":100,"output_tokens":20})
        client.converse.assert_called_once()

    def test_evaluation_requires_existing_human_approval(self):
        import time
        from backend.agent.core import CampaignAgent, Limits
        from backend.agent.reasoning import MockReasoner
        from backend.agent.approvals import CampaignApprovalService
        from backend.agent.evaluation_adapter import CampaignEvaluationAdapter
        generation=Mock()
        agent=CampaignAgent(self.store,MockReasoner(lambda _: {}),generation,Limits())
        objective={"id":"o","objective":"Campaign","approval":"review-ticket",
                   "assets":[{"tool":"generate_image","arguments":{"prompt":"Asset","width":512,"height":512}}]}
        objective["campaigns"]={mode:agent.create(self.user,evaluation_objective(objective)) for mode in ("agent","fixed_baseline")}
        adapter=CampaignEvaluationAdapter(lambda *args:(agent,self.user),lambda *args:True,self.pricing,None,1000000)
        kwargs=dict(mode="fixed_baseline",max_model_calls=12,max_tool_calls=24,budget_micro_usd=1000000,require_human_approval=True)
        with self.assertRaises(PermissionError): adapter.start(objective,**kwargs)
        CampaignApprovalService(self.store).approve(self.user,objective["campaigns"]["fixed_baseline"],
            expected_plan_version=0,max_budget=1000000,expires_at=int(time.time())+60,idempotency_key="test-key-001")
        session=adapter.start(objective,**kwargs)
        self.assertIsInstance(session.fixed_policy,FixedCreativePolicy)
        self.assertEqual(session.campaign_id,objective["campaigns"]["fixed_baseline"])
