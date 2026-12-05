import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

from backend.agent.capability import ActionCapability
from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent, Limits
from backend.agent.gateway_tools import CREATIVE_TOOLS, StrandsGatewayClient, TrustedCreativeTarget
from backend.agent.reasoning import MockReasoner
from backend.agent.store import CampaignStore
from backend.agent.vision import ASSESSMENT, MockVision, OwnedImageReader
from backend.config import Settings
from backend.runtime import build_runtime


def choice(tool, **arguments):
    return {"tool": tool, "arguments": arguments, "reason": "Selected from the objective and observations"}


class LocalMcp:
    def __init__(self, target):
        self.target = target
        self.calls = []

    def __enter__(self): return self
    def __exit__(self, *_): return False
    def list_tools_sync(self):
        return Mock(items=[Mock(tool_name="creative___" + name) for name in CREATIVE_TOOLS])
    def call_tool_sync(self, action, name, event, **_):
        self.calls.append(name)
        result = self.target.invoke(event, name.removeprefix("creative___"))
        return {"status": "success", "content": [{"text": json.dumps(result)}]}


class CreativeGatewayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = CampaignStore(Path(temp.name) / "campaigns.db")
        self.user = Principal("owner")
        self.service = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        self.signer = ActionCapability(b"c" * 32)
        self.vision_calls = Mock(return_value={"scores": {k: 3 for k in ASSESSMENT["properties"]["scores"]["required"]},
                                         "evidence": ["The subject is visible"], "recommendations": [], "uncertainties": []})

    def agents(self, policy, *, references=None, limits=Limits()):
        vision = MockVision(self.vision_calls)
        reader = OwnedImageReader(self.service)
        trusted = CampaignAgent(self.store, None, self.service, limits, references, vision, reader)
        target = TrustedCreativeTarget(trusted, self.signer, allow_mock_inference=True)
        mcp = LocalMcp(target)
        gateway = StrandsGatewayClient("https://example.test/mcp", "verified-jwt", self.signer, lambda: mcp)
        agent = CampaignAgent(self.store, MockReasoner(policy), self.service, limits, references, vision, reader, gateway)
        return agent, target, gateway, mcp

    def test_objective_changes_discovered_tool_path(self):
        def policy(context):
            if "villa" in context["objective"]: return choice("generate_image", prompt="Architectural villa", width=512, height=512)
            return choice("get_campaign_context") if "context" in context["objective"] else choice("get_campaign_assets")
        agent, _, gateway, mcp = self.agents(policy)
        self.assertIn("creative___generate_image", gateway.discover())
        self.assertIn("creative___get_campaign_assets", gateway.discover())
        villa = agent.create(self.user, "Market a villa")
        agent.approve(self.user, villa, ["reason", "generate_image"])
        job = agent.step(self.user, villa)
        self.assertEqual(job["status"], "QUEUED")
        brief = agent.create(self.user, "Audit assets")
        agent.approve(self.user, brief, ["reason"])
        self.assertEqual(agent.step(self.user, brief)["job_ids"], [])
        context = agent.create(self.user, "Review context")
        agent.approve(self.user, context, ["reason"])
        self.assertEqual(agent.step(self.user, context)["objective"], "Review context")
        self.assertEqual(mcp.calls, ["creative___generate_image", "creative___get_campaign_assets",
                                     "creative___get_campaign_context"])

    def test_generation_claim_prevents_replay_and_cross_user(self):
        agent, target, _, _ = self.agents(lambda _: choice("generate_image", prompt="Villa", width=512, height=512))
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image"])
        result = agent.step(self.user, cid)
        state = self.store.read(self.user, cid)
        aid = next(a for a, row in state["actions"].items() if row["tool"] == "generate_image")
        event = {"campaign_id": cid, "capability": self.signer.issue(self.user, cid, aid, state["epoch"]),
                 "prompt": "Villa", "width": 512, "height": 512}
        with self.assertRaises(PermissionError): target.invoke(event, "generate_image")
        with self.assertRaises(PermissionError): target.invoke({**event, "capability": self.signer.issue(Principal("other"), cid, aid, state["epoch"])}, "generate_image")
        self.assertEqual(len(self.service.history("owner", 10)), 1)
        self.assertEqual(self.service.get("owner", result["job_id"]).job_id, result["job_id"])

    def test_edit_requires_approved_owned_reference(self):
        class References:
            def resolve(self, subject, asset):
                if (subject, asset) != ("owner", "ref1"): raise PermissionError("NOT_FOUND")
                return "users/owner/inputs/frozen.png"
        agent, _, _, mcp = self.agents(lambda _: choice("edit_reference_image", prompt="Warm facade", width=512,
                                                       height=512, reference_asset_id="ref1"), references=References())
        cid = agent.create(self.user, "Edit approved villa")
        agent.approve(self.user, cid, ["reason", "edit_reference_image"], references=["ref1"])
        job = agent.step(self.user, cid)
        self.assertEqual(self.service.get("owner", job["job_id"]).request.model, "flux-2-klein-4b")
        self.assertEqual(mcp.calls, ["creative___edit_reference_image"])

    def test_evaluation_and_read_context_budget_follow_observation(self):
        def policy(context):
            observed = next((o["job"]["job_id"] for o in context["observations"] if "job" in o), None)
            if observed and not any(o.get("tool") == "evaluate_visual" for o in context["observations"]):
                return choice("evaluate_visual", job_id=observed)
            if any(o.get("tool") == "evaluate_visual" for o in context["observations"]):
                return choice("get_execution_budget")
            return choice("generate_image", prompt="Villa", width=512, height=512)
        agent, _, _, mcp = self.agents(policy)
        cid = agent.create(self.user, "Inspect composition")
        agent.approve(self.user, cid, ["reason", "generate_image", "evaluate_visual"])
        job = agent.step(self.user, cid)
        self.service.process("owner", job["job_id"]); agent.observe(self.user, cid, job["job_id"])
        assessment = agent.step(self.user, cid)
        self.assertEqual(assessment["scores"]["composition"], 3)
        budget = agent.step(self.user, cid)
        self.assertEqual(budget["images"], 1)
        self.assertEqual(self.vision_calls.call_count, 1)
        self.assertEqual(mcp.calls, ["creative___generate_image", "creative___evaluate_visual", "creative___get_execution_budget"])

    def test_missing_grant_budget_and_disabled_target_fail_closed(self):
        agent, target, _, _ = self.agents(lambda _: choice("generate_image", prompt="Villa", width=512, height=512),
                                           limits=Limits(budget=100000, model_reservation=100000))
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image"])
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        self.assertEqual(self.service.history("owner", 10), [])
        with self.assertRaises(PermissionError): target.invoke({"campaign_id": cid, "capability": "invalid",
            "prompt": "Villa", "width": 512, "height": 512}, "generate_image")
        disabled = TrustedCreativeTarget(target.agent, self.signer)
        self.assertFalse(disabled.allow_mock_inference)

    def test_target_rechecks_approval_ownership_arguments_and_live_switch(self):
        agent, target, _, _ = self.agents(lambda _: choice("generate_image", prompt="Villa", width=512, height=512))
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image"])
        def admitted(state, db):
            state["status"], state["pending"] = "EXECUTING", "a"
            state["images"], state["held"] = 1, target.agent.limits.image_reservation
            state["actions"]["a"] = {"tool": "generate_image", "status": "ADMITTED",
                "decision": choice("generate_image", prompt="Villa", width=512, height=512)}
        self.store.mutate(self.user, cid, admitted)
        event = {"campaign_id": cid, "capability": self.signer.issue(self.user, cid, "a", 0),
                 "prompt": "Villa", "width": 512, "height": 512}
        with self.assertRaises(PermissionError): target.invoke({**event, "prompt": "Altered"}, "generate_image")
        with self.assertRaises(PermissionError): target.invoke({**event, "capability": self.signer.issue(Principal("other"), cid, "a", 0)}, "generate_image")
        with self.assertRaises(PermissionError): TrustedCreativeTarget(target.agent, self.signer).invoke(event, "generate_image")
        def expire(state, db): state["grant_expires"] = time.time() - 1
        self.store.mutate(self.user, cid, expire)
        with self.assertRaises(PermissionError): target.invoke(event, "generate_image")
        self.assertEqual(self.service.history("owner", 10), [])

    def test_concurrent_gateway_delivery_claims_paid_action_once(self):
        agent, target, _, _ = self.agents(lambda _: choice("generate_image", prompt="Villa", width=512, height=512))
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image"])
        def admitted(state, db):
            state["status"], state["pending"] = "EXECUTING", "a"
            state["images"], state["held"] = 1, target.agent.limits.image_reservation
            state["actions"]["a"] = {"tool": "generate_image", "status": "ADMITTED",
                "decision": choice("generate_image", prompt="Villa", width=512, height=512)}
        self.store.mutate(self.user, cid, admitted)
        event = {"campaign_id": cid, "capability": self.signer.issue(self.user, cid, "a", 0),
                 "prompt": "Villa", "width": 512, "height": 512}
        def call(_):
            try: return target.invoke(event, "generate_image")
            except PermissionError: return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(call, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(self.service.history("owner", 10)), 1)
        with self.assertRaises(PermissionError): target.invoke(event, "generate_image")

    def test_lost_gateway_response_keeps_one_job_and_unknown_checkpoint(self):
        agent, target, _, mcp = self.agents(lambda _: choice("generate_image", prompt="Villa", width=512, height=512))
        original = mcp.call_tool_sync
        def lost_response(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError("response lost after dispatch")
        mcp.call_tool_sync = lost_response
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image"])
        with self.assertRaises(RuntimeError): agent.step(self.user, cid)
        self.assertEqual(agent.recover(self.user, cid)["status"], "UNKNOWN")
        self.assertEqual(len(self.service.history("owner", 10)), 1)
        with self.assertRaises(PermissionError): agent.execute(self.user, cid)
        self.assertFalse(TrustedCreativeTarget(target.agent, self.signer).allow_mock_inference)
