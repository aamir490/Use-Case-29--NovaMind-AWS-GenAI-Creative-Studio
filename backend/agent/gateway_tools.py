"""Signed Gateway status tool and Strands MCP transport. No image dispatch."""
import json
import time
from datetime import timedelta

from backend.agent.contracts import SCHEMAS


CREATIVE_TOOLS = frozenset({"get_campaign_context", "get_campaign_assets", "get_execution_budget",
                            "generate_image", "edit_reference_image", "evaluate_visual"})
PAID_TOOLS = frozenset({"generate_image", "edit_reference_image", "evaluate_visual"})


class TrustedCreativeTarget:
    """Independently authorize a previously admitted action; claim once before effects."""
    def __init__(self, agent, signer, allow_mock_inference=False):
        self.agent, self.store, self.signer = agent, agent.store, signer
        self.allow_mock_inference = allow_mock_inference

    def invoke(self, event, tool_name):
        import base64
        if tool_name not in CREATIVE_TOOLS or not isinstance(event, dict) or \
           not {"campaign_id", "capability"} <= event.keys():
            raise PermissionError("UNSUPPORTED_TOOL")
        args = {key: value for key, value in event.items() if key not in {"campaign_id", "capability"}}
        if set(args) != set(SCHEMAS[tool_name]["properties"]):
            raise PermissionError("INVALID_ARGUMENT")
        cid, token = event["campaign_id"], event["capability"]
        if not isinstance(cid, str) or not 1 <= len(cid) <= 300 or \
           not isinstance(token, str) or not 1 <= len(token) <= 2048:
            raise PermissionError("INVALID_ARGUMENT")
        try:
            encoded = token.split(".")[0]
            claimed = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            principal = self.signer.verify(token, cid, claimed["action"], claimed["epoch"])
        except Exception:
            raise PermissionError("INVALID_CAPABILITY") from None
        aid = claimed["action"]
        def claim(state, tx):
            action = state["actions"].get(aid)
            if state["epoch"] != claimed["epoch"] or state["status"] != "EXECUTING" or \
               state["pending"] != aid or not action or action["status"] != "ADMITTED" or \
               action["tool"] != tool_name or action["decision"]["arguments"] != args:
                raise PermissionError("STALE_ACTION")
            self.agent._active(state)
            if tool_name in PAID_TOOLS:
                if not self.allow_mock_inference or self.agent.generation.settings.provider != "mock":
                    raise PermissionError("LIVE_INFERENCE_DISABLED")
                if tool_name not in state["grant"] or time.time() >= state["grant_expires"]:
                    raise PermissionError("APPROVAL_REQUIRED")
                if state["held"] > self.agent.limits.budget or state["images"] > self.agent.limits.images or \
                   state["model_calls"] > self.agent.limits.model_calls:
                    raise PermissionError("LIMIT_REACHED")
                reservation = (self.agent.limits.vision_reservation if tool_name == "evaluate_visual"
                               else self.agent.limits.image_reservation)
                if state["held"] < reservation or (tool_name != "evaluate_visual" and state["images"] < 1) or \
                   (tool_name == "evaluate_visual" and state["model_calls"] < 1):
                    raise PermissionError("RESERVATION_REQUIRED")
                if tool_name == "edit_reference_image" and args["reference_asset_id"] not in state["references"]:
                    raise PermissionError("REFERENCE_NOT_APPROVED")
                if tool_name == "evaluate_visual" and not any(
                    a.get("result", {}).get("job_id") == args["job_id"] for a in state["actions"].values()
                ): raise PermissionError("NOT_FOUND")
            action["status"] = "DISPATCHED"
            self.store.audit(tx, state, "gateway_dispatch", action_id=aid, tool=tool_name)
        self.store.mutate(principal, cid, claim)  # conditional write prevents concurrent/replayed effects
        result = self.agent.perform_tool(principal, cid, aid, tool_name, args)
        if len(json.dumps(result).encode()) > 16384: raise ValueError("TOOL_OUTPUT_TOO_LARGE")
        return result


