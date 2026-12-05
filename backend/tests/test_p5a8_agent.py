import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent, Limits
from backend.agent.integration import RuntimeBoundary
from backend.agent.reasoning import MockReasoner, StrandsReasoner, BedrockReasoningConfig
from backend.agent.store import CampaignStore
from backend.config import Settings
from backend.runtime import build_runtime


def decision(tool, **arguments):
    return {"tool": tool, "arguments": arguments, "reason": "Chosen from current objective and observations"}


class AgentCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "campaigns.sqlite"
        self.store = CampaignStore(self.path)
        self.user = Principal("u")
        self.service = build_runtime(Settings(provider="mock", storage_mode="memory")).service

    def agent(self, policy, **kw):
        return CampaignAgent(self.store, MockReasoner(policy), self.service, **kw)

    def create(self, agent, objective="Villa launch"):
        cid = agent.create(self.user, objective)
        agent.approve(self.user, cid, ["reason", "generate_image", "edit_reference_image"])
        return cid

    def test_different_objectives_produce_different_structured_plans(self):
        # Explicit mock policy: demonstrates engine accepts model-selected plans,
        # not evidence of live model quality.
        def policy(c):
            return decision("revise_plan", goal=c["objective"], tasks=[{
                "objective": "Preserve architecture" if "Villa" in c["objective"] else "Show product detail",
                "success_criterion": "User accepts visual fidelity"}])
        agent = self.agent(policy)
        plans = [agent.step(self.user, self.create(agent, objective)) for objective in ["Villa launch", "Watch launch"]]
        self.assertNotEqual(plans[0]["tasks"], plans[1]["tasks"])

    def test_clarification_and_context_dependent_image_choice(self):
        def policy(c):
            if not c["observations"]: return decision("request_clarification", questions=["Who is the audience?"])
            return decision("generate_image", prompt="Villa for families", width=512, height=512)
        agent = self.agent(policy)
        cid = self.create(agent)
        agent.step(self.user, cid)
        self.assertEqual(self.store.read(self.user, cid)["status"], "CLARIFYING")
        agent.answer(self.user, cid, "Families")
        job = agent.step(self.user, cid)
        self.assertEqual(job["status"], "QUEUED")

    def test_observed_success_changes_next_action(self):
        def policy(c):
            if any("job" in o for o in c["observations"]):
                return decision("finish_campaign", summary="Candidate ready for review")
            return decision("generate_image", prompt="Villa", width=512, height=512)
        agent = self.agent(policy)
        cid = self.create(agent)
        job = agent.step(self.user, cid)
        self.service.process("u", job["job_id"])
        agent.observe(self.user, cid, job["job_id"])
        agent.step(self.user, cid)
        self.assertEqual(self.store.read(self.user, cid)["status"], "REVIEW")

    def test_adaptive_replanning_after_user_information(self):
        agent = self.agent(lambda c: decision("revise_plan", goal=c["objective"], tasks=[{
            "objective": "Adjust composition" if c["plan"] else "Explore initial concepts",
            "success_criterion": "Meet the brief"}]))
        cid = self.create(agent)
        initial = agent.step(self.user, cid)
        revised = agent.step(self.user, cid)
        self.assertNotEqual(initial, revised)
        self.assertEqual(self.store.read(self.user, cid)["refinements"], 2)

    def test_approval_and_ownership_are_required(self):
        agent = self.agent(lambda c: decision("generate_image", prompt="Villa", width=512, height=512))
        cid = agent.create(self.user, "Villa")
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        agent.approve(self.user, cid, ["reason"])
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        with self.assertRaises(PermissionError): agent.execute(Principal("other"), cid)
        self.assertEqual(self.service.history("u", 20), [])
        agent.approve(self.user, cid, ["reason", "generate_image"])
        agent.execute(self.user, cid)
        with self.assertRaises(PermissionError): agent.execute(self.user, cid)
        self.assertEqual(len(self.service.history("u", 20)), 1)

    def test_cancel_prevents_dispatch_of_pending_proposal(self):
        agent = self.agent(lambda c: decision("generate_image", prompt="Villa", width=512, height=512))
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason"])
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        agent.cancel(self.user, cid)
        with self.assertRaises(PermissionError): agent.execute(self.user, cid)

    def test_atomic_global_budget_under_concurrent_campaigns(self):
        limits = Limits(global_daily_budget=100000)
        agent = self.agent(lambda c: decision("finish_campaign", summary="Insufficient brief"), limits=limits)
        ids = [self.create(agent) for _ in range(12)]
        def run(cid):
            try: agent.step(self.user, cid); return True
            except PermissionError: return False
        with ThreadPoolExecutor(max_workers=12) as pool:
            self.assertEqual(sum(pool.map(run, ids)), 1)

    def test_checkpoint_survives_restart_and_unknown_never_retries(self):
        agent = self.agent(lambda c: decision("generate_image", prompt="Villa", width=512, height=512))
        cid = self.create(agent)
        with patch.object(self.service, "submit", side_effect=TimeoutError) as submit:
            with self.assertRaises(RuntimeError): agent.step(self.user, cid)
            agent.store = CampaignStore(self.path)
            state = agent.recover(self.user, cid)
            self.assertEqual(state["status"], "UNKNOWN")
            self.assertGreater(state["held"], 0)
            with self.assertRaises(PermissionError): agent.step(self.user, cid)
            self.assertEqual(submit.call_count, 1)

    def test_limits_and_malicious_tool_are_enforced(self):
        agent = self.agent(lambda c: decision("revise_plan", goal="Villa", tasks=[{"objective": "Create", "success_criterion": "Good"}]),
                           limits=Limits(refinements=1))
        cid = self.create(agent)
        agent.step(self.user, cid)
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        evil = self.agent(lambda c: decision("admin_replay", job_id="other"))
        with self.assertRaises(RuntimeError): evil.step(self.user, self.create(evil))

    def test_gateway_does_not_accept_identity_from_payload(self):
        agent = self.agent(lambda c: decision("finish_campaign", summary="Done"))
        boundary = RuntimeBoundary(agent, lambda ctx: None)
        with self.assertRaises(PermissionError): boundary.invoke({}, {"campaign_id": "x", "subject": "u"})

    def test_approved_reference_edit_reuses_generation_service(self):
        class References:
            def resolve(self, subject, asset_id):
                if subject != "u" or asset_id != "ref1": raise PermissionError("NOT_FOUND")
                return "users/u/inputs/frozen.png"
        agent = self.agent(lambda c: decision("edit_reference_image", prompt="Warm lighting", width=512, height=512,
                                             reference_asset_id="ref1"), references=References())
        cid = self.create(agent)
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        agent.approve(self.user, cid, ["reason", "edit_reference_image"], references=["ref1"])
        result = agent.execute(self.user, cid)
        job = self.service.get("u", result["job_id"])
        self.assertEqual(job.request.model, "flux-2-klein-4b")
        self.assertEqual(job.request.source_object_key, "users/u/inputs/frozen.png")

    def test_model_and_tool_call_limits_persist(self):
        policy = lambda c: decision("revise_plan", goal="Villa", tasks=[{"objective": "Create", "success_criterion": "Good"}])
        for limits in [Limits(model_calls=1), Limits(tool_calls=1)]:
            with self.subTest(limits=limits):
                agent = self.agent(policy, limits=limits)
                cid = self.create(agent)
                agent.step(self.user, cid)
                agent.store = CampaignStore(self.path)
                with self.assertRaises(PermissionError): agent.step(self.user, cid)

    def test_interrupted_checkpoint_cannot_be_redispatched(self):
        agent = self.agent(lambda c: decision("finish_campaign", summary="Done"))
        cid = self.create(agent)
        def interrupted(s, db):
            s["status"], s["pending"] = "EXECUTING", "original-action"
        self.store.mutate(self.user, cid, interrupted)
        self.assertEqual(agent.recover(self.user, cid)["status"], "UNKNOWN")
        with self.assertRaises(PermissionError): agent.execute(self.user, cid)

    def test_live_image_provider_is_disabled(self):
        agent = self.agent(lambda c: decision("generate_image", prompt="Villa", width=512, height=512))
        self.service.settings = Settings(provider="cloudflare")
        cid = self.create(agent)
        with self.assertRaisesRegex(PermissionError, "LIVE_IMAGE_EXECUTION_DISABLED"):
            agent.step(self.user, cid)

    def test_autonomous_episode_chooses_plan_then_stops_on_job(self):
        def policy(c):
            if c["plan"] is None:
                return decision("revise_plan", goal=c["objective"], tasks=[{"objective": "Create villa", "success_criterion": "Preserve architecture"}])
            return decision("generate_image", prompt=c["plan"]["tasks"][0]["objective"], width=512, height=512)
        agent = self.agent(policy)
        state = agent.run(self.user, self.create(agent))
        self.assertEqual(state["status"], "WAITING_JOB")
        self.assertEqual(state["model_calls"], 2)

    def test_strands_sdk_executes_injected_offline_model(self):
        from strands.models.model import Model
        class Fake(Model):
            def get_config(self): return {}
            def update_config(self, **kwargs): pass
            async def structured_output(self, *args, **kwargs):
                raise AssertionError("Not expected")
                yield
            async def stream(self, *args, **kwargs):
                yield {"messageStart": {"role": "assistant"}}
                yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": json.dumps(decision("finish_campaign", summary="Review"))}}}
                yield {"contentBlockStop": {"contentBlockIndex": 0}}
                yield {"messageStop": {"stopReason": "end_turn"}}
        reasoner = StrandsReasoner(BedrockReasoningConfig("offline-test"), model=Fake())
        self.assertEqual(reasoner.decide({"objective": "Villa"})["tool"], "finish_campaign")
