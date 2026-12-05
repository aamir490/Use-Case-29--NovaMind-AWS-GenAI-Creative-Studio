import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from strands.tools.mcp import MCPClient

from backend.agent.capability import ActionCapability
from backend.agent.contracts import Principal
from backend.agent.core import CampaignAgent
from backend.agent.gateway_tools import StrandsGatewayClient, TrustedStatusTarget
from backend.agent.reasoning import MockReasoner
from backend.agent.store import CampaignStore
from backend.config import Settings
from backend.runtime import build_runtime


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = CampaignStore(Path(temp.name) / "campaigns.db")
        self.user = Principal("u")
        self.generation = build_runtime(Settings(provider="mock", storage_mode="memory")).service
        self.signer = ActionCapability(b"s" * 32)

    def test_status_target_requires_signed_pending_action_and_owner(self):
        agent = CampaignAgent(self.store, MockReasoner(lambda _: {}), self.generation)
        cid = agent.create(self.user, "Villa")
        def setup(s, db):
            s["status"], s["pending"] = "EXECUTING", "a"
            s["actions"]["old"] = {"status": "RECORDED", "result": {"job_id": "job1"}}
            s["actions"]["a"] = {"status": "ADMITTED", "tool": "get_job_status",
                                  "decision": {"arguments": {"job_id": "job1"}}}
        self.store.mutate(self.user, cid, setup)
        job = Mock(job_id="job1", status="SUCCEEDED", error_code=None)
        service = Mock(); service.get.side_effect = lambda owner, job_id: job if owner == "u" and job_id == "job1" else None
        target = TrustedStatusTarget(self.store, service, self.signer)
        good = {"campaign_id": cid, "job_id": "job1", "capability": self.signer.issue(self.user, cid, "a", 0)}
        self.assertEqual(target.invoke(good, "get_job_status")["status"], "SUCCEEDED")
        with self.assertRaises(PermissionError): target.invoke({**good, "job_id": "other"}, "get_job_status")
        with self.assertRaises(PermissionError): target.invoke({**good, "capability": good["capability"] + "x"}, "get_job_status")
        with self.assertRaises(PermissionError): target.invoke(good, "delete_job")
        with self.assertRaises(PermissionError): target.invoke({**good, "extra": "u"}, "get_job_status")
        agent.cancel(self.user, cid)
        with self.assertRaises(PermissionError): target.invoke(good, "get_job_status")

    def test_expired_capability_and_replay_after_result(self):
        agent = CampaignAgent(self.store, MockReasoner(lambda _: {}), self.generation)
        cid = agent.create(self.user, "Villa")
        def setup(s, db):
            s["status"], s["pending"] = "EXECUTING", "a"
            s["actions"]["a"] = {"status": "ADMITTED", "tool": "get_job_status",
                                  "decision": {"arguments": {"job_id": "j"}}}
        self.store.mutate(self.user, cid, setup)
        target = TrustedStatusTarget(self.store, Mock(), self.signer)
        expired = self.signer.issue(self.user, cid, "a", 1)
        with patch("backend.agent.capability.time.time", return_value=time.time() + 2):
            with self.assertRaises(PermissionError): target.invoke({"campaign_id": cid, "job_id": "j", "capability": expired}, "get_job_status")
        token = self.signer.issue(self.user, cid, "a", 0)
        def consumed(s, db): s["actions"]["a"]["status"] = "RECORDED"
        self.store.mutate(self.user, cid, consumed)
        with self.assertRaises(PermissionError): target.invoke({"campaign_id": cid, "job_id": "j", "capability": token}, "get_job_status")

    def test_strands_mcp_client_discovery_and_call_with_mock_transport(self):
        tool = Mock(tool_name="status___get_job_status")
        client = Mock()
        client.__enter__ = Mock(return_value=client); client.__exit__ = Mock(return_value=False)
        client.list_tools_sync.return_value = Mock(items=[tool])
        client.call_tool_sync.return_value = {"status": "success", "content": [{"text": json.dumps({
            "job_id": "j", "status": "SUCCEEDED", "error_code": None})}]}
        gateway = StrandsGatewayClient("https://example.com/mcp", "test-token", self.signer, lambda: client)
        self.assertEqual(gateway.discover(), ["status___get_job_status"])
        self.assertEqual(gateway.call(self.user, "c", "a", "get_job_status", {"job_id": "j"}, 0)["status"], "SUCCEEDED")
        self.assertEqual(client.call_tool_sync.call_args.args[1], "status___get_job_status")
        with self.assertRaises(PermissionError): gateway.call(self.user, "c", "a", "delete_job", {}, 0)
        self.assertIsInstance(StrandsGatewayClient("https://example.com/mcp", "token", self.signer)._client(), MCPClient)

    def test_gateway_lambda_checks_gateway_and_tool_metadata(self):
        from backend.agent.gateway_lambda import lambda_handler
        context = Mock(); context.client_context.custom = {"bedrockAgentCoreGatewayId": "g",
            "bedrockAgentCoreToolName": "status___get_job_status"}
        target = Mock(); target.invoke.return_value = {"job_id": "j", "status": "SUCCEEDED"}
        with patch.dict(os.environ, {"AGENT_GATEWAY_ID": "g"}), patch("backend.agent.gateway_lambda.build_target", return_value=target):
            self.assertEqual(lambda_handler({}, context)["job_id"], "j")
            context.client_context.custom["bedrockAgentCoreGatewayId"] = "other"
            self.assertEqual(lambda_handler({}, context), {"error": "TOOL_DENIED"})

    def test_missing_or_unpriced_production_configuration_fails_closed(self):
        from backend.agent.bootstrap import configuration, build_boundary
        with self.assertRaises(ValueError): configuration({})
        settings = {"CAMPAIGNS_TABLE": "c", "JOB_TABLE_NAME": "j", "JOB_QUEUE_URL": "q",
                    "ASSET_BUCKET_NAME": "b", "COGNITO_ISSUER": "https://issuer.example",
                    "COGNITO_CLIENT_ID": "web", "AGENT_GATEWAY_URL": "https://gateway.example/mcp",
                    "AGENT_CAPABILITY_SECRET_ARN": "secret", "BEDROCK_REASONING_MODEL_ID": "model",
                    "BEDROCK_PRICE_VERSION": "UNVERIFIED_DISABLED", "BEDROCK_INPUT_MICROUSD_PER_MILLION": "0",
                    "BEDROCK_OUTPUT_MICROUSD_PER_MILLION": "0"}
        with self.assertRaises(ValueError): configuration(settings)
        settings["BEDROCK_INPUT_MICROUSD_PER_MILLION"] = "3000000"
        settings["BEDROCK_OUTPUT_MICROUSD_PER_MILLION"] = "15000000"
        with self.assertRaises(ValueError): configuration(settings)
        settings["BEDROCK_PRICE_VERSION"] = "reviewed-test-card"
        with self.assertRaises(PermissionError): build_boundary(settings)

    def test_cross_user_capability_cannot_read_campaign(self):
        agent = CampaignAgent(self.store, MockReasoner(lambda _: {}), self.generation)
        cid = agent.create(self.user, "Villa")
        def setup(s, db):
            s["status"], s["pending"] = "EXECUTING", "a"
            s["actions"]["a"] = {"status": "ADMITTED", "tool": "get_job_status",
                                  "decision": {"arguments": {"job_id": "j"}}}
        self.store.mutate(self.user, cid, setup)
        forged_for_other = self.signer.issue(Principal("other"), cid, "a", 0)
        target = TrustedStatusTarget(self.store, Mock(), self.signer)
        with self.assertRaises(PermissionError):
            target.invoke({"campaign_id": cid, "job_id": "j", "capability": forged_for_other}, "get_job_status")

    def test_runtime_process_starts_and_fails_closed(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0)); port = probe.getsockname()[1]
        env = {**os.environ, "AGENT_PORT": str(port), "ENABLE_LIVE_AGENT": "false"}
        proc = subprocess.Popen([sys.executable, "-m", "backend.agent.bootstrap"], env=env,
                                cwd=Path(__file__).resolve().parents[2], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(40):
                try:
                    with urlopen(f"http://127.0.0.1:{port}/ping", timeout=0.3) as response:
                        self.assertEqual(json.load(response), {"status": "Healthy"})
                        break
                except OSError: time.sleep(0.1)
            else: self.fail("Runtime process did not start")
            request = Request(f"http://127.0.0.1:{port}/invocations", data=b'{"campaign_id":"c"}', method="POST")
            with self.assertRaises(HTTPError) as denied:
                urlopen(request, timeout=1)
            self.assertEqual(denied.exception.code, 403)
        finally:
            proc.terminate(); proc.wait(timeout=5)