class TrustedStatusTarget:
    TOOL = "get_job_status"

    def __init__(self, campaign_store, generation, signer):
        self.store, self.generation, self.signer = campaign_store, generation, signer

    def invoke(self, event, tool_name):
        if tool_name != self.TOOL or set(event) != {"campaign_id", "job_id", "capability"}:
            raise PermissionError("UNSUPPORTED_TOOL")
        cid, jid = event["campaign_id"], event["job_id"]
        if any(not isinstance(value, str) or not 1 <= len(value) <= 2048 for value in event.values()):
            raise PermissionError("INVALID_ARGUMENT")
        # Decode only to select the expected signed action; do not trust it as identity.
        import base64
        encoded = event["capability"].split(".")[0]
        try:
            claimed = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            principal = self.signer.verify(event["capability"], cid, claimed["action"], claimed["epoch"])
        except Exception:
            raise PermissionError("INVALID_CAPABILITY") from None
        state = self.store.read(principal, cid)
        action = state["actions"].get(claimed["action"])
        if state["epoch"] != claimed["epoch"] or state["status"] != "EXECUTING" or \
           state["pending"] != claimed["action"] or not action or action["status"] != "ADMITTED" or \
           action["tool"] != self.TOOL or action["decision"]["arguments"]["job_id"] != jid:
            raise PermissionError("STALE_ACTION")
        if not any(a.get("result", {}).get("job_id") == jid for a in state["actions"].values()
                   if a.get("status") == "RECORDED"):
            raise PermissionError("NOT_FOUND")
        job = self.generation.get(principal.subject, jid)
        if not job: raise PermissionError("NOT_FOUND")
        return {"job_id": job.job_id, "status": job.status, "error_code": job.error_code}


class StrandsGatewayClient:
    """MCP client with explicit transport and no reconnect/retry of tool calls."""
    def __init__(self, endpoint, bearer, signer, mcp_factory=None):
        if not endpoint.startswith("https://") and not endpoint.startswith("http://127.0.0.1:"):
            raise ValueError("Secure Gateway endpoint required")
        self.endpoint, self.bearer, self.signer = endpoint, bearer, signer
        self.mcp_factory = mcp_factory

    def _client(self):
        if self.mcp_factory: return self.mcp_factory()
        import httpx
        from contextlib import asynccontextmanager
        from mcp.client.streamable_http import streamable_http_client
        from strands.tools.mcp import MCPClient
        @asynccontextmanager
        async def transport():
            async with httpx.AsyncClient(headers={"Authorization": "Bearer " + self.bearer}, timeout=15) as http:
                async with streamable_http_client(self.endpoint, http_client=http) as streams:
                    yield streams
        return MCPClient(transport)

    def discover(self):
        client = self._client()
        with client:
            return [tool.tool_name for tool in client.list_tools_sync().items]

    def call(self, principal, campaign, action, tool, args, epoch):
        if tool not in CREATIVE_TOOLS | {"get_job_status"}: raise PermissionError("TOOL_NOT_ALLOWED")
        capability = self.signer.issue(principal, campaign, action, epoch)
        client = self._client()
        with client:
            available = [item.tool_name for item in client.list_tools_sync().items]
            full_name = ("status___" if tool == "get_job_status" else "creative___") + tool
            if full_name not in available: raise PermissionError("TOOL_NOT_AVAILABLE")
            result = client.call_tool_sync(action, full_name,
                {"campaign_id": campaign, **args, "capability": capability},
                read_timeout_seconds=timedelta(seconds=15))
            if result["status"] == "error": raise RuntimeError("GATEWAY_TOOL_FAILED")
            decoded = json.loads(result["content"][0]["text"])
            if not isinstance(decoded, dict) or "error" in decoded or len(json.dumps(decoded).encode()) > 16384 or \
               ("job_id" in args and decoded.get("job_id") != args["job_id"]):
                raise RuntimeError("GATEWAY_TOOL_FAILED")
            return decoded
