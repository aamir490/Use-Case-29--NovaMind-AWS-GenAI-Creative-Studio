import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent, Limits
from backend.agent.reasoning import MockReasoner
from backend.agent.store import CampaignStore
from backend.agent.vision import ASSESSMENT, BedrockVision, MockVision, OwnedImageReader, VisionConfig
from backend.config import Settings
from backend.runtime import build_runtime


def choice(tool, **args):
    return {"tool": tool, "arguments": args, "reason": "Based on the latest visual evidence"}


def assessment(score=3, recommendation="Keep composition"):
    return {"scores": {key: score for key in ASSESSMENT["properties"]["scores"]["required"]},
            "evidence": ["Visible subject matches brief"], "recommendations": [recommendation], "uncertainties": []}


class MultimodalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = CampaignStore(Path(temp.name) / "campaign.sqlite")
        self.user = Principal("owner")
        self.service = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        self.reader = OwnedImageReader(self.service)

    def agent(self, policy, result=None, limits=Limits()):
        vision = MockVision(lambda *args: result if result is not None else assessment())
        return CampaignAgent(self.store, MockReasoner(policy), self.service, limits=limits,
                             vision=vision, image_reader=self.reader)

    def ready_image(self, agent, approved=True):
        cid = agent.create(self.user, "Market a villa to families")
        grants = ["reason", "generate_image"] + (["evaluate_visual"] if approved else [])
        agent.approve(self.user, cid, grants)
        job = agent.step(self.user, cid)
        self.service.process("owner", job["job_id"])
        agent.observe(self.user, cid, job["job_id"])
        return cid, job["job_id"]

    @staticmethod
    def policy(context):
        observations = context["observations"]
        evaluation = next((o["result"] for o in observations if o.get("tool") == "evaluate_visual"), None)
        if evaluation:
            score = evaluation["scores"]["objective_fit"]
            if score >= 3: return choice("select_candidate", job_id=evaluation["job_id"], reason="Brief met")
            return choice("revise_plan", goal="Improve fidelity", tasks=[{"objective": "Revise lighting", "success_criterion": "Brand aligned"}])
        job = next((o["job"]["job_id"] for o in observations if "job" in o), None)
        return choice("evaluate_visual", job_id=job) if job else choice("generate_image", prompt="Family villa", width=512, height=512)

    def test_acceptable_image_selected_after_evaluation(self):
        agent = self.agent(self.policy)
        cid, job = self.ready_image(agent)
        state = agent.run(self.user, cid)
        self.assertEqual(state["status"], "REVIEW")
        self.assertEqual(state["selected"], job)
        record = next(iter(state["evaluations"].values()))
        self.assertEqual(record["technical"]["uniform"], True)  # mock provider emits a 1px image
        self.assertEqual(len(record["image_sha256"]), 64)

    def test_poor_result_leads_to_revised_plan_not_fixed_loop(self):
        agent = self.agent(self.policy, result=assessment(1, "Improve lighting"))
        cid, _ = self.ready_image(agent)
        agent.step(self.user, cid)  # vision
        plan = agent.step(self.user, cid)
        self.assertEqual(plan["tasks"][0]["objective"], "Revise lighting")
        self.assertIsNone(self.store.read(self.user, cid)["selected"])

    def test_conflicting_requirements_prompt_clarification(self):
        def policy(context):
            if context["observations"]:
                return choice("request_clarification", questions=["Preserve the original facade or prioritize the new style?"])
            return choice("generate_image", prompt="Villa", width=512, height=512)
        agent = self.agent(policy)
        cid, _ = self.ready_image(agent)
        self.assertEqual(agent.run(self.user, cid)["status"], "CLARIFYING")

    def test_budget_exhaustion_blocks_visual_call_atomically(self):
        limits = Limits(budget=200000, model_reservation=100000, image_reservation=100000)
        agent = self.agent(self.policy, limits=limits)
        cid = agent.create(self.user, "Villa")
        agent.approve(self.user, cid, ["reason", "generate_image", "evaluate_visual"])
        job = agent.step(self.user, cid)
        self.service.process("owner", job["job_id"]); agent.observe(self.user, cid, job["job_id"])
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        state = self.store.read(self.user, cid)
        self.assertEqual(state["held"], 200000)
        self.assertEqual(state["model_calls"], 1)

    def test_malformed_vision_result_is_unknown_and_never_retried(self):
        calls = Mock(return_value={"scores": {"objective_fit": 99}})
        agent = CampaignAgent(self.store, MockReasoner(self.policy), self.service,
                              vision=MockVision(calls), image_reader=self.reader)
        cid, _ = self.ready_image(agent)
        with self.assertRaises(RuntimeError): agent.step(self.user, cid)
        state = agent.recover(self.user, cid)
        self.assertEqual(state["status"], "UNKNOWN")
        self.assertEqual(state["model_calls"], 3)  # two planner turns and one vision call
        self.assertEqual(calls.call_count, 1)

    def test_unapproved_vision_and_cross_owner_image_are_denied(self):
        agent = self.agent(self.policy)
        cid, job = self.ready_image(agent, approved=False)
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        with self.assertRaises(PermissionError): self.reader.read("other", job)
        with self.assertRaises(PermissionError): agent.observe(Principal("other"), cid, job)

    def test_ambiguous_vision_transport_never_auto_retries(self):
        calls = Mock(side_effect=TimeoutError("unknown"))
        agent = CampaignAgent(self.store, MockReasoner(self.policy), self.service,
                              vision=MockVision(calls), image_reader=self.reader)
        cid, _ = self.ready_image(agent)
        with self.assertRaises(RuntimeError): agent.step(self.user, cid)
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        self.assertEqual(calls.call_count, 1)

    def test_bedrock_adapter_default_disabled_and_request_contract(self):
        client = Mock()
        model = BedrockVision(VisionConfig("amazon.nova-pro-v1:0"), client)
        asset = {"data": b"\x89PNG\r\n\x1a\n", "mime": "image/png"}
        with self.assertRaises(PermissionError): model.assess("Villa", None, asset)
        client.converse.assert_not_called()
        client.converse.return_value = {"usage": {"inputTokens": 45, "outputTokens": 12},
            "output": {"message": {"content": [{"text": __import__("json").dumps(assessment())}]}}}
        model = BedrockVision(VisionConfig("amazon.nova-pro-v1:0"), client, enabled=True)
        self.assertEqual(model.assess("Villa", None, asset)["scores"]["objective_fit"], 3)
        kwargs = client.converse.call_args.kwargs
        self.assertEqual(kwargs["messages"][0]["content"][1]["image"]["source"]["bytes"], asset["data"])
        self.assertEqual(model.last_usage, {"input_tokens": 45, "output_tokens": 12})

    def test_bedrock_vision_missing_usage_fails_closed(self):
        client = Mock()
        client.converse.return_value = {"output": {"message": {"content": [{"text": __import__("json").dumps(assessment())}]}}}
        model = BedrockVision(VisionConfig("amazon.nova-pro-v1:0"), client, enabled=True)
        with self.assertRaisesRegex(ValueError, "VISION_USAGE_UNAVAILABLE"):
            model.assess("Villa", None, {"data": b"\x89PNG\r\n\x1a\n", "mime": "image/png"})

    def test_s3_reader_checks_length_mime_and_ownership_before_image_use(self):
        agent = self.agent(self.policy)
        _, job_id = self.ready_image(agent)
        job = self.service.get("owner", job_id)
        image = self.service.objects.objects[job.output_object_keys[0]][0]
        body = BytesIO(image)
        client = Mock()
        client.get_object.return_value = {"ContentLength": len(image), "ContentType": "image/png", "Body": body}
        reader = OwnedImageReader(self.service, client, "assets")
        self.assertEqual(reader.read("owner", job_id)["data"], image)
        client.get_object.assert_called_once_with(Bucket="assets", Key=job.output_object_keys[0])
        with self.assertRaises(PermissionError): reader.read("other", job_id)
        self.assertEqual(client.get_object.call_count, 1)
        client.get_object.return_value = {"ContentLength": 10485761, "ContentType": "image/png", "Body": BytesIO(image)}
        with self.assertRaises(ValueError): reader.read("owner", job_id)
        client.get_object.return_value = {"ContentLength": len(image), "ContentType": "image/jpeg", "Body": BytesIO(image)}
        with self.assertRaises(ValueError): reader.read("owner", job_id)

    def test_low_score_can_trigger_regeneration_within_limit(self):
        def policy(c):
            evaluation = next((o["result"] for o in c["observations"] if o.get("tool") == "evaluate_visual"), None)
            if evaluation:
                return choice("generate_image", prompt="Try a different composition", width=512, height=512)
            job = next((o["job"]["job_id"] for o in c["observations"] if "job" in o), None)
            return choice("evaluate_visual", job_id=job) if job else choice("generate_image", prompt="Initial", width=512, height=512)
        agent = self.agent(policy, result=assessment(1))
        cid, _ = self.ready_image(agent)
        agent.step(self.user, cid)
        next_job = agent.step(self.user, cid)
        self.assertEqual(next_job["status"], "QUEUED")
        self.assertEqual(self.store.read(self.user, cid)["images"], 2)

    def test_agent_can_stop_without_more_inference_on_uncertain_evidence(self):
        def policy(c):
            if any(o.get("tool") == "evaluate_visual" for o in c["observations"]):
                return choice("stop_campaign", reason="Visual evidence is inconclusive")
            job = next((o["job"]["job_id"] for o in c["observations"] if "job" in o), None)
            return choice("evaluate_visual", job_id=job) if job else choice("generate_image", prompt="Initial", width=512, height=512)
        agent = self.agent(policy, result=assessment(2))
        cid, _ = self.ready_image(agent)
        self.assertEqual(agent.run(self.user, cid)["status"], "STOPPED")
        self.assertEqual(self.store.read(self.user, cid)["images"], 1)

    def test_refinement_limit_blocks_new_plan_after_vision(self):
        def policy(c):
            if any(o.get("tool") == "evaluate_visual" for o in c["observations"]):
                return choice("revise_plan", goal="Improve", tasks=[{"objective": "Fix", "success_criterion": "Better"}])
            job = next((o["job"]["job_id"] for o in c["observations"] if "job" in o), None)
            return choice("evaluate_visual", job_id=job) if job else choice("generate_image", prompt="Initial", width=512, height=512)
        agent = self.agent(policy, result=assessment(1), limits=Limits(refinements=1))
        cid, _ = self.ready_image(agent)
        agent.step(self.user, cid)  # evaluate
        agent.step(self.user, cid)  # first revision
        with self.assertRaises(PermissionError): agent.step(self.user, cid)
        self.assertEqual(self.store.read(self.user, cid)["refinements"], 1)
