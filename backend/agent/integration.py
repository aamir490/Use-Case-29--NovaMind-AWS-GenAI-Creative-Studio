"""Managed integration seams. These are not deployed AgentCore endpoints."""
from backend.agent.contracts import Principal, TOOLS


class RuntimeBoundary:
    def __init__(self, agent, verify_identity, agent_factory=None):
        # verifier must authenticate Runtime/Gateway transport, audience and expiry;
        # never pass a lambda that simply trusts a JSON subject in production.
        self.agent, self.verify_identity, self.agent_factory = agent, verify_identity, agent_factory

    def invoke(self, transport_context, payload):
        principal = self.verify_identity(transport_context)
        if not isinstance(principal, Principal): raise PermissionError("UNAUTHENTICATED")
        if set(payload) != {"campaign_id"}: raise ValueError("Unsupported runtime fields")
        agent = self.agent_factory(transport_context["verified_bearer"]) if self.agent_factory else self.agent
        return agent.run(principal, payload["campaign_id"])


class GatewayBoundary:
    def __init__(self, runtime, capability=None): self.runtime, self.capability = runtime, capability
    def list_tools(self):
        import copy
        return {"tools": copy.deepcopy(TOOLS)}
    def execute_pending(self, transport_context, campaign_id):
        if self.capability:
            token = transport_context.get("capability")
            if not token: raise PermissionError("UNAUTHENTICATED")
            # Untrusted token payload is never an identity source until signature,
            # action, epoch and current campaign state all agree.
            import base64, binascii, json
            try:
                encoded = token.split(".")[0]
                payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
                principal = self.capability.verify(token, campaign_id, payload["action"], payload["epoch"])
                state = self.runtime.agent.store.read(principal, campaign_id)
                if state["pending"] != payload["action"] or state["epoch"] != payload["epoch"]:
                    raise PermissionError("STALE_CAPABILITY")
            except (ValueError, KeyError, TypeError, binascii.Error, UnicodeDecodeError):
                raise PermissionError("INVALID_CAPABILITY") from None
        else:
            principal = self.runtime.verify_identity(transport_context)
        if not isinstance(principal, Principal): raise PermissionError("UNAUTHENTICATED")
        # No arbitrary tool parameters: execute only the server's persisted proposal.
        return self.runtime.agent.execute(principal, campaign_id)
